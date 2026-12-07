import * as cdk from "aws-cdk-lib";
import { Match, Template } from "aws-cdk-lib/assertions";
import { FinWisePlatformStack } from "../lib/finwise-platform-stack";

function synth(): Template {
  const app = new cdk.App();
  const stack = new FinWisePlatformStack(app, "Test", {
    env: { account: "111111111111", region: "us-east-1" },
    cognitoUserPoolId: "us-east-1_TESTPOOL",
    cognitoClientId: "testclientid",
  });
  return Template.fromStack(stack);
}

describe("FinWise platform stack", () => {
  const template = synth();

  test("customer table is on-demand, encrypted, with point-in-time recovery", () => {
    template.hasResourceProperties("AWS::DynamoDB::Table", {
      TableName: "finwise-customers",
      BillingMode: "PAY_PER_REQUEST",
      KeySchema: [{ AttributeName: "customer_id", KeyType: "HASH" }],
      PointInTimeRecoverySpecification: { PointInTimeRecoveryEnabled: true },
      SSESpecification: { SSEEnabled: true },
    });
  });

  test("Gateway speaks MCP and only accepts tokens from the app's Cognito client", () => {
    template.hasResourceProperties("AWS::BedrockAgentCore::Gateway", {
      ProtocolType: "MCP",
      AuthorizerType: "CUSTOM_JWT",
      AuthorizerConfiguration: {
        CustomJWTAuthorizer: {
          DiscoveryUrl:
            "https://cognito-idp.us-east-1.amazonaws.com/us-east-1_TESTPOOL/.well-known/openid-configuration",
          AllowedClients: ["testclientid"],
        },
      },
    });
  });

  test("Lambda target exposes exactly the two customer tools", () => {
    template.hasResourceProperties("AWS::BedrockAgentCore::GatewayTarget", {
      Name: "customer-data",
      CredentialProviderConfigurations: [{ CredentialProviderType: "GATEWAY_IAM_ROLE" }],
      TargetConfiguration: {
        Mcp: {
          Lambda: {
            ToolSchema: {
              InlinePayload: [
                Match.objectLike({ Name: "get_customer_profile" }),
                Match.objectLike({ Name: "get_portfolio" }),
              ],
            },
          },
        },
      },
    });
  });

  test("Lambda can only read the customer table", () => {
    const policies = template.findResources("AWS::IAM::Policy");
    const json = JSON.stringify(policies);
    expect(json).toContain("dynamodb:GetItem");
    expect(json).not.toContain("dynamodb:PutItem");
    expect(json).not.toContain("dynamodb:DeleteItem");
  });

  test("Gateway role is scoped to this account's gateways", () => {
    template.hasResourceProperties("AWS::IAM::Role", {
      AssumeRolePolicyDocument: {
        Statement: [
          Match.objectLike({
            Principal: { Service: "bedrock-agentcore.amazonaws.com" },
            Condition: Match.objectLike({ StringEquals: { "aws:SourceAccount": "111111111111" } }),
          }),
        ],
      },
    });
  });
});
