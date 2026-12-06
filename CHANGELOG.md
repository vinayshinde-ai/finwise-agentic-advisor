# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/).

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
