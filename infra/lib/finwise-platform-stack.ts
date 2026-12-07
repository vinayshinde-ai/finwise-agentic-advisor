import * as cdk from "aws-cdk-lib";
import * as ec2 from "aws-cdk-lib/aws-ec2";
import * as iam from "aws-cdk-lib/aws-iam";
import { Construct } from "constructs";

export interface FinWisePlatformStackProps extends cdk.StackProps {
  /**
   * GitHub repository ("owner/name") allowed to deploy this stack from its
   * main branch through OIDC. Omit to skip the CI/CD deploy role.
   */
  githubRepository?: string;
  /**
   * Numeric GitHub owner and repository ids. Some accounts receive OIDC
   * subjects in the id-based form `repo:owner@<ownerId>/name@<repoId>:ref:...`;
   * when set, that form is trusted too (still main branch only).
   */
  githubOwnerId?: string;
  githubRepositoryId?: string;
}

/** OIDC `sub` values trusted for the main branch of the configured repository. */
export function githubSubjects(props: FinWisePlatformStackProps): string[] {
  const repo = props.githubRepository!;
  const subjects = [`repo:${repo}:ref:refs/heads/main`];
  if (props.githubOwnerId && props.githubRepositoryId) {
    const [owner, name] = repo.split("/");
    subjects.push(`repo:${owner}@${props.githubOwnerId}/${name}@${props.githubRepositoryId}:ref:refs/heads/main`);
  }
  return subjects;
}

/**
 * Platform resources for the script-provisioned AgentCore runtime:
 * the runtime VPC and the GitHub Actions deploy role.
 */
export class FinWisePlatformStack extends cdk.Stack {
  public readonly vpc: ec2.Vpc;

  constructor(scope: Construct, id: string, props: FinWisePlatformStackProps = {}) {
    super(scope, id, props);

    // ------------------------------------------------------------------
    // VPC for the AgentCore runtime: single AZ (us-east-1a = use1-az2 in this
    // account, an AgentCore-supported zone). The runtime's network interfaces
    // live in the private subnet; outbound traffic (Bedrock, AgentCore Memory,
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

    // ------------------------------------------------------------------
    // CI/CD: GitHub Actions deploys this stack with short-lived OIDC
    // credentials (no AWS keys stored in GitHub). Only the main branch of
    // the configured repository can assume the role, and the role can only
    // assume the CDK bootstrap roles that `cdk deploy` uses.
    // ------------------------------------------------------------------
    if (props.githubRepository) {
      const githubOidc = new iam.CfnOIDCProvider(this, "GitHubOidcProvider", {
        url: "https://token.actions.githubusercontent.com",
        clientIdList: ["sts.amazonaws.com"],
      });
      const deployRole = new iam.Role(this, "GitHubDeployRole", {
        roleName: "finwise-github-deploy",
        description: "GitHub Actions (main branch) deploys FinWise-Platform via the CDK bootstrap roles",
        maxSessionDuration: cdk.Duration.hours(1),
        assumedBy: new iam.WebIdentityPrincipal(githubOidc.attrArn, {
          StringEquals: {
            "token.actions.githubusercontent.com:aud": "sts.amazonaws.com",
            "token.actions.githubusercontent.com:sub": githubSubjects(props),
          },
        }),
      });
      deployRole.addToPolicy(
        new iam.PolicyStatement({
          sid: "AssumeCdkBootstrapRolesOnly",
          actions: ["sts:AssumeRole"],
          resources: [`arn:aws:iam::${this.account}:role/cdk-hnb659fds-*-${this.account}-${this.region}`],
        })
      );
      new cdk.CfnOutput(this, "GitHubDeployRoleArn", { value: deployRole.roleArn });
    }
  }
}
