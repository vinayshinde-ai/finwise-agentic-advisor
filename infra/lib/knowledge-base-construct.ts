import * as cdk from "aws-cdk-lib";
import * as iam from "aws-cdk-lib/aws-iam";
import * as s3 from "aws-cdk-lib/aws-s3";
import * as s3vectors from "aws-cdk-lib/aws-s3vectors";
import * as bedrock from "aws-cdk-lib/aws-bedrock";
import * as aoss from "aws-cdk-lib/aws-opensearchserverless";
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
  /**
   * Chunking strategy. Default FIXED_SIZE (300 tokens, 20% overlap), the
   * deployed and measured configuration. HIERARCHICAL is opt-in (and AWS does
   * not recommend it with S3 Vectors).
   */
  chunkingStrategy?: ChunkingStrategyType;
  /** Fixed-size chunking: max tokens per chunk (default 300). */
  fixedSizeMaxTokens?: number;
  /** Fixed-size chunking: overlap percentage between chunks (default 20). */
  fixedSizeOverlapPercentage?: number;
  /** Hierarchical chunking (opt-in): parent chunk max tokens (default 1500). */
  parentMaxTokens?: number;
  /** Hierarchical chunking (opt-in): child chunk max tokens (default 300). */
  childMaxTokens?: number;
  /** Hierarchical chunking (opt-in): overlap tokens between consecutive chunks (default 60). */
  chunkOverlapTokens?: number;
  /**
   * Vector store backing the Knowledge Base. Default S3_VECTORS (the deployed,
   * measured configuration). OPENSEARCH_SERVERLESS is the opt-in scale-up path
   * (billed per OCU-hour).
   */
  vectorStore?: VectorStoreType;
  /**
   * OpenSearch Serverless only (opt-in): ENABLED (default, runs standby
   * replicas across AZs) or DISABLED (dev/test, roughly half the minimum cost).
   */
  aossStandbyReplicas?: "ENABLED" | "DISABLED";
  /**
   * OpenSearch Serverless only: IAM principal ARNs allowed to create the
   * vector index (the principal CloudFormation uses to deploy). Defaults to
   * the account root, which AOSS data access policies accept to mean "IAM
   * identities in this account"; their IAM permissions still apply. Narrow
   * this to the deploy role in production.
   */
  aossIndexAdminPrincipalArns?: string[];
}

export type VectorStoreType = "OPENSEARCH_SERVERLESS" | "S3_VECTORS";
export const DEFAULT_VECTOR_STORE: VectorStoreType = "S3_VECTORS";

export type ChunkingStrategyType = "FIXED_SIZE" | "HIERARCHICAL";
export const DEFAULT_CHUNKING_STRATEGY: ChunkingStrategyType = "FIXED_SIZE";
/** Fixed-size defaults match scripts/provision_knowledge_base.sh. */
export const DEFAULT_FIXED_SIZE_MAX_TOKENS = 300;
export const DEFAULT_FIXED_SIZE_OVERLAP_PERCENTAGE = 20;

/** Field names Bedrock writes to; must match scripts/provision_knowledge_base.sh. */
export const AOSS_VECTOR_FIELD = "bedrock-knowledge-base-default-vector";
export const AOSS_TEXT_FIELD = "AMAZON_BEDROCK_TEXT_CHUNK";
export const AOSS_METADATA_FIELD = "AMAZON_BEDROCK_METADATA";
export const AOSS_INDEX_NAME = "finance-advisor-kb-index";

