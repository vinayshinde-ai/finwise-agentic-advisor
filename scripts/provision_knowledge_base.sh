#!/bin/bash
# ============================================================================
# Financial Advisor — Provision Knowledge Base (RAG) resources
# ============================================================================
# Idempotently creates, in us-east-1:
#   1. Corpus_Bucket        S3 bucket (SSE-S3, block public access) for documents
#   2. Vector store (KB_VECTOR_STORE, default S3_VECTORS):
#        S3_VECTORS             S3 vector bucket + index (1024-dim, float32,
#                               cosine). The deployed, measured default.
#        OPENSEARCH_SERVERLESS  OPT-IN scale-up path: encryption + network + data
#                               access policies, a VECTORSEARCH collection
#                               "finance-advisor-kb" and a faiss/HNSW k-NN index
#                               (1024-dim, l2), created with a SigV4-signed PUT.
#                               BILLED HOURLY.
#   3. KB service role      read-only on Corpus_Bucket, invoke Titan V2 only,
#                           plus aoss:APIAccessAll on the one collection
#                           (AOSS) or s3vectors access on the one index
#   4. Bedrock Knowledge Base (S3_VECTORS or OPENSEARCH_SERVERLESS storage,
#                           Titan Text Embeddings V2)
#   5. S3 data source       over the Corpus_Bucket "corpus/" prefix, with
#                           FIXED_SIZE chunking (300 tokens, 20% overlap) by
#                           default; HIERARCHICAL (parent 1500 / child 300 /
#                           overlap 60 tokens) is opt-in
#
# Writes KNOWLEDGE_BASE_ID and KNOWLEDGE_BASE_DATA_SOURCE_ID to
# .knowledge_base.env (git-ignored) and prints them.
#
# Usage:
#   ./scripts/provision_knowledge_base.sh --dry-run   # print plan, change nothing
#   ./scripts/provision_knowledge_base.sh             # create resources (billed)
#   ./setup.sh --with-knowledge-base                  # same, as part of setup
#
# Vector store (optional environment overrides, validated before anything runs):
#   KB_VECTOR_STORE            S3_VECTORS (default) | OPENSEARCH_SERVERLESS (opt-in)
#   KB_AOSS_STANDBY_REPLICAS   ENABLED (default, production) | DISABLED (dev,
#                              lower minimum OCUs, no multi-AZ standby)
#   A Knowledge Base cannot change its vector store after creation. If one
#   already exists with a different store, the script stops before creating
#   anything billed.
#
# Chunking (optional environment overrides, validated before anything runs):
#   KB_CHUNKING_STRATEGY       FIXED_SIZE (default; 300 tokens, 20% overlap, set
#                              explicitly so it is deterministic) | HIERARCHICAL (opt-in)
#   The next three apply only when KB_CHUNKING_STRATEGY=HIERARCHICAL:
#   KB_PARENT_MAX_TOKENS       default 1500 (1-8192, must exceed child)
#   KB_CHILD_MAX_TOKENS        default 300  (1-8192)
#   KB_CHUNK_OVERLAP_TOKENS    default 60   (>=1, must be below child)
#
# Notes:
#   - Bedrock does not allow changing a data source's chunking after creation
#     (UpdateDataSource rejects it). To change chunking on an existing data
#     source, delete and recreate it, then re-ingest the corpus. This script
#     only warns when the live chunking differs; it never recreates anything.
#   - Bedrock data sources cannot exclude individual files. evaluation_set.json
#     is kept out of the corpus by only ingesting the "corpus/" prefix. Upload with:
#       aws s3 sync knowledge_base_docs/ s3://<Corpus_Bucket>/corpus/ \
#           --exclude evaluation_set.json --region us-east-1
#   - AOSS data access policy changes can take about a minute to apply; the
#     index creation and Knowledge Base creation retry for up to ~5 minutes.
#   - Steps use boto3 (python3 heredocs) for S3 Vectors and Bedrock because the
#     installed AWS CLI's `help` output for these services is unreliable.
#     boto3 must be new enough to include the `s3vectors` service (S3_VECTORS)
#     and `opensearchserverless` (AOSS). The AOSS index is created with
#     botocore SigV4 + urllib, so no extra Python dependency is needed.
# ============================================================================

set -e

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
PROJECT_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
REGION="us-east-1"

DRY_RUN=0
for ARG in "$@"; do
    case "$ARG" in
        --dry-run) DRY_RUN=1 ;;
        -h|--help)
            echo "Usage: $0 [--dry-run]"
            exit 0 ;;
        *) echo "❌ Unknown argument: $ARG (supported: --dry-run)"; exit 1 ;;
    esac
done

# Resource names. Corpus bucket deliberately does NOT contain "bedrock-agentcore"
# (cleanup.sh Step 5 force-deletes any bucket matching that substring).
EMBEDDING_MODEL_ID="amazon.titan-embed-text-v2:0"
EMBEDDING_DIMENSIONS=1024
KB_NAME="finance-advisor-knowledge-base"
DS_NAME="finance-advisor-corpus"
VECTOR_INDEX_NAME="finance-advisor-kb-index"
# OpenSearch Serverless. Collection names are 3-32 chars, lowercase; policy
# names are max 32 chars.
AOSS_COLLECTION_NAME="finance-advisor-kb"
AOSS_ENCRYPTION_POLICY="finance-advisor-kb-enc"
AOSS_NETWORK_POLICY="finance-advisor-kb-net"
AOSS_DATA_POLICY="finance-advisor-kb-data"
# Field names Bedrock KB documents for OpenSearch indexes.
AOSS_VECTOR_FIELD="bedrock-knowledge-base-default-vector"
AOSS_TEXT_FIELD="AMAZON_BEDROCK_TEXT_CHUNK"
AOSS_METADATA_FIELD="AMAZON_BEDROCK_METADATA"
KB_ROLE_NAME="FinanceAdvisorKnowledgeBaseRole-$REGION"
CORPUS_PREFIX="corpus/"
ENV_FILE="$PROJECT_DIR/.knowledge_base.env"

# ----------------------------------------------------------------------------
# Chunking configuration (validated up front, before any AWS call)
# Ranges come from the bedrock-agent service model: level maxTokens 1-8192,
# overlapTokens >= 1, FIXED_SIZE overlapPercentage 1-99.
# ----------------------------------------------------------------------------
KB_CHUNKING_STRATEGY="${KB_CHUNKING_STRATEGY:-FIXED_SIZE}"
KB_PARENT_MAX_TOKENS="${KB_PARENT_MAX_TOKENS:-1500}"
KB_CHILD_MAX_TOKENS="${KB_CHILD_MAX_TOKENS:-300}"
KB_CHUNK_OVERLAP_TOKENS="${KB_CHUNK_OVERLAP_TOKENS:-60}"
FIXED_SIZE_MAX_TOKENS=300
FIXED_SIZE_OVERLAP_PERCENT=20
MAX_LEVEL_TOKENS=8192

