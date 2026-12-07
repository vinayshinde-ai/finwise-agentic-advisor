#!/bin/bash
# ============================================================================
# Financial Advisor — Deploy to AgentCore
# ============================================================================
# Deploys the agent to AWS Bedrock AgentCore and updates the frontend config.
#
# Prerequisites:
#   - setup.sh has been run successfully
#   - .venv is activated
#
# Usage:
#   chmod +x deploy.sh
#   ./deploy.sh
# ============================================================================

set -e

PROJECT_DIR="$(cd "$(dirname "$0")" && pwd)"
REGION="us-east-1"

echo "============================================"
echo "  Financial Advisor — Deploy to AgentCore"
echo "============================================"
echo ""

cd "$PROJECT_DIR"
source .venv/bin/activate

# Get AWS account
AWS_ACCOUNT=$(aws sts get-caller-identity --query Account --output text)
echo "AWS Account: $AWS_ACCOUNT"
echo "Region: $REGION"
echo ""

# ----------------------------------------------------------------------------
# Step 1: Build and Deploy via AgentCore Starter Toolkit
# ----------------------------------------------------------------------------
echo "━━━ Step 1: Deploying agent to AgentCore ━━━"

# Memory id for cross-session persistence. The memory MUST exist in $REGION, so
# this step verifies a candidate id (MEMORY_ID env var, else the yaml's memory_id)
# with GetMemory, then falls back to an ACTIVE FinancialAdvisorMemory-* in this
# region, and finally creates one (same strategies as AWS_Deployment.ipynb).
# The id is never taken on trust, so the runtime can't point at a missing memory.
CANDIDATE_MEMORY_ID="${MEMORY_ID:-$(grep 'memory_id:' .bedrock_agentcore.yaml 2>/dev/null | awk '{print $2}' | head -n1)}"
export REGION CANDIDATE_MEMORY_ID
MEMORY_ID=$(python3 - <<'PYEOF'
import os, sys, time, boto3
from botocore.exceptions import ClientError

region = os.environ['REGION']
cand = os.environ.get('CANDIDATE_MEMORY_ID') or ''
c = boto3.client('bedrock-agentcore-control', region_name=region)

def status(mid):
    try:
        return c.get_memory(memoryId=mid)['memory']['status']
    except ClientError:
        return None

def wait(mid):
    for _ in range(60):
        st = status(mid)
        if st == 'ACTIVE':
            return True
        if st in (None, 'FAILED'):
            return False
        time.sleep(10)
    return False

mid = None
if cand and status(cand) in ('ACTIVE', 'CREATING'):
    mid = cand
if not mid:
    for m in c.list_memories().get('memories', []):
        if m['id'].startswith('FinancialAdvisorMemory') and m.get('status') == 'ACTIVE':
            mid = m['id']
            break
if not mid:
    print(f'Creating AgentCore memory in {region} ...', file=sys.stderr)
    r = c.create_memory(
        name='FinancialAdvisorMemory',
        description='Memory for personal finance advisor agent',
        eventExpiryDuration=90,
        memoryStrategies=[
            {'semanticMemoryStrategy': {'name': 'financial_facts', 'namespaces': ['finance/user/{actorId}/facts']}},
            {'userPreferenceMemoryStrategy': {'name': 'user_preferences', 'namespaces': ['finance/user/{actorId}/preferences']}},
            {'summaryMemoryStrategy': {'name': 'conversation_summary', 'namespaces': ['finance/user/{actorId}/sessions/{sessionId}']}},
        ],
    )
    mid = r['memory']['id']
if not wait(mid):
    print(f'Memory {mid} did not become ACTIVE', file=sys.stderr)
    sys.exit(1)
print(mid)
PYEOF
)

# Fail loudly rather than deploy a memory-disabled runtime by accident.
if [ -z "$MEMORY_ID" ]; then
  echo "❌ ERROR: could not resolve or create an AgentCore memory in $REGION." >&2
  exit 1
fi
echo "✓ Using AgentCore memory id: $MEMORY_ID (verified ACTIVE in $REGION)"

