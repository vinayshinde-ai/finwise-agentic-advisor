import * as path from "path";
import * as cdk from "aws-cdk-lib";
import * as agentcore from "aws-cdk-lib/aws-bedrockagentcore";
import * as dynamodb from "aws-cdk-lib/aws-dynamodb";
import * as ec2 from "aws-cdk-lib/aws-ec2";
import * as iam from "aws-cdk-lib/aws-iam";
import * as lambda from "aws-cdk-lib/aws-lambda";
import * as logs from "aws-cdk-lib/aws-logs";
import { Construct } from "constructs";

export interface FinWisePlatformStackProps extends cdk.StackProps {
  /** Cognito user pool the chat UI signs in with (its tokens are accepted by the Gateway). */
  cognitoUserPoolId: string;
  /** Cognito app client whose access tokens may call the Gateway. */
  cognitoClientId: string;
}

/** Gateway target name; tools are exposed to MCP clients as `<target>___<tool>`. */
export const CUSTOMER_TARGET_NAME = "customer-data";

const customerIdInput = {
  type: "object",
  properties: {
    customer_id: { type: "string", description: "Customer identifier (set by the agent from the signed-in user)" },
  },
  required: ["customer_id"],
};

/**
 * Platform resources added on top of the script-provisioned AgentCore runtime:
 * a customer data store in DynamoDB, exposed to the agent as MCP tools through
 * an AgentCore Gateway that accepts the user's Cognito access token.
 */
export class FinWisePlatformStack extends cdk.Stack {
  public readonly table: dynamodb.Table;
  public readonly gateway: agentcore.CfnGateway;
  public readonly vpc: ec2.Vpc;