require_int_in_range() {
    # $1 name, $2 value, $3 min, $4 max
    case "$2" in
        ''|*[!0-9]*) echo "❌ $1 must be a positive integer (got '$2')"; exit 1 ;;
    esac
    # Strip leading zeros so values like 0300 are not read as octal.
    local v=$((10#$2))
    if [ "$v" -lt "$3" ] || [ "$v" -gt "$4" ]; then
        echo "❌ $1 must be between $3 and $4 (got $2)"; exit 1
    fi
}

case "$KB_CHUNKING_STRATEGY" in
    HIERARCHICAL)
        require_int_in_range KB_PARENT_MAX_TOKENS "$KB_PARENT_MAX_TOKENS" 1 "$MAX_LEVEL_TOKENS"
        require_int_in_range KB_CHILD_MAX_TOKENS "$KB_CHILD_MAX_TOKENS" 1 "$MAX_LEVEL_TOKENS"
        require_int_in_range KB_CHUNK_OVERLAP_TOKENS "$KB_CHUNK_OVERLAP_TOKENS" 1 "$MAX_LEVEL_TOKENS"
        KB_PARENT_MAX_TOKENS=$((10#$KB_PARENT_MAX_TOKENS))
        KB_CHILD_MAX_TOKENS=$((10#$KB_CHILD_MAX_TOKENS))
        KB_CHUNK_OVERLAP_TOKENS=$((10#$KB_CHUNK_OVERLAP_TOKENS))
        if [ "$KB_PARENT_MAX_TOKENS" -le "$KB_CHILD_MAX_TOKENS" ]; then
            echo "❌ KB_PARENT_MAX_TOKENS ($KB_PARENT_MAX_TOKENS) must be greater than KB_CHILD_MAX_TOKENS ($KB_CHILD_MAX_TOKENS)"
            exit 1
        fi
        if [ "$KB_CHUNK_OVERLAP_TOKENS" -ge "$KB_CHILD_MAX_TOKENS" ]; then
            echo "❌ KB_CHUNK_OVERLAP_TOKENS ($KB_CHUNK_OVERLAP_TOKENS) must be less than KB_CHILD_MAX_TOKENS ($KB_CHILD_MAX_TOKENS)"
            exit 1
        fi
        if [ $((KB_PARENT_MAX_TOKENS + KB_CHILD_MAX_TOKENS)) -gt 8000 ]; then
            echo "⚠️  Parent + child tokens exceed 8000; the S3 Vectors per-vector metadata size limit may be hit."
        fi
        CHUNKING_SUMMARY="HIERARCHICAL (parent=$KB_PARENT_MAX_TOKENS, child=$KB_CHILD_MAX_TOKENS, overlap=$KB_CHUNK_OVERLAP_TOKENS tokens)"
        ;;
    FIXED_SIZE)
        CHUNKING_SUMMARY="FIXED_SIZE (maxTokens=$FIXED_SIZE_MAX_TOKENS, overlap=${FIXED_SIZE_OVERLAP_PERCENT}%)"
        ;;
    *)
        echo "❌ KB_CHUNKING_STRATEGY must be HIERARCHICAL or FIXED_SIZE (got '$KB_CHUNKING_STRATEGY')"
        exit 1 ;;
esac

# ----------------------------------------------------------------------------
# Vector store configuration (validated up front, before any AWS call)
# ----------------------------------------------------------------------------
KB_VECTOR_STORE="${KB_VECTOR_STORE:-S3_VECTORS}"
KB_AOSS_STANDBY_REPLICAS="${KB_AOSS_STANDBY_REPLICAS:-ENABLED}"
case "$KB_VECTOR_STORE" in
    OPENSEARCH_SERVERLESS|S3_VECTORS) ;;
    *) echo "❌ KB_VECTOR_STORE must be OPENSEARCH_SERVERLESS or S3_VECTORS (got '$KB_VECTOR_STORE')"; exit 1 ;;
esac
case "$KB_AOSS_STANDBY_REPLICAS" in
    ENABLED|DISABLED) ;;
    *) echo "❌ KB_AOSS_STANDBY_REPLICAS must be ENABLED or DISABLED (got '$KB_AOSS_STANDBY_REPLICAS')"; exit 1 ;;
esac

if [ "$KB_VECTOR_STORE" = "S3_VECTORS" ] && [ "$KB_CHUNKING_STRATEGY" = "HIERARCHICAL" ]; then
    echo "⚠️  HIERARCHICAL chunking is opt-in and AWS does not recommend it with an S3 vector bucket"
    echo "   (parent chunks count toward the per-vector metadata size limit)."
fi

echo "============================================"
echo "  Knowledge Base Provisioning"
echo "============================================"
echo ""
if [ "$DRY_RUN" = "1" ]; then
    echo "🔎 DRY RUN — no AWS resources will be created or modified."
fi
echo "Region: $REGION"
echo "Chunking: $CHUNKING_SUMMARY"
if [ "$KB_VECTOR_STORE" = "OPENSEARCH_SERVERLESS" ]; then
    echo "Vector store: OPENSEARCH_SERVERLESS (standby replicas: $KB_AOSS_STANDBY_REPLICAS)"
else
    echo "Vector store: S3_VECTORS"
fi

# Account id (read-only STS call). In dry-run fall back to a placeholder.
AWS_ACCOUNT=$(aws sts get-caller-identity --query Account --output text 2>/dev/null || echo "")
if [ -z "$AWS_ACCOUNT" ]; then
    if [ "$DRY_RUN" = "1" ]; then
        AWS_ACCOUNT="<ACCOUNT_ID>"
        echo "⚠️  AWS credentials not available; using placeholder account id"
    else
        echo "❌ AWS credentials not configured. Run 'aws configure' first."
        exit 1
    fi
fi

