#!/bin/bash
# ============================================================================
# Financial Advisor — Provision Knowledge Base (RAG) resources
# ============================================================================
# Idempotently creates, in us-east-1:
#   1. Corpus_Bucket        S3 bucket (SSE-S3, block public access) for documents
#   2. S3 vector bucket     + vector index (1024-dim, float32, cosine)
#   3. KB service role      read-only on Corpus_Bucket, invoke Titan V2 only,
#                           s3vectors access scoped to the one index
#   4. Bedrock Knowledge Base (s3VectorsConfiguration, Titan Text Embeddings V2)
#   5. S3 data source       over the Corpus_Bucket "corpus/" prefix, with
#                           HIERARCHICAL chunking (parent 1500 / child 300 /
#                           overlap 60 tokens) unless overridden
#
# Writes KNOWLEDGE_BASE_ID and KNOWLEDGE_BASE_DATA_SOURCE_ID to
# .knowledge_base.env (git-ignored) and prints them.
#
# Usage:
#   ./scripts/provision_knowledge_base.sh --dry-run   # print plan, change nothing
#   ./scripts/provision_knowledge_base.sh             # create resources (billed)
#   ./setup.sh --with-knowledge-base                  # same, as part of setup
#
# Chunking (optional environment overrides, validated before anything runs):
#   KB_CHUNKING_STRATEGY       HIERARCHICAL (default) | FIXED_SIZE (300 tokens, 20% overlap)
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
#   - Steps use boto3 (python3 heredocs) for S3 Vectors and Bedrock because the
#     installed AWS CLI's `help` output for these services is unreliable.
#     boto3 must be new enough to include the `s3vectors` service.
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
KB_ROLE_NAME="FinanceAdvisorKnowledgeBaseRole-$REGION"
CORPUS_PREFIX="corpus/"
ENV_FILE="$PROJECT_DIR/.knowledge_base.env"

# ----------------------------------------------------------------------------
# Chunking configuration (validated up front, before any AWS call)
# Ranges come from the bedrock-agent service model: level maxTokens 1-8192,
# overlapTokens >= 1, FIXED_SIZE overlapPercentage 1-99.
# ----------------------------------------------------------------------------
KB_CHUNKING_STRATEGY="${KB_CHUNKING_STRATEGY:-HIERARCHICAL}"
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

echo "============================================"
echo "  Knowledge Base Provisioning"
echo "============================================"
echo ""
if [ "$DRY_RUN" = "1" ]; then
    echo "🔎 DRY RUN — no AWS resources will be created or modified."
fi
echo "Region: $REGION"
echo "Chunking: $CHUNKING_SUMMARY"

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
    echo "  2. S3 vector bucket    $VECTOR_BUCKET"
    echo "     S3 vector index     $VECTOR_INDEX_NAME (dimension=$EMBEDDING_DIMENSIONS, float32, cosine)"
    echo "  3. IAM role            $KB_ROLE_NAME"
    echo "       s3:ListBucket/GetObject on $CORPUS_BUCKET (read-only)"
    echo "       bedrock:InvokeModel on $EMBEDDING_MODEL_ARN only"
    echo "       s3vectors:{GetIndex,PutVectors,GetVectors,DeleteVectors,QueryVectors} on $VECTOR_INDEX_ARN"
    echo "  4. Bedrock Knowledge Base  $KB_NAME (S3_VECTORS storage, $EMBEDDING_MODEL_ID)"
    echo "  5. Bedrock data source     $DS_NAME (s3://$CORPUS_BUCKET/$CORPUS_PREFIX; evaluation_set.json is never uploaded there)"
    echo "       chunking: $CHUNKING_SUMMARY"
    echo "Would write: $ENV_FILE (KNOWLEDGE_BASE_ID, KNOWLEDGE_BASE_DATA_SOURCE_ID)"
    echo ""
    echo "✓ Dry run complete. No changes were made."
    exit 0
fi

# ----------------------------------------------------------------------------
# Preflight: boto3 must know the s3vectors service
# ----------------------------------------------------------------------------
python3 -c "
import boto3
boto3.client('s3vectors', region_name='$REGION')
" 2>/dev/null || {
    echo "❌ python3 boto3 does not support 's3vectors'. Upgrade: python3 -m pip install --upgrade boto3"
    exit 1
}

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

echo ""

# ----------------------------------------------------------------------------
# Step 3: Knowledge Base service role
# ----------------------------------------------------------------------------
echo "━━━ Step 3: Knowledge Base service role ━━━"

REGION="$REGION" AWS_ACCOUNT="$AWS_ACCOUNT" KB_ROLE_NAME="$KB_ROLE_NAME" \
CORPUS_BUCKET="$CORPUS_BUCKET" EMBEDDING_MODEL_ARN="$EMBEDDING_MODEL_ARN" \
VECTOR_INDEX_ARN="$VECTOR_INDEX_ARN" python3 - <<'PYEOF'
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
        {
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
        },
    ],
}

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


kb_id = find_kb()
if kb_id:
    log(f"✓ Knowledge Base '{kb_name}' already exists: {kb_id}")
else:
    log(f"  Creating Knowledge Base '{kb_name}'...")
    last_err = None
    for attempt in range(6):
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
                storageConfiguration={
                    'type': 'S3_VECTORS',
                    's3VectorsConfiguration': {'indexArn': os.environ['VECTOR_INDEX_ARN']},
                },
            )
            kb_id = resp['knowledgeBase']['knowledgeBaseId']
            break
        except ClientError as e:
            # Newly created IAM roles can take a while to become assumable.
            last_err = e
            if e.response['Error']['Code'] == 'ValidationException' and attempt < 5:
                log("  Role not yet usable, retrying in 10s...")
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
EOF

echo ""
echo "============================================"
echo "  ✅ Knowledge Base provisioned"
echo "============================================"
echo "  Knowledge Base ID: $KNOWLEDGE_BASE_ID"
echo "  Data Source ID:    $KNOWLEDGE_BASE_DATA_SOURCE_ID"
echo "  Corpus bucket:     s3://$CORPUS_BUCKET/$CORPUS_PREFIX"
echo "  Saved to:          $ENV_FILE"
echo ""
echo "Next: upload the corpus, then sync:"
echo "  aws s3 sync knowledge_base_docs/ s3://$CORPUS_BUCKET/$CORPUS_PREFIX --exclude evaluation_set.json --region $REGION"
echo "  set -a; source .knowledge_base.env; set +a; python scripts/sync_knowledge_base.py"
echo ""
