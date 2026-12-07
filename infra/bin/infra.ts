#!/usr/bin/env node
import "source-map-support/register";
import * as cdk from "aws-cdk-lib";
import { ProductionHardeningStack } from "../lib/production-hardening-stack";
import { FinWisePlatformStack } from "../lib/finwise-platform-stack";

const app = new cdk.App();

// Deployed platform stack (Gateway + MCP tools + DynamoDB). Needs the live Cognito
// pool and client, passed by scripts/deploy_platform.sh.
const cognitoUserPoolId = process.env.FINWISE_COGNITO_POOL_ID;
const cognitoClientId = process.env.FINWISE_COGNITO_CLIENT_ID;
if (cognitoUserPoolId && cognitoClientId) {
  new FinWisePlatformStack(app, "FinWise-Platform", {
    env: { account: process.env.CDK_DEFAULT_ACCOUNT, region: "us-east-1" },
    cognitoUserPoolId,
    cognitoClientId,
  });
}

// Staging environment
new ProductionHardeningStack(app, "ProductionHardening-Staging", {
  environment: "staging",
  region: "us-east-1",
  accountId: process.env.CDK_DEFAULT_ACCOUNT || "123456789012",
  runtimeName: "personal_finance_agent",
  amplifyAppName: "finance-advisor-ui-staging",
  ecrRepositoryName: "finance-advisor-agent-staging",
  cognitoPoolName: "finance-advisor-users-staging",
  guardrailName: "finance-advisor-guardrail-staging",
});

// Production environment
new ProductionHardeningStack(app, "ProductionHardening-Production", {
  environment: "production",
  region: "us-east-1",
  accountId: process.env.CDK_DEFAULT_ACCOUNT || "123456789012",
  runtimeName: "personal_finance_agent",
  amplifyAppName: "finance-advisor-ui",
  ecrRepositoryName: "finance-advisor-agent",
  cognitoPoolName: "finance-advisor-users",
  guardrailName: "finance-advisor-guardrail",
});