CORPUS_BUCKET="finance-advisor-kb-corpus-${AWS_ACCOUNT}-${REGION}"
VECTOR_BUCKET="finance-advisor-kb-vectors-${AWS_ACCOUNT}"
KB_ROLE_ARN="arn:aws:iam::${AWS_ACCOUNT}:role/${KB_ROLE_NAME}"
EMBEDDING_MODEL_ARN="arn:aws:bedrock:${REGION}::foundation-model/${EMBEDDING_MODEL_ID}"
VECTOR_INDEX_ARN="arn:aws:s3vectors:${REGION}:${AWS_ACCOUNT}:bucket/${VECTOR_BUCKET}/index/${VECTOR_INDEX_NAME}"

echo "Account: $AWS_ACCOUNT"
echo ""

# ----------------------------------------------------------------------------
# Dry run: print the plan and stop before any write
# ----------------------------------------------------------------------------
if [ "$DRY_RUN" = "1" ]; then
    echo "Would create (skipping any that already exist):"
    echo "  1. S3 bucket           $CORPUS_BUCKET"
    echo "       SSE-S3 (AES256) encryption, all public access blocked, $REGION"
    if [ "$KB_VECTOR_STORE" = "OPENSEARCH_SERVERLESS" ]; then
        echo "  2. OpenSearch Serverless (vector store)"
        echo "       encryption policy   $AOSS_ENCRYPTION_POLICY (AWS-owned key) for collection/$AOSS_COLLECTION_NAME"
        echo "       network policy      $AOSS_NETWORK_POLICY (public endpoint; SigV4 and the data access policy still required)"
        echo "       collection          $AOSS_COLLECTION_NAME (type VECTORSEARCH, standbyReplicas=$KB_AOSS_STANDBY_REPLICAS)"
        echo "       data access policy  $AOSS_DATA_POLICY (grants the KB role and the current caller identity)"
        echo "       k-NN index          $VECTOR_INDEX_NAME via SigV4 PUT (service aoss): knn_vector dim=$EMBEDDING_DIMENSIONS,"
        echo "                           faiss HNSW, space l2; fields $AOSS_VECTOR_FIELD,"
        echo "                           $AOSS_TEXT_FIELD (text), $AOSS_METADATA_FIELD (text, not indexed)"
    else
        echo "  2. S3 vector bucket    $VECTOR_BUCKET"
        echo "     S3 vector index     $VECTOR_INDEX_NAME (dimension=$EMBEDDING_DIMENSIONS, float32, cosine)"
    fi
    echo "  3. IAM role            $KB_ROLE_NAME"
    echo "       s3:ListBucket/GetObject on $CORPUS_BUCKET (read-only)"
    echo "       bedrock:InvokeModel on $EMBEDDING_MODEL_ARN only"
    if [ "$KB_VECTOR_STORE" = "OPENSEARCH_SERVERLESS" ]; then
        echo "       aoss:APIAccessAll on the $AOSS_COLLECTION_NAME collection ARN"
    else
        echo "       s3vectors:{GetIndex,PutVectors,GetVectors,DeleteVectors,QueryVectors} on $VECTOR_INDEX_ARN"
    fi
    echo "  4. Bedrock Knowledge Base  $KB_NAME ($KB_VECTOR_STORE storage, $EMBEDDING_MODEL_ID)"
    echo "  5. Bedrock data source     $DS_NAME (s3://$CORPUS_BUCKET/$CORPUS_PREFIX; evaluation_set.json is never uploaded there)"
    echo "       chunking: $CHUNKING_SUMMARY"
    echo "Would write: $ENV_FILE (KNOWLEDGE_BASE_ID, KNOWLEDGE_BASE_DATA_SOURCE_ID, KNOWLEDGE_BASE_VECTOR_STORE)"
    echo ""
    if [ "$KB_VECTOR_STORE" = "OPENSEARCH_SERVERLESS" ]; then
        echo "⚠️  COST WARNING: OpenSearch Serverless bills per OCU-hour from the moment the"
        echo "   collection is ACTIVE, even when idle. Figures below come from AWS docs and"
        echo "   re:Post answers; verify against the current pricing page before relying on them:"
        echo "     standbyReplicas=ENABLED : about 4 OCUs minimum (2 indexing + 2 search),"
        echo "                               ~4 x \$0.24/h ~ \$23/day ~ \$690/month in us-east-1"
        echo "     standbyReplicas=DISABLED: dev/test minimum of about 2 OCUs (1 indexing + 1 search),"
        echo "                               roughly half, ~\$345/month. AWS announced 0.5 OCU per side"
        echo "                               for dev/test in 2024 (~\$172/month); this script does not"
        echo "                               configure that, so assume the 2 OCU figure."
        echo "   Newer collection-group capacity settings may allow lower minimums; this script"
        echo "   does not use them. Tear down with ./cleanup.sh when not in use."
        echo ""
    fi
    echo "✓ Dry run complete. No changes were made."
    exit 0
fi

# ----------------------------------------------------------------------------
# Preflight: boto3 must know the service used by the chosen vector store
# ----------------------------------------------------------------------------
if [ "$KB_VECTOR_STORE" = "S3_VECTORS" ]; then
    PREFLIGHT_SERVICE="s3vectors"
else
    PREFLIGHT_SERVICE="opensearchserverless"
fi
python3 -c "
import boto3
boto3.client('$PREFLIGHT_SERVICE', region_name='$REGION')
" 2>/dev/null || {
    echo "❌ python3 boto3 does not support '$PREFLIGHT_SERVICE'. Upgrade: python3 -m pip install --upgrade boto3"
    exit 1
}

# Read-only guard: a Knowledge Base cannot change its vector store, so stop
# BEFORE creating anything billed if one already exists with another store.
REGION="$REGION" KB_NAME="$KB_NAME" KB_VECTOR_STORE="$KB_VECTOR_STORE" python3 - <<'PYEOF'
import os
import sys
import boto3

agent = boto3.client('bedrock-agent', region_name=os.environ['REGION'])
want = os.environ['KB_VECTOR_STORE']
for page in agent.get_paginator('list_knowledge_bases').paginate():
    for kb in page['knowledgeBaseSummaries']:
        if kb['name'] != os.environ['KB_NAME']:
            continue
        live = agent.get_knowledge_base(knowledgeBaseId=kb['knowledgeBaseId'])['knowledgeBase']
        have = live['storageConfiguration']['type']
        if have != want:
            print(f"❌ Knowledge Base '{kb['name']}' ({kb['knowledgeBaseId']}) already uses {have}, "
                  f"but KB_VECTOR_STORE={want}.", file=sys.stderr)
            print("   Bedrock cannot change a Knowledge Base's vector store. Either run with "
                  f"KB_VECTOR_STORE={have}, or tear it down first (./cleanup.sh) and re-run.",
                  file=sys.stderr)
            sys.exit(1)
