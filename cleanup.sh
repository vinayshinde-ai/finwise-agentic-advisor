#!/bin/bash
# ============================================================================
# Financial Advisor — Cleanup All AWS Resources
# ============================================================================
# Removes all AWS resources created by this project.
#
# Usage:
#   chmod +x cleanup.sh
#   ./cleanup.sh
# ============================================================================

set -e

PROJECT_DIR="$(cd "$(dirname "$0")" && pwd)"
REGION="us-east-1"

echo "============================================"
echo "  Financial Advisor — Resource Cleanup"
echo "============================================"
echo ""
echo "⚠️  This will DELETE all AWS resources created by this project."
echo "  Region: $REGION"
echo ""
read -p "Are you sure? (yes/no): " CONFIRM
if [ "$CONFIRM" != "yes" ]; then
    echo "Cancelled."
    exit 0
fi

cd "$PROJECT_DIR"
source .venv/bin/activate 2>/dev/null || true

echo ""

# ----------------------------------------------------------------------------
# Step 1: Delete AgentCore Runtime
# ----------------------------------------------------------------------------
echo "━━━ Step 1: Deleting AgentCore Runtime ━━━"

REGION="$REGION" python3 -c "
import os, boto3
client = boto3.client('bedrock-agentcore-control', region_name=os.environ['REGION'])
try:
    runtimes = client.list_agent_runtimes()
    for rt in runtimes.get('agentRuntimes', []):
        if 'personal_finance_agent' in rt['agentRuntimeName']:
            print(f'  Deleting runtime: {rt[\"agentRuntimeId\"]}')
            client.delete_agent_runtime(agentRuntimeId=rt['agentRuntimeId'])
            print(f'  ✓ Runtime deleted')
except Exception as e:
    print(f'  ⚠️  Could not delete runtime: {e}')
" 2>/dev/null || echo "  ⚠️  Runtime cleanup skipped"

echo ""

# ----------------------------------------------------------------------------
# Step 1b: Delete AgentCore Memory
# ----------------------------------------------------------------------------
echo "━━━ Step 1b: Deleting AgentCore Memory ━━━"

# The agent's cross-session memory resource (created with name 'FinancialAdvisorMemory').
# Match by exact name prefix so we only delete this project's memory, not others.
REGION="$REGION" python3 -c "
import os, boto3
client = boto3.client('bedrock-agentcore-control', region_name=os.environ['REGION'])
try:
    deleted = False
    for mem in client.list_memories().get('memories', []):
        mem_id = mem.get('id') or mem.get('memoryId', '')
        if mem_id.startswith('FinancialAdvisorMemory'):
            print(f'  Deleting memory: {mem_id}')
            client.delete_memory(memoryId=mem_id)
            print('  ✓ Memory delete requested (completes asynchronously)')
            deleted = True
    if not deleted:
        print('  No project memory found')
except Exception as e:
    print(f'  ⚠️  Could not delete memory: {e}')
" 2>/dev/null || echo "  ⚠️  Memory cleanup skipped"

echo ""

# ----------------------------------------------------------------------------
# Step 2: Delete Bedrock Guardrail
# ----------------------------------------------------------------------------
echo "━━━ Step 2: Deleting Bedrock Guardrail ━━━"

python3 -c "
from utils.guardrail import delete_guardrail
delete_guardrail()
" 2>/dev/null || echo "  ⚠️  Guardrail cleanup skipped"

echo ""

# ----------------------------------------------------------------------------
# Step 3: Delete Cognito User Pool
# ----------------------------------------------------------------------------
echo "━━━ Step 3: Deleting Cognito User Pool ━━━"

# Delete ONLY the project's exact pool ("agentpool"). A substring sweep over all
# pools (matching 'finance'/'agentcore') was removed: on a shared account it could
# delete unrelated projects' pools. delete_cognito_user_pool() finds 'agentpool' by
# exact name.
python3 -c "
from utils.agentcore_utils import delete_cognito_user_pool
delete_cognito_user_pool()
" 2>/dev/null || echo "  ⚠️  Cognito cleanup skipped"

echo ""