# Least-privilege memory access for the runtime role, scoped to this one memory.
# AmazonBedrockFullAccess does not cover bedrock-agentcore:* actions; without this
# every memory call fails with AccessDenied (and the agent silently runs without memory).
RUNTIME_ROLE_NAME="${EXECUTION_ROLE_NAME:-AmazonBedrockAgentCoreSDKRuntime-$REGION}"
MEMORY_ARN="arn:aws:bedrock-agentcore:$REGION:$AWS_ACCOUNT:memory/$MEMORY_ID"
aws iam put-role-policy --role-name "$RUNTIME_ROLE_NAME" \
    --policy-name AgentCoreMemoryAccess \
    --policy-document '{
        "Version": "2012-10-17",
        "Statement": [{
            "Sid": "AgentCoreMemoryReadWrite",
            "Effect": "Allow",
            "Action": [
                "bedrock-agentcore:CreateEvent",
                "bedrock-agentcore:ListEvents",
                "bedrock-agentcore:GetEvent",
                "bedrock-agentcore:RetrieveMemoryRecords"
            ],
            "Resource": "'"$MEMORY_ARN"'"
        }]
    }'
echo "✓ Inline policy AgentCoreMemoryAccess set on $RUNTIME_ROLE_NAME (memory $MEMORY_ID only)"

# Knowledge base id (RAG). Read from the KNOWLEDGE_BASE_ID env var or from
# .knowledge_base.env (written by scripts/provision_knowledge_base.sh); never
# hardcoded. If absent, deploy without it: the knowledge base tool then returns
# its "not configured" fallback.
if [ -z "${KNOWLEDGE_BASE_ID:-}" ] && [ -f "$PROJECT_DIR/.knowledge_base.env" ]; then
  KNOWLEDGE_BASE_ID=$(grep '^KNOWLEDGE_BASE_ID=' "$PROJECT_DIR/.knowledge_base.env" | head -n1 | cut -d= -f2- | tr -d "\"' ")
fi
KNOWLEDGE_BASE_ID="${KNOWLEDGE_BASE_ID:-}"
# Default threshold depends on the vector store (validated with
# scripts/evaluate_knowledge_base.py): S3 Vectors semantic scores -> 0.59;
# OpenSearch Serverless hybrid scores sit on a lower scale -> 0.4 (94.1% on the
# 34-question set; below 0.4 out-of-corpus questions get answered).
KB_STORE_FOR_THRESHOLD=""
if [ -f "$PROJECT_DIR/.knowledge_base.env" ]; then
  KB_STORE_FOR_THRESHOLD=$(grep '^KNOWLEDGE_BASE_VECTOR_STORE=' "$PROJECT_DIR/.knowledge_base.env" | head -n1 | cut -d= -f2- | tr -d "\"' ")
fi
if [ "$KB_STORE_FOR_THRESHOLD" = "OPENSEARCH_SERVERLESS" ]; then
  KB_DEFAULT_THRESHOLD="0.4"
else
  KB_DEFAULT_THRESHOLD="0.59"
fi
KNOWLEDGE_BASE_RELEVANCE_THRESHOLD="${KNOWLEDGE_BASE_RELEVANCE_THRESHOLD:-$KB_DEFAULT_THRESHOLD}"
if [ -n "$KNOWLEDGE_BASE_ID" ]; then
  echo "✓ Using knowledge base id: $KNOWLEDGE_BASE_ID (relevance threshold $KNOWLEDGE_BASE_RELEVANCE_THRESHOLD)"
else
  echo "⚠️  KNOWLEDGE_BASE_ID not set and .knowledge_base.env not found."
  echo "   Deploying WITHOUT a knowledge base; the knowledge base tool will report it is not configured."
fi
export KNOWLEDGE_BASE_ID KNOWLEDGE_BASE_RELEVANCE_THRESHOLD