PYEOF

# ----------------------------------------------------------------------------
# Step 1: Corpus bucket
# ----------------------------------------------------------------------------
echo "━━━ Step 1: Corpus bucket ━━━"

if aws s3api head-bucket --bucket "$CORPUS_BUCKET" --region "$REGION" &>/dev/null; then
    echo "✓ Bucket '$CORPUS_BUCKET' already exists"
else
    echo "  Creating bucket '$CORPUS_BUCKET'..."
    # us-east-1 rejects an explicit LocationConstraint; every other region requires it.
    if [ "$REGION" = "us-east-1" ]; then
        aws s3api create-bucket --bucket "$CORPUS_BUCKET" --region "$REGION" > /dev/null
    else
        aws s3api create-bucket --bucket "$CORPUS_BUCKET" --region "$REGION" \
            --create-bucket-configuration "LocationConstraint=$REGION" > /dev/null
    fi
    echo "✓ Bucket created"
fi

# Re-applied every run (idempotent) so a pre-existing bucket ends up compliant.
aws s3api put-bucket-encryption --bucket "$CORPUS_BUCKET" --region "$REGION" \
    --server-side-encryption-configuration \
    '{"Rules":[{"ApplyServerSideEncryptionByDefault":{"SSEAlgorithm":"AES256"}}]}'
aws s3api put-public-access-block --bucket "$CORPUS_BUCKET" --region "$REGION" \
    --public-access-block-configuration \
    'BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true'
echo "✓ Encryption (AES256) and block-public-access applied"

echo ""

# ----------------------------------------------------------------------------
# Step 2: S3 vector bucket and index
# ----------------------------------------------------------------------------
if [ "$KB_VECTOR_STORE" = "S3_VECTORS" ]; then
echo "━━━ Step 2: S3 vector bucket and index ━━━"

REGION="$REGION" VECTOR_BUCKET="$VECTOR_BUCKET" VECTOR_INDEX_NAME="$VECTOR_INDEX_NAME" \
EMBEDDING_DIMENSIONS="$EMBEDDING_DIMENSIONS" python3 - <<'PYEOF'
import os
import boto3
from botocore.exceptions import ClientError

client = boto3.client('s3vectors', region_name=os.environ['REGION'])
bucket = os.environ['VECTOR_BUCKET']
index = os.environ['VECTOR_INDEX_NAME']

try:
    client.get_vector_bucket(vectorBucketName=bucket)
    print(f"✓ Vector bucket '{bucket}' already exists")
except ClientError as e:
    if e.response['Error']['Code'] != 'NotFoundException':
        raise
    print(f"  Creating vector bucket '{bucket}'...")
    client.create_vector_bucket(vectorBucketName=bucket)
    print("✓ Vector bucket created")

try:
    client.get_index(vectorBucketName=bucket, indexName=index)
    print(f"✓ Vector index '{index}' already exists")
except ClientError as e:
    if e.response['Error']['Code'] != 'NotFoundException':
        raise
    print(f"  Creating vector index '{index}'...")
    client.create_index(
        vectorBucketName=bucket,
        indexName=index,
        dataType='float32',
        dimension=int(os.environ['EMBEDDING_DIMENSIONS']),
        distanceMetric='cosine',
        # Bedrock stores chunk text/metadata as vector metadata; keep these
        # non-filterable to stay under the filterable-metadata size limit.
        metadataConfiguration={
            'nonFilterableMetadataKeys': ['AMAZON_BEDROCK_TEXT', 'AMAZON_BEDROCK_METADATA']
        },
    )
    print("✓ Vector index created")
PYEOF

else
echo "━━━ Step 2: OpenSearch Serverless policies and collection (billed hourly) ━━━"

AOSS_RAW=$(REGION="$REGION" AOSS_COLLECTION_NAME="$AOSS_COLLECTION_NAME" \
AOSS_ENCRYPTION_POLICY="$AOSS_ENCRYPTION_POLICY" AOSS_NETWORK_POLICY="$AOSS_NETWORK_POLICY" \
KB_AOSS_STANDBY_REPLICAS="$KB_AOSS_STANDBY_REPLICAS" python3 - <<'PYEOF'
import json
import os
import sys
import time
import boto3
from botocore.exceptions import ClientError

aoss = boto3.client('opensearchserverless', region_name=os.environ['REGION'])
name = os.environ['AOSS_COLLECTION_NAME']
standby = os.environ['KB_AOSS_STANDBY_REPLICAS']


def log(msg):
    # Progress to stderr; stdout carries only the marker line.
    print(msg, file=sys.stderr)


def create_security_policy(policy_name, policy_type, document):
    try:
        aoss.create_security_policy(name=policy_name, type=policy_type,
                                    description='Finance advisor knowledge base',
                                    policy=json.dumps(document))
        log(f"✓ {policy_type} policy '{policy_name}' created")
    except ClientError as e:
        if e.response['Error']['Code'] != 'ConflictException':
            raise
        # Existing policy: leave as is. An encryption policy cannot change the
        # key of an existing collection, and the network policy is unchanged.
        log(f"✓ {policy_type} policy '{policy_name}' already exists")


resource = [f"collection/{name}"]
# AWS-owned key: no KMS key or extra IAM needed.
create_security_policy(os.environ['AOSS_ENCRYPTION_POLICY'], 'encryption', {
    'Rules': [{'ResourceType': 'collection', 'Resource': resource}],
    'AWSOwnedKey': True,
})
# Public collection endpoint so this script can create the index from a
# workstation. Access still requires SigV4 plus the data access policy; Bedrock
# reaches a public collection too. For a private deployment use a VPC endpoint
# and SourceServices=['bedrock.amazonaws.com'] instead (the index step would
# then have to run from inside the VPC).
create_security_policy(os.environ['AOSS_NETWORK_POLICY'], 'network', [{
    'Rules': [{'ResourceType': 'collection', 'Resource': resource}],
    'AllowFromPublic': True,
}])


def find_collection():
    details = aoss.batch_get_collection(names=[name])['collectionDetails']
    return details[0] if details else None


col = find_collection()
if col and col['status'] == 'DELETING':
    raise SystemExit(f"Collection '{name}' is still DELETING; wait for it to finish and re-run.")
if col:
    if col['type'] != 'VECTORSEARCH':
        raise SystemExit(f"Collection '{name}' exists with type {col['type']}, expected VECTORSEARCH.")
    log(f"✓ Collection '{name}' already exists ({col['status']})")
    live_standby = col.get('standbyReplicas')
    if live_standby and live_standby != standby:
        log(f"⚠️  WARNING: live standbyReplicas={live_standby}, requested {standby}. "
            "Standby replicas cannot be changed after creation; nothing was changed.")
else:
    log(f"  Creating VECTORSEARCH collection '{name}' (standbyReplicas={standby})...")
    aoss.create_collection(name=name, type='VECTORSEARCH', standbyReplicas=standby,
                           description='Finance advisor knowledge base vectors')

# Wait until ACTIVE (collection creation typically takes a few minutes).
deadline = time.time() + 20 * 60
while True:
    col = find_collection()
    status = col['status'] if col else 'MISSING'
    if status == 'ACTIVE':
        break
    if status in ('FAILED', 'DELETING'):
        raise SystemExit(f"Collection status is {status}: {col.get('failureMessage') if col else ''}")
    if time.time() > deadline:
        raise SystemExit("Timed out waiting for the collection to become ACTIVE")
    log(f"  Collection status {status}, waiting 15s...")
    time.sleep(15)
log("✓ Collection is ACTIVE")
print(f"__AOSS__{col['id']}|{col['arn']}|{col['collectionEndpoint']}")
PYEOF
)
AOSS_LINE=$(echo "$AOSS_RAW" | grep '^__AOSS__' | sed 's/^__AOSS__//' | head -n1)
if [ -z "$AOSS_LINE" ]; then
    echo "❌ OpenSearch Serverless collection provisioning failed."
    exit 1
