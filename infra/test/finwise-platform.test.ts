import * as cdk from "aws-cdk-lib";
import { Match, Template } from "aws-cdk-lib/assertions";
import { FinWisePlatformStack } from "../lib/finwise-platform-stack";

const ENV = { account: "111111111111", region: "us-east-1" };

function synth(githubRepository?: string): Template {
  const app = new cdk.App();
  const stack = new FinWisePlatformStack(app, "Test", { env: ENV, githubRepository });
  return Template.fromStack(stack);
}

describe("FinWise platform stack", () => {
  const template = synth();

  test("VPC is single-AZ with one NAT gateway and free S3/DynamoDB endpoints", () => {
    template.resourceCountIs("AWS::EC2::VPC", 1);
    template.resourceCountIs("AWS::EC2::NatGateway", 1);
    template.resourceCountIs("AWS::EC2::Subnet", 2);
    const subnets = Object.values(template.findResources("AWS::EC2::Subnet"));
    subnets.forEach((s: any) => expect(s.Properties.AvailabilityZone).toBe("us-east-1a"));
    const endpoints = Object.values(template.findResources("AWS::EC2::VPCEndpoint"));
    expect(endpoints).toHaveLength(2);
    endpoints.forEach((e: any) => expect(e.Properties.VpcEndpointType).toBe("Gateway"));
  });

  test("runtime security group has no inbound rules and HTTPS-only egress", () => {
    template.hasResourceProperties("AWS::EC2::SecurityGroup", {
      GroupName: "finwise-runtime-sg",
      SecurityGroupEgress: [Match.objectLike({ IpProtocol: "tcp", FromPort: 443, ToPort: 443, CidrIp: "0.0.0.0/0" })],
    });
    const sg = Object.values(template.findResources("AWS::EC2::SecurityGroup"))[0] as any;
    expect(sg.Properties.SecurityGroupIngress).toBeUndefined();
  });

  test("exports the runtime subnet and security group for deploy.sh", () => {
    const outputs = template.findOutputs("*");
    expect(Object.keys(outputs)).toEqual(expect.arrayContaining(["RuntimeSubnetIds", "RuntimeSecurityGroupIds"]));
  });

  test("no Gateway, Lambda or DynamoDB table in the stack", () => {
    template.resourceCountIs("AWS::BedrockAgentCore::Gateway", 0);
    template.resourceCountIs("AWS::Lambda::Function", 0);
    template.resourceCountIs("AWS::DynamoDB::Table", 0);
  });

  test("no GitHub deploy role unless a repository is configured", () => {
    template.resourceCountIs("AWS::IAM::OIDCProvider", 0);
  });

  test("GitHub deploy role trusts both subject formats, main branch only", () => {
    const app = new cdk.App();
    const stack = new FinWisePlatformStack(app, "Ids", {
      env: ENV,
      githubRepository: "octo/finwise",
      githubOwnerId: "42",
      githubRepositoryId: "7",
    });
    Template.fromStack(stack).hasResourceProperties("AWS::IAM::Role", {
      AssumeRolePolicyDocument: {
        Statement: [
          Match.objectLike({
            Condition: {
              StringEquals: {
                "token.actions.githubusercontent.com:aud": "sts.amazonaws.com",
                "token.actions.githubusercontent.com:sub": [
                  "repo:octo/finwise:ref:refs/heads/main",
                  "repo:octo@42/finwise@7:ref:refs/heads/main",
                ],
              },
            },
          }),
        ],
      },
    });
  });

  test("GitHub deploy role: main branch of one repo, CDK bootstrap roles only", () => {
    const t = synth("octo/finwise");
    t.resourceCountIs("AWS::IAM::OIDCProvider", 1);
    t.hasResourceProperties("AWS::IAM::Role", {
      RoleName: "finwise-github-deploy",
      AssumeRolePolicyDocument: {
        Statement: [
          Match.objectLike({
            Action: "sts:AssumeRoleWithWebIdentity",
            Condition: {
              StringEquals: {
                "token.actions.githubusercontent.com:aud": "sts.amazonaws.com",
                "token.actions.githubusercontent.com:sub": ["repo:octo/finwise:ref:refs/heads/main"],
              },
            },
          }),
        ],
      },
    });
    t.hasResourceProperties("AWS::IAM::Policy", {
      PolicyDocument: {
        Statement: [
          {
            Sid: "AssumeCdkBootstrapRolesOnly",
            Action: "sts:AssumeRole",
            Effect: "Allow",
            Resource: "arn:aws:iam::111111111111:role/cdk-hnb659fds-*-111111111111-us-east-1",
          },
        ],
      },
    });
  });
});