# Hybrid search needs OpenSearch Serverless; S3 Vectors only supports semantic search.
# Default KNOWLEDGE_BASE_SEARCH_TYPE to HYBRID only when .knowledge_base.env says so.
if [ -z "${KNOWLEDGE_BASE_SEARCH_TYPE:-}" ] && [ -f "$PROJECT_DIR/.knowledge_base.env" ]; then
  KB_VECTOR_STORE_VALUE=$(grep '^KNOWLEDGE_BASE_VECTOR_STORE=' "$PROJECT_DIR/.knowledge_base.env" | head -n1 | cut -d= -f2- | tr -d "\"' ")
  if [ "$KB_VECTOR_STORE_VALUE" = "OPENSEARCH_SERVERLESS" ]; then
    KNOWLEDGE_BASE_SEARCH_TYPE="HYBRID"
  fi
fi
export KNOWLEDGE_BASE_SEARCH_TYPE="${KNOWLEDGE_BASE_SEARCH_TYPE:-}"

# Cognito identifiers for the inbound JWT authorizer. The browser sends a Cognito
# ACCESS token (Authorization: Bearer <accessToken>) whose `client_id` claim is the
# app CLIENT id. AgentCore's customJWTAuthorizer validates that `client_id` claim
# against allowedClients, so the runtime needs an authorizer scoped to that
# client/pool or it rejects every bearer request with 403. (A Cognito ID token
# carries the client id in `aud` and has no `client_id` claim, so it would be
# rejected with 401 — the access token is the correct bearer.)
# Resolution order: COGNITO_POOL_ID/COGNITO_CLIENT_ID env vars, the project secret
# (agentcore-project-credentials-*), the pool named "agentpool" in $REGION, then
# frontend/.env.local (only if its pool belongs to $REGION). Step 2 below rewrites
# .env.local, so capture the values first. Nothing secret is printed.
export REGION PROJECT_DIR
DISCOVERED=$(python3 - <<'PYEOF'
import os, json, boto3
region = os.environ['REGION']
pool = os.environ.get('COGNITO_POOL_ID', '')
client = os.environ.get('COGNITO_CLIENT_ID', '')
if not (pool and client):
    try:
        sm = boto3.client('secretsmanager', region_name=region)
        for s in sm.list_secrets(Filters=[{'Key': 'name', 'Values': ['agentcore-project-credentials']}]).get('SecretList', []):
            d = json.loads(sm.get_secret_value(SecretId=s['ARN'])['SecretString'])
            if d.get('pool_id', '').startswith(region + '_'):
                pool = pool or d['pool_id']
                client = client or d.get('client_id', '')
                break
    except Exception:
        pass
if not pool:
    try:
        cg = boto3.client('cognito-idp', region_name=region)
        for p in cg.list_user_pools(MaxResults=60).get('UserPools', []):
            if p['Name'] == 'agentpool':
                pool = p['Id']
                break
    except Exception:
        pass
if not (pool and client):
    env = {}
    try:
        for line in open(os.path.join(os.environ['PROJECT_DIR'], 'frontend', '.env.local')):
            if '=' in line and not line.startswith('#'):
                k, v = line.strip().split('=', 1)
                env[k] = v
    except OSError:
        pass
    ep = env.get('NEXT_PUBLIC_COGNITO_USER_POOL_ID', '')
    if ep.startswith(region + '_'):
        pool = pool or ep
        client = client or env.get('NEXT_PUBLIC_COGNITO_CLIENT_ID', '')
print(pool, client)
PYEOF
)
COGNITO_POOL_ID=$(echo "$DISCOVERED" | awk '{print $1}')
COGNITO_CLIENT_ID=$(echo "$DISCOVERED" | awk '{print $2}')

# Never deploy an authorizer with blank clients — that would lock everyone out.
if [ -z "$COGNITO_CLIENT_ID" ] || [ -z "$COGNITO_POOL_ID" ]; then
  echo "❌ ERROR: could not determine the Cognito pool/client for $REGION." >&2
  echo "   Export COGNITO_POOL_ID and COGNITO_CLIENT_ID, or run setup.sh first." >&2
  exit 1
fi
echo "✓ Using Cognito client id: $COGNITO_CLIENT_ID"
echo "✓ Using Cognito pool id: $COGNITO_POOL_ID"

