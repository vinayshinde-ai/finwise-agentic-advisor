# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/).

## [1.1.0] — 2026-12-07
### Added
- Session (short-term) memory: the last 5 turns of a chat are read back from AgentCore Memory, so follow-up questions keep their context.
- Caller identity from the runtime-validated Cognito token (forwarded `Authorization` header); memory is keyed to the verified user, not the client-supplied `actor_id`.
- AgentCore runtime runs in a single-AZ VPC (private subnet in us-east-1a, NAT gateway, S3/DynamoDB gateway endpoints, HTTPS-only egress), deployed as the `FinWise-Platform` CDK stack.
- CI/CD: GitHub Actions deploys `FinWise-Platform` after CI passes on `main`, through an OIDC role (`finwise-github-deploy`) that can only assume the CDK bootstrap roles. CI now also synthesizes the stack.
- `scripts/apply_runtime_config.py` re-applies VPC mode and the header allowlist after every `deploy.sh` launch.
### Fixed
- AgentCore Memory calls failed with AccessDenied: the runtime role now has an inline policy for the four memory actions on the one memory.
- One blocked (crypto) question blocked every later question in the same chat: blocked turns are no longer stored or replayed.
- Stock comparisons for 1, 3 and 6 months returned no data (yfinance needs `1mo`/`3mo`/`6mo`); missing closing prices no longer produce `nan%`.
- Guardrail blocked message reworded so it fits every guardrail policy.
### Changed
- `bedrock-agentcore` 1.30.0 (request headers in the request context), `boto3`/`botocore` 1.44.19.

## [1.0.0] — 2026-12-01

### Added
- Multi-agent orchestration with Strands Agents and Amazon Nova Pro: budget, financial-analysis and knowledge-base tools.
- RAG on Amazon Bedrock Knowledge Bases with Amazon OpenSearch Serverless (hybrid search, hierarchical chunking) and Titan Text Embeddings V2, with source citations and a tuned relevance threshold (0.4). Replaces the earlier S3 Vectors store.
- AgentCore Memory with semantic, user-preference and summary strategies.
- Bedrock Guardrails with a cryptocurrency-advice denied topic, prompt-attack and content filters.
- Streaming filter that removes model `<thinking>` text from responses.
- Next.js chat UI with Cognito SRP sign-in and SSE streaming.
- AWS CDK constructs for IAM, Cognito, WAF, AgentCore Memory and the Knowledge Base.
- Scripts for knowledge-base provisioning, ingestion, RAG evaluation, guardrail regression and live benchmarking.
- GitHub Actions CI for backend, frontend and infrastructure tests.

### Fixed
- Cross-user conversation history: sub-agents are now created per request.
- Tool errors no longer return raw exception text to users.

### Changed
- Default region moved to `us-east-1` with the `us.amazon.nova-pro-v1:0` inference profile.
