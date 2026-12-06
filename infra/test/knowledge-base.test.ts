import * as cdk from "aws-cdk-lib";
import { Template, Match } from "aws-cdk-lib/assertions";
import { ProductionHardeningStack } from "../lib/production-hardening-stack";
import { KnowledgeBaseConstruct } from "../lib/knowledge-base-construct";

function synthConstruct(
  extra: Partial<ConstructorParameters<typeof KnowledgeBaseConstruct>[2]> = {}
): Template {
  const app = new cdk.App();
  const stack = new cdk.Stack(app, "KbOnly", {
    env: { region: "us-east-1", account: "123456789012" },
  });
  new KnowledgeBaseConstruct(stack, "Kb", {
    environment: "staging",
    region: "us-east-1",
    accountId: "123456789012",
    ...extra,
  });
  return Template.fromStack(stack);
}

function synth(): Template {
  const app = new cdk.App();
  const stack = new ProductionHardeningStack(app, "Test", {
    environment: "staging",
    region: "us-east-1",
    accountId: "123456789012",
    runtimeName: "personal_finance_agent",
    amplifyAppName: "finance-advisor-ui-staging",
    ecrRepositoryName: "finance-advisor-agent-staging",
    cognitoPoolName: "finance-advisor-users-staging",
    guardrailName: "finance-advisor-guardrail-staging",
  });
  return Template.fromStack(stack);
}

describe("us-east-1 stack with Knowledge Base", () => {
  const template = synth();

  test("stack uses OpenSearch Serverless, single AZ, not S3 Vectors", () => {
    template.resourceCountIs("AWS::OpenSearchServerless::Collection", 1);
    template.resourceCountIs("AWS::S3Vectors::Index", 0);
    template.hasResourceProperties("AWS::OpenSearchServerless::Collection", {
      Type: "VECTORSEARCH",
      StandbyReplicas: "DISABLED",
    });
    template.hasResourceProperties("AWS::Bedrock::KnowledgeBase", {
      KnowledgeBaseConfiguration: {
        Type: "VECTOR",
        VectorKnowledgeBaseConfiguration: {
          EmbeddingModelArn:
            "arn:aws:bedrock:us-east-1::foundation-model/amazon.titan-embed-text-v2:0",
        },
      },
      StorageConfiguration: { Type: "OPENSEARCH_SERVERLESS" },
    });
  });
  test("data source only ingests the corpus/ prefix", () => {
    template.hasResourceProperties("AWS::Bedrock::DataSource", {
      DataSourceConfiguration: {
        S3Configuration: { InclusionPrefixes: ["corpus/"] },
      },
    });
  });

  test("stack data source uses HIERARCHICAL chunking, 1500/300 tokens, 60 overlap", () => {
    template.hasResourceProperties("AWS::Bedrock::DataSource", {
      VectorIngestionConfiguration: {
        ChunkingConfiguration: {
          ChunkingStrategy: "HIERARCHICAL",
          HierarchicalChunkingConfiguration: {
            LevelConfigurations: [{ MaxTokens: 1500 }, { MaxTokens: 300 }],
            OverlapTokens: 60,
          },
        },
      },
    });
  });
  test("KB role can invoke the Cohere reranker and call bedrock:Rerank", () => {
    const json = JSON.stringify(template.toJSON());
    expect(json).toContain("cohere.rerank-v3-5:0");
    expect(json).toContain("bedrock:Rerank");
  });
  test("runtime role gets bedrock:Retrieve on the KB ARN only", () => {
    template.hasResourceProperties("AWS::IAM::Policy", {
      PolicyDocument: {
        Statement: Match.arrayWith([
          Match.objectLike({
            Action: "bedrock:Retrieve",
            Resource: Match.objectLike({
              "Fn::GetAtt": [Match.stringLikeRegexp("KnowledgeBase"), "KnowledgeBaseArn"],
            }),
          }),
        ]),
      },
    });
  });

  test("model access uses the us profile and three destination regions", () => {
    const json = JSON.stringify(template.toJSON());
    expect(json).toContain("inference-profile/us.amazon.nova-pro-v1:0");
    for (const r of ["us-east-1", "us-east-2", "us-west-2"]) {
      expect(json).toContain(`arn:aws:bedrock:${r}::foundation-model/amazon.nova-pro-v1:0`);
    }
    expect(json).not.toContain("eu-north-1");
    expect(json).not.toContain("eu.amazon");
  });
});