/** Hierarchical (opt-in) defaults match scripts/provision_knowledge_base.sh. */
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
 * Bedrock Knowledge Base (RAG) on Amazon S3 Vectors (default) or
 * OpenSearch Serverless (opt-in, vectorStore: "OPENSEARCH_SERVERLESS").
 *
 * CDK equivalent of scripts/provision_knowledge_base.sh:
 *   1. Corpus bucket (SSE-S3, block public access, enforce SSL)
 *   2. Vector store, one of:
 *        S3_VECTORS: S3 vector bucket + index (1024-dim, float32, cosine)
 *        OPENSEARCH_SERVERLESS: encryption + network + data access policies,
 *          a VECTORSEARCH collection and a faiss/HNSW k-NN index (1024-dim, l2)
 *   3. KB service role (read-only corpus, InvokeModel on Titan V2 only,
 *      s3vectors actions on the one index, or aoss:APIAccessAll on the one
 *      collection)
 *   4. Knowledge Base (type VECTOR, Titan Text Embeddings V2)
 *   5. S3 data source over the "corpus/" prefix, FIXED_SIZE chunking
 *      (300 tokens, 20% overlap by default; HIERARCHICAL with parent 1500 /
 *      child 300 / overlap 60 tokens is opt-in). Bedrock cannot
 *      change chunking on an existing data source, so changing these values
 *      replaces the data source and requires re-ingesting the corpus.
 *
 * Construct choice: the installed aws-cdk-lib ships L1 constructs for all of
 * these (aws-s3vectors CfnVectorBucket/CfnIndex and aws-bedrock
 * CfnKnowledgeBase/CfnDataSource), so no raw CfnResource or custom resource
 * is needed. L1 is used (not L2) because no L2 exists for S3 Vectors.
 *
 * AOSS index creation: the installed aws-cdk-lib (2.262.x) ships
 * aws_opensearchserverless.CfnIndex (AWS::OpenSearchServerless::Index), so
 * the k-NN index is a native resource and no SigV4 custom-resource Lambda is
 * needed. CloudFormation creates it with the deploying principal's
 * credentials, which therefore must be listed in the data access policy
 * (aossIndexAdminPrincipalArns). CfnIndex is not verified against a live
 * deployment here (no AWS resources are created by the tests).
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
    const chunkingStrategy = props.chunkingStrategy ?? DEFAULT_CHUNKING_STRATEGY;
    if (chunkingStrategy !== "FIXED_SIZE" && chunkingStrategy !== "HIERARCHICAL") {
      throw new Error(`chunkingStrategy must be FIXED_SIZE or HIERARCHICAL (got ${chunkingStrategy})`);
    }
    const fixedSizeMaxTokens = props.fixedSizeMaxTokens ?? DEFAULT_FIXED_SIZE_MAX_TOKENS;
    const fixedSizeOverlapPercentage =
      props.fixedSizeOverlapPercentage ?? DEFAULT_FIXED_SIZE_OVERLAP_PERCENTAGE;
    const parentMaxTokens = props.parentMaxTokens ?? DEFAULT_PARENT_MAX_TOKENS;
    const childMaxTokens = props.childMaxTokens ?? DEFAULT_CHILD_MAX_TOKENS;
    const chunkOverlapTokens = props.chunkOverlapTokens ?? DEFAULT_CHUNK_OVERLAP_TOKENS;
    if (chunkingStrategy === "FIXED_SIZE") {
      assertIntInRange("fixedSizeMaxTokens", fixedSizeMaxTokens, 1, MAX_LEVEL_TOKENS);
      assertIntInRange("fixedSizeOverlapPercentage", fixedSizeOverlapPercentage, 1, 99);
    } else {
      assertIntInRange("parentMaxTokens", parentMaxTokens, 1, MAX_LEVEL_TOKENS);
      assertIntInRange("childMaxTokens", childMaxTokens, 1, MAX_LEVEL_TOKENS);
      assertIntInRange("chunkOverlapTokens", chunkOverlapTokens, 1, MAX_LEVEL_TOKENS);
      if (parentMaxTokens <= childMaxTokens) {
        throw new Error("parentMaxTokens must be greater than childMaxTokens");
      }
      if (chunkOverlapTokens >= childMaxTokens) {
        throw new Error("chunkOverlapTokens must be less than childMaxTokens");
      }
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

    const vectorStore = props.vectorStore ?? DEFAULT_VECTOR_STORE;
    if (vectorStore !== "OPENSEARCH_SERVERLESS" && vectorStore !== "S3_VECTORS") {
      throw new Error(`vectorStore must be OPENSEARCH_SERVERLESS or S3_VECTORS (got ${vectorStore})`);
    }
    const useAoss = vectorStore === "OPENSEARCH_SERVERLESS";
    const standbyReplicas = props.aossStandbyReplicas ?? "ENABLED";
    if (standbyReplicas !== "ENABLED" && standbyReplicas !== "DISABLED") {
      throw new Error(`aossStandbyReplicas must be ENABLED or DISABLED (got ${standbyReplicas})`);
    }

    // The KB service role is created first (inline policy added below) so the
    // AOSS data access policy can name it as a principal.
    const roleStatements: iam.PolicyStatement[] = [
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
      // Retrieve-time reranking runs under this role (Cohere Rerank 3.5 only).
      new iam.PolicyStatement({
        sid: "InvokeCohereRerankOnly",
        effect: iam.Effect.ALLOW,
        actions: ["bedrock:InvokeModel"],
        resources: [`arn:aws:bedrock:${region}::foundation-model/cohere.rerank-v3-5:0`],
      }),
      new iam.PolicyStatement({
        sid: "RerankApi",
        effect: iam.Effect.ALLOW,
        actions: ["bedrock:Rerank"],
        resources: ["*"],
      }),
    ];

    let storageConfiguration: bedrock.CfnKnowledgeBase.StorageConfigurationProperty;
    let indexDependency: Construct | undefined;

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
    });

    if (useAoss) {
      // 2a. OpenSearch Serverless: policies, collection, index
      const collectionName = `finance-advisor-kb-${environment}`;
      const stack = cdk.Stack.of(this);

      const encryptionPolicy = new aoss.CfnSecurityPolicy(this, "AossEncryptionPolicy", {
        name: `fa-kb-${environment}-enc`,
        type: "encryption",
        policy: JSON.stringify({
          Rules: [{ ResourceType: "collection", Resource: [`collection/${collectionName}`] }],
          AWSOwnedKey: true,
        }),
      });
      // Public collection endpoint, protected by SigV4 + the data access
      // policy. Needed so the deploying principal can create the index.
      const networkPolicy = new aoss.CfnSecurityPolicy(this, "AossNetworkPolicy", {
        name: `fa-kb-${environment}-net`,
        type: "network",
        policy: JSON.stringify([
          {
            Rules: [{ ResourceType: "collection", Resource: [`collection/${collectionName}`] }],
            AllowFromPublic: true,
          },
        ]),
      });

      const collection = new aoss.CfnCollection(this, "AossCollection", {
        name: collectionName,
        type: "VECTORSEARCH",
        standbyReplicas,
        description: "Finance advisor knowledge base vectors",
      });
      collection.node.addDependency(encryptionPolicy);
      collection.node.addDependency(networkPolicy);
      collection.applyRemovalPolicy(removalPolicy);

      const aossPermissions = [
        "aoss:CreateIndex",
        "aoss:DescribeIndex",
        "aoss:UpdateIndex",
        "aoss:DeleteIndex",
        "aoss:ReadDocument",
        "aoss:WriteDocument",
      ];
      const indexAdmins = props.aossIndexAdminPrincipalArns ?? [`arn:aws:iam::${accountId}:root`];
      const accessPolicy = new aoss.CfnAccessPolicy(this, "AossAccessPolicy", {
        name: `fa-kb-${environment}-data`,
        type: "data",
        policy: stack.toJsonString([
          {
            Rules: [
              {
                ResourceType: "index",
                Resource: [`index/${collectionName}/*`],
                Permission: aossPermissions,
              },
              {
                ResourceType: "collection",
                Resource: [`collection/${collectionName}`],
                Permission: [
                  "aoss:CreateCollectionItems",
                  "aoss:DescribeCollectionItems",
                  "aoss:UpdateCollectionItems",
                ],
              },
            ],
            Principal: [this.serviceRole.roleArn, ...indexAdmins],
          },
        ]),
      });

      // faiss + HNSW + l2 for float vectors, as documented for Bedrock KBs.
      // The metadata field is text with index:false (not searchable).
      const index = new aoss.CfnIndex(this, "AossVectorIndex", {
        collectionEndpoint: collection.attrCollectionEndpoint,
        indexName: AOSS_INDEX_NAME,
        settings: { index: { knn: true } },
        mappings: {
          properties: {
            [AOSS_VECTOR_FIELD]: {
              type: "knn_vector",
              dimension: embeddingDimensions,
              method: {
                name: "hnsw",
                engine: "faiss",
                spaceType: "l2",
                parameters: { efConstruction: 128, m: 24 },
              },
            },
            [AOSS_TEXT_FIELD]: { type: "text", index: true },
            [AOSS_METADATA_FIELD]: { type: "text", index: false },
          },
        },
      });
      index.node.addDependency(accessPolicy);
      index.node.addDependency(collection);
      index.applyRemovalPolicy(removalPolicy);
      indexDependency = index;

      roleStatements.push(
        new iam.PolicyStatement({
          sid: "CollectionApiAccess",
          effect: iam.Effect.ALLOW,
          actions: ["aoss:APIAccessAll"],
          resources: [collection.attrArn],
        })
      );

      storageConfiguration = {
        type: "OPENSEARCH_SERVERLESS",
        opensearchServerlessConfiguration: {
          collectionArn: collection.attrArn,
          vectorIndexName: AOSS_INDEX_NAME,
          fieldMapping: {
            vectorField: AOSS_VECTOR_FIELD,
            textField: AOSS_TEXT_FIELD,
            metadataField: AOSS_METADATA_FIELD,
          },
        },
      };
    } else {
      // 2b. S3 vector bucket and index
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

      roleStatements.push(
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
        })
      );
      storageConfiguration = {
        type: "S3_VECTORS",
        s3VectorsConfiguration: { indexArn: vectorIndex.attrIndexArn },
      };
    }

    // 3. Knowledge Base service role policy. A separate Policy (not inline on
    // the role) lets the role exist first so the AOSS data access policy can
    // reference it, while the policy references the collection ARN.
    const rolePolicy = new iam.Policy(this, "KnowledgeBaseAccess", {
      policyName: "KnowledgeBaseAccess",
      statements: roleStatements,
    });
    rolePolicy.attachToRole(this.serviceRole);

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
      storageConfiguration,
    });
    knowledgeBase.node.addDependency(this.serviceRole);
    knowledgeBase.node.addDependency(rolePolicy);
    if (indexDependency) {
      knowledgeBase.node.addDependency(indexDependency);
    }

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
      vectorIngestionConfiguration: {
        chunkingConfiguration:
          chunkingStrategy === "FIXED_SIZE"
            ? {
                chunkingStrategy: "FIXED_SIZE",
                fixedSizeChunkingConfiguration: {
                  maxTokens: fixedSizeMaxTokens,
                  overlapPercentage: fixedSizeOverlapPercentage,
                },
              }
            : {
                // Opt-in: search on small child chunks, return the larger parent.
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
