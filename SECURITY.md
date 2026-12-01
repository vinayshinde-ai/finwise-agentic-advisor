# Security Policy

## Reporting a vulnerability

Please **do not** open a public issue for security problems. Report them privately through
[GitHub Security Advisories](https://github.com/vinayshinde-ai/finwise-agentic-advisor/security/advisories/new).

Include the affected component, steps to reproduce and the potential impact. You should receive an
acknowledgement within 5 business days.

## Supported versions

Only the latest release on the `main` branch receives security fixes.

## Security model

| Control | Implementation |
|---|---|
| Authentication | Amazon Cognito; JWT access tokens validated by the AgentCore `customJWTAuthorizer` |
| Secrets | AWS Secrets Manager; no credentials in source control |
| Authorization | IAM roles; knowledge-base access scoped to the specific Knowledge Base ARN |
| Content safety | Amazon Bedrock Guardrails (prompt-attack filter, denied topics, content filters) and an input sanitizer |
| Isolation | New orchestrator and sub-agent instances per request; no shared conversation state |
| Data handling | Retrieval logs record metrics only; PII scan before knowledge-base ingestion |

## Deployment guidance

- Never commit `.env*`, `.knowledge_base.env` or `.bedrock_agentcore.yaml`; they are git-ignored.
- Use short-lived credentials (IAM Identity Center) for deployments, with MFA on every human user.
- Enable CloudTrail, GuardDuty and S3 Block Public Access in the target account.
- Review the hardening items in the README roadmap before handling real customer data.