# ----------------------------------------------------------------------------
# Step 4: Delete IAM Role
# ----------------------------------------------------------------------------
echo "━━━ Step 4: Cleaning up IAM role ━━━"

ROLE_NAME="AmazonBedrockAgentCoreSDKRuntime-$REGION"

# Detach policies first
for POLICY in "arn:aws:iam::aws:policy/AmazonBedrockFullAccess" \
              "arn:aws:iam::aws:policy/CloudWatchLogsFullAccess" \
              "arn:aws:iam::aws:policy/AmazonEC2ContainerRegistryReadOnly"; do
    aws iam detach-role-policy --role-name "$ROLE_NAME" --policy-arn "$POLICY" 2>/dev/null || true
done

# Delete inline policies
for POLICY_NAME in $(aws iam list-role-policies --role-name "$ROLE_NAME" --query 'PolicyNames[]' --output text 2>/dev/null || echo ""); do
    aws iam delete-role-policy --role-name "$ROLE_NAME" --policy-name "$POLICY_NAME" 2>/dev/null || true
done

# Delete the role
aws iam delete-role --role-name "$ROLE_NAME" 2>/dev/null && \
    echo "  ✓ IAM role '$ROLE_NAME' deleted" || \
    echo "  ⚠️  Could not delete IAM role"

# Delete CodeBuild role
CODEBUILD_ROLE=$(aws iam list-roles --query "Roles[?contains(RoleName, 'AgentCoreSDKCodeBuild')].RoleName" --output text 2>/dev/null || echo "")
if [ -n "$CODEBUILD_ROLE" ]; then
    for POLICY in $(aws iam list-attached-role-policies --role-name "$CODEBUILD_ROLE" --query 'AttachedPolicies[].PolicyArn' --output text 2>/dev/null); do
        aws iam detach-role-policy --role-name "$CODEBUILD_ROLE" --policy-arn "$POLICY" 2>/dev/null || true
    done
    for POLICY_NAME in $(aws iam list-role-policies --role-name "$CODEBUILD_ROLE" --query 'PolicyNames[]' --output text 2>/dev/null); do
        aws iam delete-role-policy --role-name "$CODEBUILD_ROLE" --policy-name "$POLICY_NAME" 2>/dev/null || true
    done
    aws iam delete-role --role-name "$CODEBUILD_ROLE" 2>/dev/null && \
        echo "  ✓ CodeBuild role '$CODEBUILD_ROLE' deleted" || true
fi

# Delete Amplify service role(s) used by this project. Handles both the legacy
# name (AmplifyServiceRole) and the CodeCommit access role created when the
# Amplify app is connected to the CodeCommit repo (AmplifyCodeCommitAccessRole).
for AMPLIFY_ROLE in AmplifyServiceRole AmplifyCodeCommitAccessRole; do
    if aws iam get-role --role-name "$AMPLIFY_ROLE" &>/dev/null 2>&1; then
        # Detach managed policies
        for POLICY in $(aws iam list-attached-role-policies --role-name "$AMPLIFY_ROLE" --query 'AttachedPolicies[].PolicyArn' --output text 2>/dev/null); do
            aws iam detach-role-policy --role-name "$AMPLIFY_ROLE" --policy-arn "$POLICY" 2>/dev/null || true
        done
        # Delete inline policies (e.g. CodeCommitReadFinanceAdvisor)
        for POLICY_NAME in $(aws iam list-role-policies --role-name "$AMPLIFY_ROLE" --query 'PolicyNames[]' --output text 2>/dev/null); do
            aws iam delete-role-policy --role-name "$AMPLIFY_ROLE" --policy-name "$POLICY_NAME" 2>/dev/null || true
        done
        aws iam delete-role --role-name "$AMPLIFY_ROLE" 2>/dev/null && \
            echo "  ✓ Amplify role '$AMPLIFY_ROLE' deleted" || true
    fi
done

echo ""

# ----------------------------------------------------------------------------
# Step 5: Delete S3 Buckets
# ----------------------------------------------------------------------------
echo "━━━ Step 5: Cleaning up S3 buckets ━━━"