describe("OpenSearch Serverless vector store (opt-in)", () => {
  const template = synthConstruct({ vectorStore: "OPENSEARCH_SERVERLESS" });

  test("collection is VECTORSEARCH with standby replicas enabled", () => {
    template.hasResourceProperties("AWS::OpenSearchServerless::Collection", {
      Name: "finance-advisor-kb-staging",
      Type: "VECTORSEARCH",
      StandbyReplicas: "ENABLED",
    });
  });

  test("standby replicas can be disabled for dev", () => {
    synthConstruct({ vectorStore: "OPENSEARCH_SERVERLESS", aossStandbyReplicas: "DISABLED" }).hasResourceProperties(
      "AWS::OpenSearchServerless::Collection",
      { StandbyReplicas: "DISABLED" }
    );
  });

  test("encryption policy uses an AWS owned key, network policy covers the collection", () => {
    const policies = Object.values(
      template.findResources("AWS::OpenSearchServerless::SecurityPolicy")
    ) as any[];
    const byType = (t: string) => policies.find((p) => p.Properties.Type === t);
    expect(JSON.parse(byType("encryption").Properties.Policy).AWSOwnedKey).toBe(true);
    const net = JSON.parse(byType("network").Properties.Policy);
    expect(net[0].Rules[0]).toEqual({
      ResourceType: "collection",
      Resource: ["collection/finance-advisor-kb-staging"],
    });
  });

  test("data access policy grants the KB role index permissions", () => {
    template.hasResourceProperties("AWS::OpenSearchServerless::AccessPolicy", {
      Type: "data",
    });
    const json = JSON.stringify(template.toJSON());
    expect(json).toContain("aoss:CreateIndex");
    expect(json).toContain("aoss:WriteDocument");
    expect(json).toContain("KnowledgeBaseServiceRole");
  });

  test("k-NN index uses faiss HNSW l2, 1024 dims and the Bedrock field names", () => {
    template.hasResourceProperties("AWS::OpenSearchServerless::Index", {
      IndexName: "finance-advisor-kb-index",
      Settings: { Index: { Knn: true } },
      Mappings: {
        Properties: {
          "bedrock-knowledge-base-default-vector": {
            Type: "knn_vector",
            Dimension: 1024,
            Method: {
              Name: "hnsw",
              Engine: "faiss",
              SpaceType: "l2",
            },
          },
          AMAZON_BEDROCK_TEXT_CHUNK: { Type: "text", Index: true },
          AMAZON_BEDROCK_METADATA: { Type: "text", Index: false },
        },
      },
    });
  });

  test("KB role gets aoss:APIAccessAll on the collection ARN only", () => {
    template.hasResourceProperties("AWS::IAM::Policy", {
      PolicyDocument: {
        Statement: Match.arrayWith([
          Match.objectLike({
            Action: "aoss:APIAccessAll",
            Resource: { "Fn::GetAtt": [Match.stringLikeRegexp("AossCollection"), "Arn"] },
          }),
        ]),
      },
    });
    expect(JSON.stringify(template.toJSON())).not.toContain("s3vectors:QueryVectors");
  });

  test("Knowledge Base maps the three Bedrock fields and chunking stays FIXED_SIZE by default", () => {
    template.hasResourceProperties("AWS::Bedrock::KnowledgeBase", {
      StorageConfiguration: {
        Type: "OPENSEARCH_SERVERLESS",
        OpensearchServerlessConfiguration: {
          VectorIndexName: "finance-advisor-kb-index",
          FieldMapping: {
            VectorField: "bedrock-knowledge-base-default-vector",
            TextField: "AMAZON_BEDROCK_TEXT_CHUNK",
            MetadataField: "AMAZON_BEDROCK_METADATA",
          },
        },
      },
    });
    template.hasResourceProperties("AWS::Bedrock::DataSource", {
      VectorIngestionConfiguration: {
        ChunkingConfiguration: { ChunkingStrategy: "FIXED_SIZE" },
      },
    });
  });

  test("rejects an invalid standby setting", () => {
    expect(() =>
      synthConstruct({ vectorStore: "OPENSEARCH_SERVERLESS", aossStandbyReplicas: "MAYBE" as any })
    ).toThrow(/aossStandbyReplicas/);
  });
});

