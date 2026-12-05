import * as cdk from "aws-cdk-lib";
import * as iam from "aws-cdk-lib/aws-iam";
import * as s3 from "aws-cdk-lib/aws-s3";
import * as s3vectors from "aws-cdk-lib/aws-s3vectors";
import * as bedrock from "aws-cdk-lib/aws-bedrock";
import { Construct } from "constructs";

/**
 * Properties for the Knowledge Base construct.
 */
export interface KnowledgeBaseConstructProps {
  /** Deployment environment (staging or production) */
  environment: string;
  /** AWS region for resource ARN construction */
  region: string;
  /** AWS account ID for resource naming and ARN construction */
  accountId: string;
  /** Hierarchical chunking: parent chunk max tokens (default 1500). */
  parentMaxTokens?: number;
  /** Hierarchical chunking: child chunk max tokens (default 300). */
  childMaxTokens?: number;
  /** Hierarchical chunking: overlap tokens between consecutive chunks (default 60). */
  chunkOverlapTokens?: number;
}

/** Defaults match scripts/provision_knowledge_base.sh. */
export const DEFAULT_PARENT_MAX_TOKENS = 1500;
export const DEFAULT_CHILD_MAX_TOKENS = 300;
export const DEFAULT_CHUNK_OVERLAP_TOKENS = 60;
const MAX_LEVEL_TOKENS = 8192;

function assertIntInRange(name: string, value: number, min: number, max: number): void {
  if (!Number.isInteger(value) || value < min || value > max) {
    throw new Error(`${name} must be an integer between ${min} and ${max} (got ${value})`);
  }
}

/*
 * ---------------------------------------------------------------------------
 * Bedrock Knowledge Base (RAG) on Amazon S3 Vectors.
 *
 * CDK equivalent of scripts/provision_knowledge_base.sh:
 *   1. Corpus bucket (SSE-S3, block public access, enforce SSL)
 *   2. S3 vector bucket + index (1024-dim, float32, cosine)
 *   3. KB service role (read-only corpus, InvokeModel on Titan V2 only,
 *      s3vectors actions scoped to the one index)
 *   4. Knowledge Base (type VECTOR, S3_VECTORS storage, Titan Text Embeddings V2)
 *   5. S3 data source over the "corpus/" prefix, HIERARCHICAL chunking
 *      (parent 1500 / child 300 / overlap 60 tokens by default). Bedrock cannot
 *      change chunking on an existing data source, so changing these values
 *      replaces the data source and requires re-ingesting the corpus.
 *
 * Construct choice: the installed aws-cdk-lib ships L1 constructs for all of
 * these (aws-s3vectors CfnVectorBucket/CfnIndex and aws-bedrock
 * CfnKnowledgeBase/CfnDataSource), so no raw CfnResource or custom resource
 * is needed. L1 is used (not L2) because no L2 exists for S3 Vectors.
 *
 * Differences from the script, deliberate:
 *   - Resource names include the environment so staging and production can
 *     coexist in one account (the live script-made resources are unsuffixed
 *     and are not adopted by this construct; e.g. the script-provisioned KB).
 *   - The corpus bucket name does not contain "bedrock-agentcore" (cleanup.sh
 *     force-deletes buckets matching that substring).
 * ---------------------------------------------------------------------------
 */
export class KnowledgeBaseConstruct extends Construct {
  /** Corpus bucket holding the source documents under the "corpus/" prefix */
  public readonly corpusBucket: s3.Bucket;
  /** Bedrock Knowledge Base ID */
  public readonly knowledgeBaseId: string;
  /** Bedrock Knowledge Base ARN */
  public readonly knowledgeBaseArn: string;
  /** Bedrock data source ID */
  public readonly dataSourceId: string;
  /** Service role assumed by Bedrock to ingest the corpus */
  public readonly serviceRole: iam.Role;