AWS_ACCOUNT=$(aws sts get-caller-identity --query Account --output text 2>/dev/null || echo "")
for BUCKET in $(aws s3 ls --region "$REGION" 2>/dev/null | awk '{print $3}' | grep -i "bedrock-agentcore"); do
    echo "  Deleting bucket: $BUCKET"
    aws s3 rb "s3://$BUCKET" --force --region "$REGION" 2>/dev/null && \
        echo "  ✓ Deleted" || echo "  ⚠️  Could not delete"
done

echo ""

# ----------------------------------------------------------------------------
# Step 6: Delete ECR Repository
# ----------------------------------------------------------------------------
echo "━━━ Step 6: Cleaning up ECR ━━━"

# Match the project's own repo prefix (toolkit names it
# bedrock-agentcore-personal_finance_agent*), not every bedrock-agentcore repo.
for REPO in $(aws ecr describe-repositories --region "$REGION" --query 'repositories[?contains(repositoryName, `bedrock-agentcore-personal_finance_agent`)].repositoryName' --output text 2>/dev/null); do
    echo "  Deleting ECR repo: $REPO"
    aws ecr delete-repository --repository-name "$REPO" --force --region "$REGION" 2>/dev/null && \
        echo "  ✓ Deleted" || echo "  ⚠️  Could not delete"
done

echo ""

# ----------------------------------------------------------------------------
# Step 7: Delete CodeBuild Project
# ----------------------------------------------------------------------------
echo "━━━ Step 7: Cleaning up CodeBuild ━━━"

# Match the project's own CodeBuild project prefix only, not every bedrock-agentcore project.
for PROJECT in $(aws codebuild list-projects --region "$REGION" --query 'projects' --output text 2>/dev/null | tr '\t' '\n' | grep "bedrock-agentcore-personal_finance_agent"); do
    echo "  Deleting project: $PROJECT"
    aws codebuild delete-project --name "$PROJECT" --region "$REGION" 2>/dev/null && \
        echo "  ✓ Deleted" || echo "  ⚠️  Could not delete"
done

echo ""

# ----------------------------------------------------------------------------
# Step 8: Delete Amplify App
# ----------------------------------------------------------------------------
echo "━━━ Step 8: Cleaning up Amplify ━━━"

# Match the exact app name created by deploy-frontend.sh (APP_NAME="finance-advisor-ui"),
# not any app whose name merely contains "finance-advisor".
for APP_ID in $(aws amplify list-apps --region "$REGION" --query "apps[?name=='finance-advisor-ui'].appId" --output text 2>/dev/null); do
    echo "  Deleting Amplify app: $APP_ID"
    aws amplify delete-app --app-id "$APP_ID" --region "$REGION" 2>/dev/null && \
        echo "  ✓ Deleted" || echo "  ⚠️  Could not delete"
done

echo ""

# ----------------------------------------------------------------------------
# Step 9: Delete CodeCommit Repository
# ----------------------------------------------------------------------------
echo "━━━ Step 9: Cleaning up CodeCommit ━━━"

aws codecommit delete-repository --repository-name "finance-advisor-frontend" --region "$REGION" 2>/dev/null && \
    echo "  ✓ CodeCommit repo deleted" || echo "  ⚠️  No CodeCommit repo found"

echo ""

# ----------------------------------------------------------------------------
# Step 10: Delete Secrets Manager entries
# ----------------------------------------------------------------------------
echo "━━━ Step 10: Cleaning up Secrets Manager ━━━"

REGION="$REGION" python3 -c "
import os, boto3
client = boto3.client('secretsmanager', region_name=os.environ['REGION'])
try:
    secrets = client.list_secrets(
        Filters=[{'Key': 'name', 'Values': ['agentcore-project-credentials']}]
    )
    active = [s for s in secrets.get('SecretList', []) if not s.get('DeletedDate')]
    for secret in active:
        print(f'  Deleting secret: {secret[\"Name\"]}')
        client.delete_secret(SecretId=secret['Name'], ForceDeleteWithoutRecovery=True)
        print(f'  ✓ Deleted')
    if not active:
        print('  No project secrets found')