fi
AOSS_COLLECTION_ID="${AOSS_LINE%%|*}"
AOSS_REST="${AOSS_LINE#*|}"
AOSS_COLLECTION_ARN="${AOSS_REST%%|*}"
AOSS_COLLECTION_ENDPOINT="${AOSS_REST#*|}"
fi

echo ""

# ----------------------------------------------------------------------------
# Step 3: Knowledge Base service role
# ----------------------------------------------------------------------------
echo "━━━ Step 3: Knowledge Base service role ━━━"

REGION="$REGION" AWS_ACCOUNT="$AWS_ACCOUNT" KB_ROLE_NAME="$KB_ROLE_NAME" \
CORPUS_BUCKET="$CORPUS_BUCKET" EMBEDDING_MODEL_ARN="$EMBEDDING_MODEL_ARN" \
VECTOR_INDEX_ARN="$VECTOR_INDEX_ARN" KB_VECTOR_STORE="$KB_VECTOR_STORE" \
AOSS_COLLECTION_ARN="${AOSS_COLLECTION_ARN:-}" python3 - <<'PYEOF'
import json
import os
import time
import boto3
from botocore.exceptions import ClientError

iam = boto3.client('iam')
region = os.environ['REGION']
account = os.environ['AWS_ACCOUNT']
role_name = os.environ['KB_ROLE_NAME']
bucket = os.environ['CORPUS_BUCKET']

trust = {
    "Version": "2012-10-17",
    "Statement": [{
        "Effect": "Allow",
        "Principal": {"Service": "bedrock.amazonaws.com"},
        "Action": "sts:AssumeRole",
        "Condition": {
            "StringEquals": {"aws:SourceAccount": account},
            "ArnLike": {"aws:SourceArn": f"arn:aws:bedrock:{region}:{account}:knowledge-base/*"},
        },
    }],
}

policy = {
    "Version": "2012-10-17",
    "Statement": [
        {
            "Sid": "CorpusBucketReadOnly",
            "Effect": "Allow",
            "Action": ["s3:ListBucket", "s3:GetObject"],
            "Resource": [f"arn:aws:s3:::{bucket}", f"arn:aws:s3:::{bucket}/*"],
            "Condition": {"StringEquals": {"aws:ResourceAccount": account}},
        },
        {
            "Sid": "InvokeTitanEmbedV2Only",
            "Effect": "Allow",
            "Action": ["bedrock:InvokeModel"],
            "Resource": [os.environ['EMBEDDING_MODEL_ARN']],
        },
        # Retrieve-time reranking runs under this role (Cohere Rerank 3.5 only).
        {
            "Sid": "InvokeCohereRerankOnly",
            "Effect": "Allow",
            "Action": ["bedrock:InvokeModel"],
            "Resource": [f"arn:aws:bedrock:{region}::foundation-model/cohere.rerank-v3-5:0"],
        },
        {
            "Sid": "RerankApi",
            "Effect": "Allow",
            "Action": ["bedrock:Rerank"],
            "Resource": ["*"],
        },
    ],
}

if os.environ['KB_VECTOR_STORE'] == 'OPENSEARCH_SERVERLESS':
    # IAM side of AOSS access (the data access policy is the other half).
    policy["Statement"].append({
        "Sid": "CollectionApiAccess",
        "Effect": "Allow",
        "Action": ["aoss:APIAccessAll"],
        "Resource": [os.environ['AOSS_COLLECTION_ARN']],
    })
else:
    policy["Statement"].append({
        "Sid": "VectorIndexAccess",
        "Effect": "Allow",
        "Action": [
            "s3vectors:GetIndex",
            "s3vectors:PutVectors",
            "s3vectors:GetVectors",
            "s3vectors:DeleteVectors",
            "s3vectors:QueryVectors",
        ],
        "Resource": [os.environ['VECTOR_INDEX_ARN']],
    })

created = False
try:
    iam.get_role(RoleName=role_name)
    print(f"✓ IAM role '{role_name}' already exists")
except ClientError as e:
    if e.response['Error']['Code'] != 'NoSuchEntity':
        raise
    print(f"  Creating IAM role '{role_name}'...")
    iam.create_role(RoleName=role_name, AssumeRolePolicyDocument=json.dumps(trust),
                    Description='Bedrock Knowledge Base service role (finance advisor)')
    created = True
    print("✓ IAM role created")

# Always (re)apply so the role converges to the intended permissions.
iam.update_assume_role_policy(RoleName=role_name, PolicyDocument=json.dumps(trust))
iam.put_role_policy(RoleName=role_name, PolicyName='KnowledgeBaseAccess',
                    PolicyDocument=json.dumps(policy))
print("✓ Role trust and inline policy 'KnowledgeBaseAccess' applied")
if created:
    print("  Waiting 15s for IAM propagation...")
    time.sleep(15)
PYEOF

echo ""

# ----------------------------------------------------------------------------
# Step 3b (OpenSearch Serverless only): data access policy and k-NN index
# ----------------------------------------------------------------------------
if [ "$KB_VECTOR_STORE" = "OPENSEARCH_SERVERLESS" ]; then
echo "━━━ Step 3b: OpenSearch Serverless data access policy and vector index ━━━"