describe("S3 Vectors vector store (default)", () => {
  const template = synthConstruct();

  test("S3 vector index is 1024-dim float32 cosine and no AOSS resources exist", () => {
    template.hasResourceProperties("AWS::S3Vectors::Index", {
      DataType: "float32",
      Dimension: 1024,
      DistanceMetric: "cosine",
    });
    template.resourceCountIs("AWS::OpenSearchServerless::Collection", 0);
    template.resourceCountIs("AWS::OpenSearchServerless::Index", 0);
  });

  test("Knowledge Base uses S3_VECTORS and Titan V2", () => {
    template.hasResourceProperties("AWS::Bedrock::KnowledgeBase", {
      KnowledgeBaseConfiguration: {
        VectorKnowledgeBaseConfiguration: {
          EmbeddingModelArn:
            "arn:aws:bedrock:us-east-1::foundation-model/amazon.titan-embed-text-v2:0",
        },
      },
      StorageConfiguration: { Type: "S3_VECTORS" },
    });
  });

  test("KB role has s3vectors access and no aoss permission", () => {
    const json = JSON.stringify(template.toJSON());
    expect(json).toContain("s3vectors:QueryVectors");
    expect(json).not.toContain("aoss:APIAccessAll");
  });
});

describe("Chunking strategy (HIERARCHICAL is opt-in)", () => {
  test("HIERARCHICAL uses parent 1500 / child 300 with 60 overlap by default", () => {
    synthConstruct({ chunkingStrategy: "HIERARCHICAL" }).hasResourceProperties(
      "AWS::Bedrock::DataSource",
      {
        VectorIngestionConfiguration: {
          ChunkingConfiguration: {
            ChunkingStrategy: "HIERARCHICAL",
            HierarchicalChunkingConfiguration: {
              LevelConfigurations: [{ MaxTokens: 1500 }, { MaxTokens: 300 }],
              OverlapTokens: 60,
            },
          },
        },
      }
    );
  });

  test("HIERARCHICAL values can be overridden and are validated", () => {
    synthConstruct({
      chunkingStrategy: "HIERARCHICAL",
      parentMaxTokens: 2000,
      childMaxTokens: 400,
      chunkOverlapTokens: 80,
    }).hasResourceProperties("AWS::Bedrock::DataSource", {
      VectorIngestionConfiguration: {
        ChunkingConfiguration: {
          HierarchicalChunkingConfiguration: {
            LevelConfigurations: [{ MaxTokens: 2000 }, { MaxTokens: 400 }],
            OverlapTokens: 80,
          },
        },
      },
    });
    expect(() =>
      synthConstruct({ chunkingStrategy: "HIERARCHICAL", parentMaxTokens: 200 })
    ).toThrow(/parentMaxTokens/);
  });

  test("FIXED_SIZE values can be overridden and are validated", () => {
    synthConstruct({ fixedSizeMaxTokens: 512, fixedSizeOverlapPercentage: 10 }).hasResourceProperties(
      "AWS::Bedrock::DataSource",
      {
        VectorIngestionConfiguration: {
          ChunkingConfiguration: {
            FixedSizeChunkingConfiguration: { MaxTokens: 512, OverlapPercentage: 10 },
          },
        },
      }
    );
    expect(() => synthConstruct({ fixedSizeOverlapPercentage: 100 })).toThrow(/fixedSizeOverlapPercentage/);
  });

  test("rejects an unknown chunking strategy", () => {
    expect(() => synthConstruct({ chunkingStrategy: "SEMANTIC" as any })).toThrow(/chunkingStrategy/);
  });
});
