#!/usr/bin/env node
import "source-map-support/register";
import * as cdk from "aws-cdk-lib";
import { ProductionHardeningStack } from "../lib/production-hardening-stack";
import { FinWisePlatformStack } from "../lib/finwise-platform-stack";

const app = new cdk.App();

// Deployed platform stack: runtime VPC + GitHub Actions deploy role.
// Deployed by scripts/deploy_platform.sh locally and by .github/workflows/deploy.yml.
new FinWisePlatformStack(app, "FinWise-Platform", {
  env: { account: process.env.CDK_DEFAULT_ACCOUNT, region: "us-east-1" },
  githubRepository: "vinayshinde-ai/finwise-agentic-advisor",
  // GitHub issues id-based OIDC subjects for this account (seen in CloudTrail).
  githubOwnerId: "139230017",
  githubRepositoryId: "1478956698",
});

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