REGION="$REGION" AWS_ACCOUNT="$AWS_ACCOUNT" KB_ROLE_ARN="$KB_ROLE_ARN" \
AOSS_COLLECTION_NAME="$AOSS_COLLECTION_NAME" AOSS_DATA_POLICY="$AOSS_DATA_POLICY" \
AOSS_COLLECTION_ENDPOINT="$AOSS_COLLECTION_ENDPOINT" VECTOR_INDEX_NAME="$VECTOR_INDEX_NAME" \
AOSS_VECTOR_FIELD="$AOSS_VECTOR_FIELD" AOSS_TEXT_FIELD="$AOSS_TEXT_FIELD" \
AOSS_METADATA_FIELD="$AOSS_METADATA_FIELD" EMBEDDING_DIMENSIONS="$EMBEDDING_DIMENSIONS" \
python3 - <<'PYEOF'
import hashlib
import json
import os
import time
import urllib.error
import urllib.request

import boto3
from botocore.auth import SigV4Auth
from botocore.awsrequest import AWSRequest
from botocore.exceptions import ClientError

region = os.environ['REGION']
account = os.environ['AWS_ACCOUNT']
collection = os.environ['AOSS_COLLECTION_NAME']
policy_name = os.environ['AOSS_DATA_POLICY']
index_name = os.environ['VECTOR_INDEX_NAME']
endpoint = os.environ['AOSS_COLLECTION_ENDPOINT'].rstrip('/')
aoss = boto3.client('opensearchserverless', region_name=region)
session = boto3.Session()


def caller_principal():
    """IAM principal ARN of the current caller, in the form AOSS data policies accept."""
    arn = boto3.client('sts', region_name=region).get_caller_identity()['Arn']
    if ':assumed-role/' in arn:
        # arn:aws:sts::<acct>:assumed-role/<role>/<session> -> the IAM role ARN.
        # Ask IAM for the real ARN so roles with a path (e.g. SSO roles) match.
        role_name = arn.split(':assumed-role/')[1].split('/')[0]
        try:
            return boto3.client('iam').get_role(RoleName=role_name)['Role']['Arn']
        except ClientError:
            return f"arn:aws:iam::{account}:role/{role_name}"
    return arn


principals = [os.environ['KB_ROLE_ARN'], caller_principal()]
# Documented data access policy shape; permissions cover index creation (this
# script) and what Bedrock needs to read and write documents at ingest/query.
index_perms = ['aoss:CreateIndex', 'aoss:DescribeIndex', 'aoss:UpdateIndex',
               'aoss:DeleteIndex', 'aoss:ReadDocument', 'aoss:WriteDocument']
collection_perms = ['aoss:CreateCollectionItems', 'aoss:DescribeCollectionItems',
                    'aoss:UpdateCollectionItems']


def build_policy(all_principals):
    return [{
        'Rules': [
            {'ResourceType': 'index', 'Resource': [f"index/{collection}/*"], 'Permission': index_perms},
            {'ResourceType': 'collection', 'Resource': [f"collection/{collection}"], 'Permission': collection_perms},
        ],
        'Principal': sorted(set(all_principals)),
    }]


try:
    aoss.create_access_policy(name=policy_name, type='data',
                              description='Finance advisor knowledge base data access',
                              policy=json.dumps(build_policy(principals)))
    print(f"✓ Data access policy '{policy_name}' created")
except ClientError as e:
    if e.response['Error']['Code'] != 'ConflictException':
        raise
    detail = aoss.get_access_policy(name=policy_name, type='data')['accessPolicyDetail']
    existing = []
    for rule_set in detail['policy']:
        existing.extend(rule_set.get('Principal', []))
    merged = sorted(set(existing) | set(principals))
    if merged == sorted(set(existing)):
        print(f"✓ Data access policy '{policy_name}' already grants this caller and the KB role")
    else:
        # Union with the existing principals so another operator's access is kept.
        aoss.update_access_policy(name=policy_name, type='data',
                                  policyVersion=detail['policyVersion'],
                                  policy=json.dumps(build_policy(merged)))
        print(f"✓ Data access policy '{policy_name}' updated with the current principals")

body = json.dumps({
    'settings': {'index': {'knn': True}},
    'mappings': {'properties': {
        os.environ['AOSS_VECTOR_FIELD']: {
            'type': 'knn_vector',
            'dimension': int(os.environ['EMBEDDING_DIMENSIONS']),
            'method': {
                'name': 'hnsw',
                'engine': 'faiss',
                # AWS docs: l2 for float embeddings.
                'space_type': 'l2',
                'parameters': {'ef_construction': 128, 'm': 24},
            },
        },
        # Chunk text: searchable (needed for HYBRID search).
        os.environ['AOSS_TEXT_FIELD']: {'type': 'text', 'index': True},
        # Bedrock-managed metadata: stored, not indexed.
        os.environ['AOSS_METADATA_FIELD']: {'type': 'text', 'index': False},
    }},
}).encode()


def signed_request(method, path, payload=b''):
    url = f"{endpoint}{path}"
    req = AWSRequest(method=method, url=url, data=payload, headers={
        'Content-Type': 'application/json',
        # OpenSearch Serverless requires the payload hash header to be signed.
        'x-amz-content-sha256': hashlib.sha256(payload).hexdigest(),
    })
    SigV4Auth(session.get_credentials().get_frozen_credentials(), 'aoss', region).add_auth(req)
    r = urllib.request.Request(url, data=payload or None, method=method, headers=dict(req.headers.items()))
    try:
        with urllib.request.urlopen(r, timeout=30) as resp:
            return resp.status, resp.read().decode('utf-8', 'replace')
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode('utf-8', 'replace')


# The data access policy can take about a minute (documented up to ~5) to
# apply, during which signed requests are rejected with 401/403.
max_attempts, wait = 20, 15
for attempt in range(1, max_attempts + 1):
    status, text = signed_request('PUT', f"/{index_name}", body)
    if status in (200, 201):
        print(f"✓ Vector index '{index_name}' created")
        break
    if status == 400 and 'resource_already_exists_exception' in text:
        print(f"✓ Vector index '{index_name}' already exists")
        break
    if status in (401, 403) and attempt < max_attempts:
        print(f"  Index request not yet authorized (HTTP {status}); waiting for the data access "
              f"policy to propagate ({attempt}/{max_attempts}), retrying in {wait}s...")
        time.sleep(wait)
        continue
    raise SystemExit(f"Index creation failed: HTTP {status}: {text[:500]}")