  constructor(scope: Construct, id: string, props: FinWisePlatformStackProps) {
    super(scope, id, props);

    // Customer profiles and portfolios (synthetic data, seeded by scripts/seed_customers.py)
    this.table = new dynamodb.Table(this, "CustomerTable", {
      tableName: "finwise-customers",
      partitionKey: { name: "customer_id", type: dynamodb.AttributeType.STRING },
      billingMode: dynamodb.BillingMode.PAY_PER_REQUEST,
      pointInTimeRecoverySpecification: { pointInTimeRecoveryEnabled: true },
      encryption: dynamodb.TableEncryption.AWS_MANAGED,
      removalPolicy: cdk.RemovalPolicy.RETAIN,
    });

    const fnLogGroup = new logs.LogGroup(this, "CustomerToolsLogs", {
      logGroupName: "/aws/lambda/finwise-customer-tools",
      retention: logs.RetentionDays.ONE_MONTH,
      removalPolicy: cdk.RemovalPolicy.DESTROY,
    });

    const fn = new lambda.Function(this, "CustomerToolsFunction", {
      functionName: "finwise-customer-tools",
      runtime: lambda.Runtime.PYTHON_3_12,
      architecture: lambda.Architecture.ARM_64,
      handler: "handler.handler",
      code: lambda.Code.fromAsset(path.join(__dirname, "..", "lambda", "customer_tools")),
      timeout: cdk.Duration.seconds(10),
      memorySize: 256,
      environment: { CUSTOMER_TABLE_NAME: this.table.tableName },
      logGroup: fnLogGroup,
    });
    this.table.grantReadData(fn);

    // Role the Gateway assumes to invoke the Lambda target
    const gatewayRole = new iam.Role(this, "GatewayRole", {
      assumedBy: new iam.ServicePrincipal("bedrock-agentcore.amazonaws.com", {
        conditions: {
          StringEquals: { "aws:SourceAccount": this.account },
          ArnLike: { "aws:SourceArn": `arn:aws:bedrock-agentcore:${this.region}:${this.account}:gateway/*` },
        },
      }),
      description: "AgentCore Gateway role: invoke the customer tools Lambda only",
    });
    fn.grantInvoke(gatewayRole);

    this.gateway = new agentcore.CfnGateway(this, "CustomerGateway", {
      name: "finwise-customer-gateway",
      description: "MCP tools over customer data; accepts Cognito access tokens from the chat app",
      protocolType: "MCP",
      authorizerType: "CUSTOM_JWT",
      authorizerConfiguration: {
        customJwtAuthorizer: {
          discoveryUrl: `https://cognito-idp.${this.region}.amazonaws.com/${props.cognitoUserPoolId}/.well-known/openid-configuration`,
          allowedClients: [props.cognitoClientId],
        },
      },
      roleArn: gatewayRole.roleArn,
    });
    this.gateway.node.addDependency(gatewayRole);

    const target = new agentcore.CfnGatewayTarget(this, "CustomerTarget", {
      gatewayIdentifier: this.gateway.attrGatewayIdentifier,
      name: CUSTOMER_TARGET_NAME,
      description: "Customer profile and portfolio lookups backed by DynamoDB",
      credentialProviderConfigurations: [{ credentialProviderType: "GATEWAY_IAM_ROLE" }],
      targetConfiguration: {
        mcp: {
          lambda: {
            lambdaArn: fn.functionArn,
            toolSchema: {
              inlinePayload: [
                {
                  name: "get_customer_profile",
                  description: "Return the customer's profile: name, risk profile, monthly income, goals and business type.",
                  inputSchema: customerIdInput,
                },
                {
                  name: "get_portfolio",
                  description: "Return the customer's current holdings, cash balance and last review date.",
                  inputSchema: customerIdInput,
                },
              ],
            },
          },
        },
      },
    });
    target.node.addDependency(gatewayRole);

    // ------------------------------------------------------------------
    // VPC for the AgentCore runtime: single AZ (us-east-1a = use1-az2 in this
    // account, an AgentCore-supported zone). The runtime's network interfaces
    // live in the private subnet; outbound traffic (Bedrock, AgentCore, Gateway,
    // OpenSearch Serverless, Yahoo Finance) leaves through one NAT gateway.
    // S3 and DynamoDB use free gateway endpoints. Not highly available: an
    // outage in us-east-1a takes the runtime down.
    // ------------------------------------------------------------------
    this.vpc = new ec2.Vpc(this, "RuntimeVpc", {
      vpcName: "finwise-runtime-vpc",
      ipAddresses: ec2.IpAddresses.cidr("10.20.0.0/16"),
      availabilityZones: [`${this.region}a`],
      natGateways: 1,
      subnetConfiguration: [
        { name: "public", subnetType: ec2.SubnetType.PUBLIC, cidrMask: 24 },
        { name: "runtime", subnetType: ec2.SubnetType.PRIVATE_WITH_EGRESS, cidrMask: 24 },
      ],
      gatewayEndpoints: {
        S3: { service: ec2.GatewayVpcEndpointAwsService.S3 },
        DynamoDB: { service: ec2.GatewayVpcEndpointAwsService.DYNAMODB },
      },
    });

    const runtimeSg = new ec2.SecurityGroup(this, "RuntimeSecurityGroup", {
      vpc: this.vpc,
      securityGroupName: "finwise-runtime-sg",
      description: "AgentCore runtime ENIs: no inbound, HTTPS outbound only",
      allowAllOutbound: false,
    });
    runtimeSg.addEgressRule(ec2.Peer.anyIpv4(), ec2.Port.tcp(443), "HTTPS to AWS APIs and market data");

    const runtimeSubnets = this.vpc.selectSubnets({ subnetType: ec2.SubnetType.PRIVATE_WITH_EGRESS });
    new cdk.CfnOutput(this, "RuntimeSubnetIds", { value: runtimeSubnets.subnetIds.join(",") });
    new cdk.CfnOutput(this, "RuntimeSecurityGroupIds", { value: runtimeSg.securityGroupId });

    new cdk.CfnOutput(this, "GatewayUrl", { value: this.gateway.attrGatewayUrl });
    new cdk.CfnOutput(this, "GatewayId", { value: this.gateway.attrGatewayIdentifier });
    new cdk.CfnOutput(this, "CustomerTableName", { value: this.table.tableName });
  }
}