# The starter toolkit reuses existing entries in .bedrock_agentcore.yaml. If the file
# was generated for another region, back it up and let configure() regenerate it.
if [ -f .bedrock_agentcore.yaml ] && ! grep -q "region: $REGION" .bedrock_agentcore.yaml; then
  BACKUP=".bedrock_agentcore.yaml.$(grep -m1 'region:' .bedrock_agentcore.yaml | awk '{print $2}').bak"
  [ -f "$BACKUP" ] || cp .bedrock_agentcore.yaml "$BACKUP"
  rm .bedrock_agentcore.yaml
  echo "✓ Stale .bedrock_agentcore.yaml backed up to $BACKUP; it will be regenerated for $REGION"
fi

# Use the starter toolkit to deploy.
# Values are passed via the environment (not string-spliced into Python literals)
# so a stray quote/newline in a derived value cannot break or inject the heredoc.
export AWS_ACCOUNT REGION MEMORY_ID COGNITO_CLIENT_ID COGNITO_POOL_ID KNOWLEDGE_BASE_ID KNOWLEDGE_BASE_RELEVANCE_THRESHOLD

# Platform settings (Gateway URL, VPC subnets/security groups) from scripts/deploy_platform.sh.
# Values are read line by line, never sourced, so the file cannot run code.
if [ -f "$PROJECT_DIR/.platform.env" ]; then
  for KEY in GATEWAY_URL RUNTIME_SUBNET_IDS RUNTIME_SECURITY_GROUP_IDS; do
    if [ -z "${!KEY:-}" ]; then
      VALUE=$(grep "^$KEY=" "$PROJECT_DIR/.platform.env" | head -n1 | cut -d= -f2- | tr -d "\"' ")
      [ -n "$VALUE" ] && export "$KEY=$VALUE"
    fi
  done
fi
[ -n "${GATEWAY_URL:-}" ] && echo "✓ Using AgentCore Gateway: $GATEWAY_URL"
export GATEWAY_URL RUNTIME_SUBNET_IDS RUNTIME_SECURITY_GROUP_IDS
python3 -c "
import os
from bedrock_agentcore_starter_toolkit import Runtime

region = os.environ['REGION']
pool_id = os.environ['COGNITO_POOL_ID']
client_id = os.environ['COGNITO_CLIENT_ID']
# Inbound JWT authorizer so the runtime validates the Cognito ACCESS-token bearer
# the browser sends. The authorizer checks the token's \`client_id\` claim against
# allowedClients, which holds the app CLIENT id (present as \`client_id\` on Cognito
# access tokens; a Cognito ID token lacks that claim and is rejected with 401).
auth_config = {
    'customJWTAuthorizer': {
        'allowedClients': [client_id],
        'discoveryUrl': f'https://cognito-idp.{region}.amazonaws.com/{pool_id}/.well-known/openid-configuration',
    }
}
runtime = Runtime()
runtime.configure(
    entrypoint='main.py',
    execution_role=os.environ.get('EXECUTION_ROLE_ARN') or f\"arn:aws:iam::{os.environ['AWS_ACCOUNT']}:role/AmazonBedrockAgentCoreSDKRuntime-{os.environ['REGION']}\",
    auto_create_execution_role=False,
    auto_create_ecr=True,
    requirements_file='requirements.txt',
    region=os.environ['REGION'],
    agent_name='personal_finance_agent',
    authorizer_configuration=auth_config,
)
env_vars = {
    'OTEL_PYTHON_EXCLUDED_URLS': '/ping,/invocations',
    'AGENTCORE_MEMORY_ID': os.environ.get('MEMORY_ID', ''),
}
# Knowledge base (RAG): the id is only set when configured; the threshold always has a value.
env_vars['KNOWLEDGE_BASE_RELEVANCE_THRESHOLD'] = os.environ['KNOWLEDGE_BASE_RELEVANCE_THRESHOLD']
if os.environ.get('KNOWLEDGE_BASE_ID'):
    env_vars['KNOWLEDGE_BASE_ID'] = os.environ['KNOWLEDGE_BASE_ID']
    for opt in ('KNOWLEDGE_BASE_MAX_RESULTS', 'KNOWLEDGE_BASE_TIMEOUT_SECONDS',
                'KNOWLEDGE_BASE_SEARCH_TYPE', 'KNOWLEDGE_BASE_RERANK_MODEL_ARN',
                'KNOWLEDGE_BASE_CANDIDATE_RESULTS', 'KNOWLEDGE_BASE_RERANK_THRESHOLD',
                'KNOWLEDGE_BASE_METADATA_FILTER'):
        if os.environ.get(opt):
            env_vars[opt] = os.environ[opt]