# A freshly created index can take a moment before Bedrock can use it.
for _ in range(10):
    status, _text = signed_request('GET', f"/{index_name}")
    if status == 200:
        break
    time.sleep(5)
print("  Waiting 30s for the index to settle before creating the Knowledge Base...")
time.sleep(30)
PYEOF

echo ""
fi

# ----------------------------------------------------------------------------
# Step 4 & 5: Knowledge Base and data source
# ----------------------------------------------------------------------------
echo "━━━ Step 4: Bedrock Knowledge Base and data source ━━━"

KB_RAW=$(REGION="$REGION" AWS_ACCOUNT="$AWS_ACCOUNT" KB_NAME="$KB_NAME" DS_NAME="$DS_NAME" \
KB_ROLE_ARN="$KB_ROLE_ARN" EMBEDDING_MODEL_ARN="$EMBEDDING_MODEL_ARN" \
EMBEDDING_DIMENSIONS="$EMBEDDING_DIMENSIONS" VECTOR_BUCKET="$VECTOR_BUCKET" \
VECTOR_INDEX_ARN="$VECTOR_INDEX_ARN" CORPUS_BUCKET="$CORPUS_BUCKET" \
CORPUS_PREFIX="$CORPUS_PREFIX" KB_CHUNKING_STRATEGY="$KB_CHUNKING_STRATEGY" \
KB_PARENT_MAX_TOKENS="$KB_PARENT_MAX_TOKENS" KB_CHILD_MAX_TOKENS="$KB_CHILD_MAX_TOKENS" \
KB_CHUNK_OVERLAP_TOKENS="$KB_CHUNK_OVERLAP_TOKENS" \
FIXED_SIZE_MAX_TOKENS="$FIXED_SIZE_MAX_TOKENS" FIXED_SIZE_OVERLAP_PERCENT="$FIXED_SIZE_OVERLAP_PERCENT" \
KB_VECTOR_STORE="$KB_VECTOR_STORE" AOSS_COLLECTION_ARN="${AOSS_COLLECTION_ARN:-}" \
VECTOR_INDEX_NAME="$VECTOR_INDEX_NAME" AOSS_VECTOR_FIELD="$AOSS_VECTOR_FIELD" \
AOSS_TEXT_FIELD="$AOSS_TEXT_FIELD" AOSS_METADATA_FIELD="$AOSS_METADATA_FIELD" \
python3 - <<'PYEOF'
import os
import time
import boto3
from botocore.exceptions import ClientError

region = os.environ['REGION']
account = os.environ['AWS_ACCOUNT']
agent = boto3.client('bedrock-agent', region_name=region)
kb_name = os.environ['KB_NAME']
ds_name = os.environ['DS_NAME']


def log(msg):
    # Human-readable progress goes to stderr; stdout carries only the marker line.
    import sys
    print(msg, file=sys.stderr)


def find_kb():
    for page in agent.get_paginator('list_knowledge_bases').paginate():
        for kb in page['knowledgeBaseSummaries']:
            if kb['name'] == kb_name:
                return kb['knowledgeBaseId']
    return None


def storage_configuration():
    if os.environ['KB_VECTOR_STORE'] == 'OPENSEARCH_SERVERLESS':
        return {
            'type': 'OPENSEARCH_SERVERLESS',
            'opensearchServerlessConfiguration': {
                'collectionArn': os.environ['AOSS_COLLECTION_ARN'],
                'vectorIndexName': os.environ['VECTOR_INDEX_NAME'],
                'fieldMapping': {
                    'vectorField': os.environ['AOSS_VECTOR_FIELD'],
                    'textField': os.environ['AOSS_TEXT_FIELD'],
                    'metadataField': os.environ['AOSS_METADATA_FIELD'],
                },
            },
        }
    return {
        'type': 'S3_VECTORS',
        's3VectorsConfiguration': {'indexArn': os.environ['VECTOR_INDEX_ARN']},
    }


kb_id = find_kb()
if kb_id:
    log(f"✓ Knowledge Base '{kb_name}' already exists: {kb_id}")
else:
    log(f"  Creating Knowledge Base '{kb_name}'...")
    last_err = None
    # AOSS permissions propagate more slowly than IAM alone: allow ~2 minutes.
    max_attempts = 12 if os.environ['KB_VECTOR_STORE'] == 'OPENSEARCH_SERVERLESS' else 6
    for attempt in range(max_attempts):
        try:
            resp = agent.create_knowledge_base(
                name=kb_name,
                description='Finance advisor glossary, FAQ, disclaimers and product guides',
                roleArn=os.environ['KB_ROLE_ARN'],
                knowledgeBaseConfiguration={
                    'type': 'VECTOR',
                    'vectorKnowledgeBaseConfiguration': {
                        'embeddingModelArn': os.environ['EMBEDDING_MODEL_ARN'],
                        'embeddingModelConfiguration': {
                            'bedrockEmbeddingModelConfiguration': {
                                'dimensions': int(os.environ['EMBEDDING_DIMENSIONS']),
                                'embeddingDataType': 'FLOAT32',
                            }
                        },
                    },
                },
                storageConfiguration=storage_configuration(),
            )
            kb_id = resp['knowledgeBase']['knowledgeBaseId']
            break
        except ClientError as e:
            # Newly created IAM roles (and AOSS data access policies) can take
            # a while to take effect; Bedrock reports that as ValidationException.
            last_err = e
            if e.response['Error']['Code'] == 'ValidationException' and attempt < max_attempts - 1:
                log(f"  Role or collection access not yet usable ({e.response['Error']['Message'][:120]}), retrying in 10s...")
                time.sleep(10)
                continue
            raise
    log(f"✓ Knowledge Base created: {kb_id}")

for _ in range(30):
    status = agent.get_knowledge_base(knowledgeBaseId=kb_id)['knowledgeBase']['status']
    if status == 'ACTIVE':
        break
    if status in ('FAILED', 'DELETING'):
        raise SystemExit(f"Knowledge Base status is {status}")
    time.sleep(5)
else:
    raise SystemExit("Timed out waiting for Knowledge Base to become ACTIVE")

def desired_chunking():
    if os.environ['KB_CHUNKING_STRATEGY'] == 'FIXED_SIZE':
        return {
            'chunkingStrategy': 'FIXED_SIZE',
            'fixedSizeChunkingConfiguration': {
                'maxTokens': int(os.environ['FIXED_SIZE_MAX_TOKENS']),
                'overlapPercentage': int(os.environ['FIXED_SIZE_OVERLAP_PERCENT']),
            },
        }
    return {
        'chunkingStrategy': 'HIERARCHICAL',
        'hierarchicalChunkingConfiguration': {
            # Parent first, then child.
            'levelConfigurations': [
                {'maxTokens': int(os.environ['KB_PARENT_MAX_TOKENS'])},
                {'maxTokens': int(os.environ['KB_CHILD_MAX_TOKENS'])},
            ],
            'overlapTokens': int(os.environ['KB_CHUNK_OVERLAP_TOKENS']),
        },
    }


def describe_chunking(cfg):
    if not cfg:
        return 'default (not set; ~300-token chunks)'
    strategy = cfg.get('chunkingStrategy')
    if strategy == 'HIERARCHICAL':
        h = cfg.get('hierarchicalChunkingConfiguration', {})
        levels = [lv.get('maxTokens') for lv in h.get('levelConfigurations', [])]
        return f"HIERARCHICAL levels={levels} overlapTokens={h.get('overlapTokens')}"
    if strategy == 'FIXED_SIZE':
        f = cfg.get('fixedSizeChunkingConfiguration', {})
        return f"FIXED_SIZE maxTokens={f.get('maxTokens')} overlapPercentage={f.get('overlapPercentage')}"
    return str(strategy)


def normalized(cfg):
    # Reduce a chunking config to the fields that matter for comparison.
    if not cfg:
        return None
    strategy = cfg.get('chunkingStrategy')
    if strategy == 'HIERARCHICAL':
        h = cfg.get('hierarchicalChunkingConfiguration', {})
        return ('HIERARCHICAL',
                tuple(lv.get('maxTokens') for lv in h.get('levelConfigurations', [])),
                h.get('overlapTokens'))
    if strategy == 'FIXED_SIZE':
        f = cfg.get('fixedSizeChunkingConfiguration', {})
        return ('FIXED_SIZE', f.get('maxTokens'), f.get('overlapPercentage'))
    return (strategy,)


ds_id = None
for page in agent.get_paginator('list_data_sources').paginate(knowledgeBaseId=kb_id):
    for ds in page['dataSourceSummaries']:
        if ds['name'] == ds_name:
            ds_id = ds['dataSourceId']
if ds_id:
    log(f"✓ Data source '{ds_name}' already exists: {ds_id}")
    live = agent.get_data_source(knowledgeBaseId=kb_id, dataSourceId=ds_id)['dataSource']
    live_cfg = live.get('vectorIngestionConfiguration', {}).get('chunkingConfiguration')
    want_cfg = desired_chunking()
    if normalized(live_cfg) != normalized(want_cfg):
        log("⚠️  WARNING: existing data source chunking differs from the requested settings.")
        log(f"     live:      {describe_chunking(live_cfg)}")
        log(f"     requested: {describe_chunking(want_cfg)}")
        log("     Bedrock cannot change chunking on an existing data source (UpdateDataSource")
        log("     rejects it). Nothing was changed. To apply the new chunking you must delete")
        log("     this data source (and recreate it by re-running this script), then re-ingest")
        log("     the corpus with scripts/sync_knowledge_base.py. Re-check the relevance")
        log("     threshold with scripts/evaluate_knowledge_base.py afterwards.")
    else:
        log(f"✓ Chunking already matches: {describe_chunking(live_cfg)}")
else:
    log(f"  Creating data source '{ds_name}' with {describe_chunking(desired_chunking())}...")
    resp = agent.create_data_source(
        knowledgeBaseId=kb_id,
        name=ds_name,
        description='Corpus documents (evaluation_set.json is never uploaded under this prefix)',
        dataSourceConfiguration={
            'type': 'S3',
            's3Configuration': {
                'bucketArn': f"arn:aws:s3:::{os.environ['CORPUS_BUCKET']}",
                'inclusionPrefixes': [os.environ['CORPUS_PREFIX']],
                'bucketOwnerAccountId': account,
            },
        },
        # RETAIN: deleting the data source never touches the vector index, so
        # cleanup order (data source -> KB -> index) cannot fail on a missing index.
        dataDeletionPolicy='RETAIN',
        vectorIngestionConfiguration={'chunkingConfiguration': desired_chunking()},
    )
    ds_id = resp['dataSource']['dataSourceId']
    log(f"✓ Data source created: {ds_id}")

print(f"__KB_IDS__{kb_id},{ds_id}")
PYEOF
)