  constructor(scope: Construct, id: string, props: KnowledgeBaseConstructProps) {
    super(scope, id);

    const { environment, region, accountId } = props;
    const parentMaxTokens = props.parentMaxTokens ?? DEFAULT_PARENT_MAX_TOKENS;
    const childMaxTokens = props.childMaxTokens ?? DEFAULT_CHILD_MAX_TOKENS;
    const chunkOverlapTokens = props.chunkOverlapTokens ?? DEFAULT_CHUNK_OVERLAP_TOKENS;
    assertIntInRange("parentMaxTokens", parentMaxTokens, 1, MAX_LEVEL_TOKENS);
    assertIntInRange("childMaxTokens", childMaxTokens, 1, MAX_LEVEL_TOKENS);
    assertIntInRange("chunkOverlapTokens", chunkOverlapTokens, 1, MAX_LEVEL_TOKENS);
    if (parentMaxTokens <= childMaxTokens) {
      throw new Error("parentMaxTokens must be greater than childMaxTokens");
    }
    if (chunkOverlapTokens >= childMaxTokens) {
      throw new Error("chunkOverlapTokens must be less than childMaxTokens");
    }
    const isProd = environment === "production";
    const removalPolicy = isProd
      ? cdk.RemovalPolicy.RETAIN
      : cdk.RemovalPolicy.DESTROY;

    const embeddingModelId = "amazon.titan-embed-text-v2:0";
    const embeddingDimensions = 1024;
    const corpusPrefix = "corpus/";
    const embeddingModelArn = `arn:aws:bedrock:${region}::foundation-model/${embeddingModelId}`;

    // 1. Corpus bucket
    this.corpusBucket = new s3.Bucket(this, "CorpusBucket", {
      bucketName: `finance-advisor-kb-corpus-${environment}-${accountId}-${region}`,
      encryption: s3.BucketEncryption.S3_MANAGED,
      blockPublicAccess: s3.BlockPublicAccess.BLOCK_ALL,
      enforceSSL: true,
      removalPolicy,
      autoDeleteObjects: !isProd,
    });

    // 2. S3 vector bucket and index
    const vectorBucket = new s3vectors.CfnVectorBucket(this, "VectorBucket", {
      vectorBucketName: `finance-advisor-kb-vectors-${environment}-${accountId}`,
    });
    vectorBucket.applyRemovalPolicy(removalPolicy);

    const vectorIndex = new s3vectors.CfnIndex(this, "VectorIndex", {
      vectorBucketArn: vectorBucket.attrVectorBucketArn,
      indexName: "finance-advisor-kb-index",
      dataType: "float32",
      dimension: embeddingDimensions,
      distanceMetric: "cosine",
      // Bedrock stores chunk text/metadata as vector metadata; keep these
      // non-filterable to stay under the filterable-metadata size limit.
      metadataConfiguration: {
        nonFilterableMetadataKeys: [
          "AMAZON_BEDROCK_TEXT",
          "AMAZON_BEDROCK_METADATA",
        ],
      },
    });
    vectorIndex.applyRemovalPolicy(removalPolicy);

    // 3. Knowledge Base service role (inline policy so the role is usable
    // as soon as it exists, avoiding a race with KB creation).
    this.serviceRole = new iam.Role(this, "KnowledgeBaseServiceRole", {
      roleName: `FinanceAdvisorKnowledgeBaseRole-${environment}-${region}`,
      description: `Bedrock Knowledge Base service role (finance advisor, ${environment})`,
      assumedBy: new iam.ServicePrincipal("bedrock.amazonaws.com", {
        conditions: {
          StringEquals: { "aws:SourceAccount": accountId },
          ArnLike: {
            "aws:SourceArn": `arn:aws:bedrock:${region}:${accountId}:knowledge-base/*`,
          },
        },
      }),
      inlinePolicies: {
        KnowledgeBaseAccess: new iam.PolicyDocument({
          statements: [
            new iam.PolicyStatement({
              sid: "CorpusBucketReadOnly",
              effect: iam.Effect.ALLOW,
              actions: ["s3:ListBucket", "s3:GetObject"],
              resources: [
                this.corpusBucket.bucketArn,
                this.corpusBucket.arnForObjects("*"),
              ],
              conditions: {
                StringEquals: { "aws:ResourceAccount": accountId },
              },
            }),
            new iam.PolicyStatement({
              sid: "InvokeTitanEmbedV2Only",
              effect: iam.Effect.ALLOW,
              actions: ["bedrock:InvokeModel"],
              resources: [embeddingModelArn],
            }),
            new iam.PolicyStatement({
              sid: "VectorIndexAccess",
              effect: iam.Effect.ALLOW,
              actions: [
                "s3vectors:GetIndex",
                "s3vectors:PutVectors",
                "s3vectors:GetVectors",
                "s3vectors:DeleteVectors",
                "s3vectors:QueryVectors",
              ],
              resources: [vectorIndex.attrIndexArn],
            }),
          ],
        }),
      },
    });

    // 4. Knowledge Base
    const knowledgeBase = new bedrock.CfnKnowledgeBase(this, "KnowledgeBase", {
      name: `finance-advisor-knowledge-base-${environment}`,
      description:
        "Finance advisor glossary, FAQ, disclaimers and product guides",
      roleArn: this.serviceRole.roleArn,
      knowledgeBaseConfiguration: {
        type: "VECTOR",
        vectorKnowledgeBaseConfiguration: {
          embeddingModelArn,
          embeddingModelConfiguration: {
            bedrockEmbeddingModelConfiguration: {
              dimensions: embeddingDimensions,
              embeddingDataType: "FLOAT32",
            },
          },
        },
      },
      storageConfiguration: {
        type: "S3_VECTORS",
        s3VectorsConfiguration: { indexArn: vectorIndex.attrIndexArn },
      },
    });
    knowledgeBase.node.addDependency(this.serviceRole);

    // 5. S3 data source
    const dataSource = new bedrock.CfnDataSource(this, "DataSource", {
      knowledgeBaseId: knowledgeBase.attrKnowledgeBaseId,
      name: `finance-advisor-corpus-${environment}`,
      description:
        "Corpus documents (evaluation_set.json is never uploaded under this prefix)",
      dataSourceConfiguration: {
        type: "S3",
        s3Configuration: {
          bucketArn: this.corpusBucket.bucketArn,
          inclusionPrefixes: [corpusPrefix],
          bucketOwnerAccountId: accountId,
        },
      },
      // RETAIN: deleting the data source never touches the vector index, so
      // teardown order (data source -> KB -> index) cannot fail.
      dataDeletionPolicy: "RETAIN",
      // Search on small child chunks, return the larger parent section.
      vectorIngestionConfiguration: {
        chunkingConfiguration: {
          chunkingStrategy: "HIERARCHICAL",
          hierarchicalChunkingConfiguration: {
            // Parent first, then child.
            levelConfigurations: [
              { maxTokens: parentMaxTokens },
              { maxTokens: childMaxTokens },
            ],
            overlapTokens: chunkOverlapTokens,
          },
        },
      },
    });

    this.knowledgeBaseId = knowledgeBase.attrKnowledgeBaseId;
    this.knowledgeBaseArn = knowledgeBase.attrKnowledgeBaseArn;
    this.dataSourceId = dataSource.attrDataSourceId;

    new cdk.CfnOutput(this, "KnowledgeBaseIdOutput", {
      value: this.knowledgeBaseId,
      description: "Bedrock Knowledge Base ID (KNOWLEDGE_BASE_ID)",
      exportName: `${environment}-knowledge-base-id`,
    });
    new cdk.CfnOutput(this, "KnowledgeBaseDataSourceIdOutput", {
      value: this.dataSourceId,
      description: "Bedrock Knowledge Base data source ID",
      exportName: `${environment}-knowledge-base-data-source-id`,
    });
    new cdk.CfnOutput(this, "CorpusBucketNameOutput", {
      value: this.corpusBucket.bucketName,
      description: "Corpus bucket; upload documents under the corpus/ prefix",
      exportName: `${environment}-knowledge-base-corpus-bucket`,
    });
  }

  /**
   * Grants bedrock:Retrieve scoped to this Knowledge Base's ARN (no wildcard).
   */
  public grantRetrieve(role: iam.IRole): iam.Grant {
    return iam.Grant.addToPrincipal({
      grantee: role,
      actions: ["bedrock:Retrieve"],
      resourceArns: [this.knowledgeBaseArn],
    });
  }
}