except Exception as e:
    print(f'  ⚠️  Could not clean secrets: {e}')
" 2>/dev/null || echo "  ⚠️  Secrets cleanup skipped"

echo ""

# ----------------------------------------------------------------------------
# Step 11: Delete Knowledge Base resources (mirror of
#          scripts/provision_knowledge_base.sh). Every sub-step tolerates
#          resources that are already gone.
# ----------------------------------------------------------------------------
echo "━━━ Step 11: Cleaning up Knowledge Base ━━━"

KB_ACCOUNT=$(aws sts get-caller-identity --query Account --output text 2>/dev/null || echo "")
if [ -z "$KB_ACCOUNT" ]; then
    echo "  ⚠️  Could not determine AWS account; Knowledge Base cleanup skipped"
else
    KB_NAME="finance-advisor-knowledge-base"
    KB_VECTOR_BUCKET="finance-advisor-kb-vectors-${KB_ACCOUNT}"
    KB_VECTOR_INDEX="finance-advisor-kb-index"
    KB_CORPUS_BUCKET="finance-advisor-kb-corpus-${KB_ACCOUNT}-${REGION}"
    KB_ROLE_NAME="FinanceAdvisorKnowledgeBaseRole-$REGION"

    # 11a: data sources, then the Knowledge Base (both deletes are asynchronous)
    REGION="$REGION" KB_NAME="$KB_NAME" python3 -c "
import os, time, boto3
agent = boto3.client('bedrock-agent', region_name=os.environ['REGION'])
try:
    kb_ids = [kb['knowledgeBaseId']
              for page in agent.get_paginator('list_knowledge_bases').paginate()
              for kb in page['knowledgeBaseSummaries']
              if kb['name'] == os.environ['KB_NAME']]
    if not kb_ids:
        print('  No Knowledge Base found')
    for kb_id in kb_ids:
        for page in agent.get_paginator('list_data_sources').paginate(knowledgeBaseId=kb_id):
            for ds in page['dataSourceSummaries']:
                print(f'  Deleting data source: {ds[\"dataSourceId\"]}')
                try:
                    agent.delete_data_source(knowledgeBaseId=kb_id, dataSourceId=ds['dataSourceId'])
                except Exception as e:
                    print(f'  ⚠️  Could not delete data source: {e}')
        # Wait for data sources to disappear before deleting the Knowledge Base.
        for _ in range(24):
            left = [d for p in agent.get_paginator('list_data_sources').paginate(knowledgeBaseId=kb_id)
                    for d in p['dataSourceSummaries']]
            if not left:
                break
            time.sleep(5)
        print(f'  Deleting Knowledge Base: {kb_id}')
        agent.delete_knowledge_base(knowledgeBaseId=kb_id)
        print('  ✓ Knowledge Base delete requested')
except Exception as e:
    print(f'  ⚠️  Could not delete Knowledge Base: {e}')
" || echo "  ⚠️  Knowledge Base cleanup skipped"

    # 11b: vector index, then vector bucket
    REGION="$REGION" KB_VECTOR_BUCKET="$KB_VECTOR_BUCKET" KB_VECTOR_INDEX="$KB_VECTOR_INDEX" python3 -c "
import os, boto3
from botocore.exceptions import ClientError
c = boto3.client('s3vectors', region_name=os.environ['REGION'])
bucket, index = os.environ['KB_VECTOR_BUCKET'], os.environ['KB_VECTOR_INDEX']
def gone(e):
    return e.response['Error']['Code'] in ('NotFoundException', 'ResourceNotFoundException')
for label, fn in (
    ('vector index ' + index, lambda: c.delete_index(vectorBucketName=bucket, indexName=index)),
    ('vector bucket ' + bucket, lambda: c.delete_vector_bucket(vectorBucketName=bucket)),
):
    try:
        fn()
        print(f'  ✓ Deleted {label}')
    except ClientError as e:
        print(f'  No {label} found' if gone(e) else f'  ⚠️  Could not delete {label}: {e}')
    except Exception as e:
        print(f'  ⚠️  Could not delete {label}: {e}')