KB_IDS=$(echo "$KB_RAW" | grep '^__KB_IDS__' | sed 's/^__KB_IDS__//' | head -n1)
if [ -z "$KB_IDS" ]; then
    echo "❌ Knowledge Base provisioning failed — no IDs returned."
    exit 1
fi
KNOWLEDGE_BASE_ID="${KB_IDS%%,*}"
KNOWLEDGE_BASE_DATA_SOURCE_ID="${KB_IDS##*,}"

cat > "$ENV_FILE" << EOF
# Generated by scripts/provision_knowledge_base.sh — local only, git-ignored
KNOWLEDGE_BASE_ID=$KNOWLEDGE_BASE_ID
KNOWLEDGE_BASE_DATA_SOURCE_ID=$KNOWLEDGE_BASE_DATA_SOURCE_ID
KNOWLEDGE_BASE_VECTOR_STORE=$KB_VECTOR_STORE
EOF

echo ""
echo "============================================"
echo "  ✅ Knowledge Base provisioned"
echo "============================================"
echo "  Knowledge Base ID: $KNOWLEDGE_BASE_ID"
echo "  Data Source ID:    $KNOWLEDGE_BASE_DATA_SOURCE_ID"
echo "  Vector store:      $KB_VECTOR_STORE"
echo "  Corpus bucket:     s3://$CORPUS_BUCKET/$CORPUS_PREFIX"
echo "  Saved to:          $ENV_FILE"
if [ "$KB_VECTOR_STORE" = "OPENSEARCH_SERVERLESS" ]; then
    echo "  ⚠️  The OpenSearch Serverless collection bills hourly until ./cleanup.sh removes it."
fi
echo ""
echo "Next: upload the corpus, then sync:"
echo "  aws s3 sync knowledge_base_docs/ s3://$CORPUS_BUCKET/$CORPUS_PREFIX --exclude evaluation_set.json --region $REGION"
echo "  set -a; source .knowledge_base.env; set +a; python scripts/sync_knowledge_base.py"
echo ""
