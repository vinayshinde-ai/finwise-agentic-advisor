import * as cdk from "aws-cdk-lib";
import { Template, Match } from "aws-cdk-lib/assertions";
import { ProductionHardeningStack } from "../lib/production-hardening-stack";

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

  test("S3 vector index is 1024-dim float32 cosine", () => {
    template.hasResourceProperties("AWS::S3Vectors::Index", {
      DataType: "float32",
      Dimension: 1024,
      DistanceMetric: "cosine",
    });
  });

  test("Knowledge Base uses S3_VECTORS and Titan V2", () => {
    template.hasResourceProperties("AWS::Bedrock::KnowledgeBase", {
      KnowledgeBaseConfiguration: {
        Type: "VECTOR",
        VectorKnowledgeBaseConfiguration: {
          EmbeddingModelArn:
            "arn:aws:bedrock:us-east-1::foundation-model/amazon.titan-embed-text-v2:0",
        },
      },
      StorageConfiguration: { Type: "S3_VECTORS" },
    });
  });

  test("data source only ingests the corpus/ prefix", () => {
    template.hasResourceProperties("AWS::Bedrock::DataSource", {
      DataSourceConfiguration: {
        S3Configuration: { InclusionPrefixes: ["corpus/"] },
      },
    });
  });

  test("data source uses HIERARCHICAL chunking 1500/300 with 60 overlap", () => {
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