" || echo "  ⚠️  Vector store cleanup skipped"

    # 11b2: OpenSearch Serverless: collection (its k-NN index is deleted with
    # it), then the encryption, network and data access policies. The Knowledge
    # Base is already deleted above. Collection deletion is asynchronous and the
    # policies cannot be removed while the collection still uses them, so wait
    # for it to disappear first. All sub-steps tolerate missing resources.
    REGION="$REGION" python3 -c "
import os, time, boto3
from botocore.exceptions import ClientError
c = boto3.client('opensearchserverless', region_name=os.environ['REGION'])
name = 'finance-advisor-kb'
def find():
    d = c.batch_get_collection(names=[name])['collectionDetails']
    return d[0] if d else None
try:
    col = find()
    if col:
        if col['status'] != 'DELETING':
            c.delete_collection(id=col['id'])
            print(f'  Deleting OpenSearch Serverless collection: {name}')
        for _ in range(60):
            if not find():
                print('  ✓ Collection (and its index) deleted')
                break
            time.sleep(10)
        else:
            print('  ⚠️  Collection still deleting; policy deletion may fail, re-run cleanup later')
    else:
        print('  No OpenSearch Serverless collection found')
except Exception as e:
    print(f'  ⚠️  Could not delete collection: {e}')
for label, fn in (
    ('encryption policy', lambda: c.delete_security_policy(name='finance-advisor-kb-enc', type='encryption')),
    ('network policy', lambda: c.delete_security_policy(name='finance-advisor-kb-net', type='network')),
    ('data access policy', lambda: c.delete_access_policy(name='finance-advisor-kb-data', type='data')),
):
    try:
        fn()
        print(f'  ✓ Deleted OpenSearch Serverless {label}')
    except ClientError as e:
        if e.response['Error']['Code'] == 'ResourceNotFoundException':
            print(f'  No OpenSearch Serverless {label} found')
        else:
            print(f'  ⚠️  Could not delete {label}: {e}')
    except Exception as e:
        print(f'  ⚠️  Could not delete {label}: {e}')
" || echo "  ⚠️  OpenSearch Serverless cleanup skipped"

    # 11c: empty and delete the corpus bucket (only the exact project bucket)
    if aws s3api head-bucket --bucket "$KB_CORPUS_BUCKET" --region "$REGION" &>/dev/null; then
        echo "  Emptying and deleting bucket: $KB_CORPUS_BUCKET"
        aws s3 rb "s3://$KB_CORPUS_BUCKET" --force --region "$REGION" 2>/dev/null && \
            echo "  ✓ Deleted" || echo "  ⚠️  Could not delete"
    else
        echo "  No corpus bucket found"
    fi

    # 11d: Knowledge Base service role
    if aws iam get-role --role-name "$KB_ROLE_NAME" &>/dev/null; then
        for POLICY in $(aws iam list-attached-role-policies --role-name "$KB_ROLE_NAME" --query 'AttachedPolicies[].PolicyArn' --output text 2>/dev/null); do
            aws iam detach-role-policy --role-name "$KB_ROLE_NAME" --policy-arn "$POLICY" 2>/dev/null || true
        done
        for POLICY_NAME in $(aws iam list-role-policies --role-name "$KB_ROLE_NAME" --query 'PolicyNames[]' --output text 2>/dev/null); do
            aws iam delete-role-policy --role-name "$KB_ROLE_NAME" --policy-name "$POLICY_NAME" 2>/dev/null || true
        done
        aws iam delete-role --role-name "$KB_ROLE_NAME" 2>/dev/null && \
            echo "  ✓ IAM role '$KB_ROLE_NAME' deleted" || echo "  ⚠️  Could not delete IAM role '$KB_ROLE_NAME'"
    else
        echo "  No Knowledge Base IAM role found"
    fi

    rm -f "$PROJECT_DIR/.knowledge_base.env"
fi

echo ""
echo "============================================"
echo "  ✅ Cleanup Complete!"
echo "============================================"
echo ""
echo "All AWS resources have been removed."
echo "Local files (.venv, node_modules) are untouched."
echo ""