# Customer data tools over MCP (AgentCore Gateway), set by scripts/deploy_platform.sh.
if os.environ.get('GATEWAY_URL'):
    env_vars['GATEWAY_URL'] = os.environ['GATEWAY_URL']
result = runtime.launch(env_vars=env_vars)
print(f'Agent ARN: {result.agent_arn}')
print(f'Agent ID: {result.agent_id}')
" 2>&1 | tee /tmp/deploy_output.txt

# Extract the runtime ARN
AGENT_ARN=$(grep "Agent ARN:" /tmp/deploy_output.txt | awk '{print $NF}' || echo "")
AGENT_ID=$(grep "Agent ID:" /tmp/deploy_output.txt | awk '{print $NF}' || echo "")

if [ -z "$AGENT_ARN" ]; then
    echo "⚠️  Could not extract agent ARN from deployment output."
    echo "  Check the output above and update frontend/.env.local manually."
    echo ""
    echo "  Expected format for NEXT_PUBLIC_AGENTCORE_ENDPOINT:"
    echo "  https://bedrock-agentcore.$REGION.amazonaws.com/runtimes/{URL_ENCODED_ARN}/invocations"
    exit 1
fi

echo ""
echo "✓ Agent deployed successfully"
echo "  ARN: $AGENT_ARN"
echo "  ID: $AGENT_ID"

# Settings the toolkit does not manage: forward Authorization (per-user identity and
# Gateway calls) and VPC networking. The toolkit resets them on every launch.
echo ""
echo "━━━ Step 1b: Applying runtime header and network settings ━━━"
python3 -u "$PROJECT_DIR/scripts/apply_runtime_config.py" --runtime-id "$AGENT_ID"

# ----------------------------------------------------------------------------
# Step 2: Update Frontend Config
# ----------------------------------------------------------------------------
echo ""
echo "━━━ Step 2: Updating frontend configuration ━━━"

# URL-encode the ARN (read via env so an unexpected char cannot break/inject the one-liner)
ENCODED_ARN=$(AGENT_ARN="$AGENT_ARN" python3 -c "import os, urllib.parse; print(urllib.parse.quote(os.environ['AGENT_ARN'], safe=''))")

# Cognito config resolved in Step 1
POOL_ID="$COGNITO_POOL_ID"
CLIENT_ID="$COGNITO_CLIENT_ID"

# Write updated .env.local
cat > "$PROJECT_DIR/frontend/.env.local" << EOF
# AgentCore Runtime Endpoint
NEXT_PUBLIC_AGENTCORE_ENDPOINT=https://bedrock-agentcore.$REGION.amazonaws.com/runtimes/$ENCODED_ARN/invocations

# Cognito configuration
NEXT_PUBLIC_COGNITO_USER_POOL_ID=$POOL_ID
NEXT_PUBLIC_COGNITO_CLIENT_ID=$CLIENT_ID
NEXT_PUBLIC_COGNITO_REGION=$REGION
EOF

echo "✓ Frontend .env.local updated with runtime endpoint"

# ----------------------------------------------------------------------------
# Summary
# ----------------------------------------------------------------------------
echo ""
echo "============================================"
echo "  ✅ Deployment Complete!"
echo "============================================"
echo ""
echo "Agent Runtime: $AGENT_ID"
echo "Endpoint: https://bedrock-agentcore.$REGION.amazonaws.com/runtimes/$ENCODED_ARN/invocations"
echo ""
echo "Next step: Deploy frontend to Amplify"
echo "  ./deploy-frontend.sh"
echo ""
