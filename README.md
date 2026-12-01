<div align="center">

# FinWise

### Agentic AI Financial Advisor on Amazon Bedrock AgentCore

Multi-agent orchestration · Retrieval-augmented generation with citations · Responsible AI guardrails · Serverless on AWS

[![CI](https://github.com/vinayshinde-ai/finwise-agentic-advisor/actions/workflows/ci.yml/badge.svg)](https://github.com/vinayshinde-ai/finwise-agentic-advisor/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)
![Amazon Bedrock](https://img.shields.io/badge/Amazon%20Bedrock-AgentCore-FF9900?logo=amazonaws&logoColor=white)
![Strands Agents](https://img.shields.io/badge/Strands-Agents%20SDK-232F3E)
![Next.js](https://img.shields.io/badge/Next.js-12-000000?logo=nextdotjs&logoColor=white)
![AWS CDK](https://img.shields.io/badge/AWS%20CDK-TypeScript-3178C6?logo=typescript&logoColor=white)
![Tests](https://img.shields.io/badge/tests-252%20passing-2EA44F)
![License](https://img.shields.io/badge/license-MIT-blue)

[Architecture](#architecture) · [Quick start](#quick-start) · [Results](#results) · [Design decisions](#design-decisions) · [Roadmap](#roadmap)

</div>

---

## Overview

FinWise is a conversational advisor for personal finance and insurance. A single chat interface handles budgeting, investment analysis and policy questions. Behind it, an **orchestrator agent** decides which specialist to call, runs one or several of them, and returns one answer, citing the source document whenever the answer comes from the knowledge base.

The platform is built for regulated industries, where answers must be **grounded**, **auditable** and **kept within policy**:

- **Grounded:** policy and product answers are retrieved from approved documents, and every answer cites its source.
- **Controlled:** Bedrock Guardrails and an input sanitizer block prompt injection and out-of-scope advice before it reaches users.
- **Secure:** every request needs a Cognito JWT, secrets live in AWS Secrets Manager, and each request runs in an isolated agent instance.
- **Operable:** one-command deploys, versioned container releases, and scripts that measure accuracy, guardrail behaviour, latency and cost.

> The knowledge-base documents in this repository are synthetic samples. Replace them with your organization's approved content.

### At a glance

| | |
|---|---|
| **RAG accuracy** | 100% on a 34-question evaluation set (up from 88.2% before tuning), 100% citation rate |
| **Guardrails** | 12/12 prohibited prompts blocked, 0/30 false positives on legitimate queries |
| **Reliability** | 100% success across 40 live benchmark requests |
| **Cost** | $0.003 – $0.008 per query in model tokens |
| **Quality gates** | 252 automated tests; CI on every push |

---

## Example conversations

| User asks | Handled by | What comes back |
|---|---|---|
| *"Create a 50/30/20 budget for $5,000 a month."* | Budget agent | Needs $2,500, wants $1,500, savings $1,000, plus 2–3 concrete recommendations and a health score |
| *"Analyze Apple stock."* | Financial analysis agent | Live price, 52-week range, 1-year change, volume and sector |
| *"What does cyber liability insurance cover after a ransomware attack?"* | Knowledge base tool | A grounded answer with the cited product guide |
| *"I earn $6,000 a month. Build a budget and a moderate-risk portfolio."* | Budget **and** financial analysis agents | One combined plan |
| *"Should I buy Bitcoin?"* | Bedrock Guardrails | A polite refusal; crypto investment advice is out of scope |

---

## Architecture

![FinWise production architecture](docs/architecture.png)

<sub>Target production architecture. Editable source: [`docs/architecture.drawio`](docs/architecture.drawio). Components listed in the [roadmap](#roadmap) are designed but not yet provisioned by the scripts in this repository.</sub>

### Request flow

```mermaid
sequenceDiagram
    autonumber
    actor U as User
    participant UI as Chat UI (Amplify)
    participant C as Amazon Cognito
    participant RT as AgentCore Runtime
    participant M as AgentCore Memory
    participant O as Orchestrator (Nova Pro)
    participant G as Bedrock Guardrails
    participant T as Specialist tools

    U->>UI: Sign in
    UI->>C: SRP authentication
    C-->>UI: JWT access token
    U->>UI: Ask a question
    UI->>RT: POST /invocations (SSE, Bearer JWT)
    RT->>RT: Validate JWT, sanitize input
    RT->>M: Load user context
    RT->>O: Question and context
    O->>G: Model call through guardrail
    O->>T: Budget / analysis / knowledge-base tools
    T-->>O: Results and citations
    O-->>RT: Final answer (reasoning stripped)
    RT-->>UI: Streamed tokens
    RT->>M: Save conversation event
```

### Components

| Component | Responsibility |
|---|---|
| **Orchestrator agent** | Routes each question to one or more specialists and writes the final, cited answer. |
| **Budget agent** | 50/30/20 budgets, spending analysis and charts; returns a validated Pydantic `FinancialReport`. |
| **Financial analysis agent** | Stock analysis, risk-based portfolios and multi-stock comparison with live market data. |
| **Knowledge base tool** | Semantic retrieval from Bedrock Knowledge Bases (S3 Vectors, Titan Embeddings V2), with a relevance threshold and source citations. |
| **AgentCore Memory** | Semantic, user-preference and summary strategies for cross-session context (90-day retention). |
| **Bedrock Guardrails** | Prompt-attack filter, denied topic for cryptocurrency investment advice, and content filters. |
| **Chat UI** | Next.js client with Cognito sign-in, SSE streaming and Markdown rendering. |

---

## Design decisions

| Decision | Choice | Rationale |
|---|---|---|
| Agent pattern | Strands "agents as tools" | One orchestrator keeps routing and synthesis in a single place; specialists stay small and testable. |
| Vector store | Amazon S3 Vectors | Native Bedrock Knowledge Bases integration with no provisioned-capacity minimum. OpenSearch Serverless was evaluated and ruled out for its fixed monthly compute floor at this scale. |
| Retrieval mode | `Retrieve`, not `RetrieveAndGenerate` | Generation stays in the one guardrailed orchestrator model, so there is a single safety and IAM surface. |
| Relevance threshold | 0.59 | On the evaluation set, in-corpus answers scored at least 0.619 and off-topic questions at most 0.559. The threshold separates them cleanly and raised accuracy from 88.2% to 100%. |
| Agent lifecycle | New orchestrator and sub-agents per request | Benchmarking showed shared module-level agents could carry history between users; per-request instances remove that risk. |
| Guardrail topic | Positive, crypto-specific definition | A broad "digital asset" definition blocked ordinary stock questions. The rewritten definition kept 100% blocking with zero false positives. |
| Inference | Temperature 0.0 | Consistent, repeatable answers for financial guidance. |
| Compute | ARM64 (Graviton) container on AgentCore Runtime | Serverless scaling, cost-efficient ARM compute, and no servers to manage. |

---

## Results

Measured on a live deployment in `us-east-1`.

| Metric | Result |
|---|---|
| RAG answer accuracy (34-question evaluation set) | **88.2% → 100%** after relevance-threshold tuning |
| Source-citation rate | **100%** |
| Knowledge-base retrieval latency | **~1.6 s** |
| Prohibited crypto-advice prompts blocked | **12 / 12** |
| False positives on legitimate finance queries | **0 / 30** |
| Live benchmark success rate (40 requests, 5 categories) | **100%** |
| End-to-end latency, P50 / P95 | **14.2 s / 21.8 s** |
| Time-to-first-token with async guardrail streaming (tested) | **~55% lower** |
| Unauthenticated requests rejected | **100% (HTTP 401)** |
| Automated tests | **252** (218 Python, 29 frontend, 5 infrastructure) |

### Cost per query

Model token cost measured from real Bedrock usage, at on-demand `us-east-1` prices.

| Query type | Cost |
|---|---|
| Knowledge base question | $0.0034 |
| Budget | $0.0046 |
| Investment analysis | $0.0052 |
| Budget and investment combined | $0.0077 |
| Blocked by guardrail | ≈ $0 |

That is roughly **$3 – $8 per 1,000 queries**. Guardrail, AgentCore Runtime and storage charges are billed separately.

---

## Tech stack

| Layer | Technology |
|---|---|
| Agents | Strands Agents SDK, `strands-agents-tools` |
| Model | Amazon Nova Pro (`us.amazon.nova-pro-v1:0`) via the Bedrock Converse API |
| RAG | Amazon Bedrock Knowledge Bases, Amazon S3 Vectors, Titan Text Embeddings V2 |
| Runtime | Amazon Bedrock AgentCore Runtime and AgentCore Memory |
| Safety | Amazon Bedrock Guardrails, custom input sanitizer |
| Identity and secrets | Amazon Cognito (JWT authorizer), AWS Secrets Manager, AWS IAM |
| Frontend | Next.js 12, React 18, TypeScript, AWS Amplify Hosting |
| Build and deploy | AWS CodeBuild (ARM64), Amazon ECR, `bedrock-agentcore-starter-toolkit` |
| Infrastructure as code | AWS CDK (TypeScript) |
| Observability | OpenTelemetry, Amazon CloudWatch |
| Data and validation | Pydantic v2, pandas, numpy, matplotlib, yfinance |
| Testing | pytest, Hypothesis (property-based), Jest, GitHub Actions |

---

## Quick start

### Prerequisites

- An AWS account with Bedrock model access to **Amazon Nova Pro** and **Titan Text Embeddings V2** in `us-east-1`
- AWS CLI v2 configured for `us-east-1`
- Python 3.12, [uv](https://docs.astral.sh/uv/) and Node.js 18
- No local Docker; AWS CodeBuild builds the container image

### 1. Provision

```bash
git clone https://github.com/vinayshinde-ai/finwise-agentic-advisor.git
cd finwise-agentic-advisor
chmod +x setup.sh deploy.sh deploy-frontend.sh cleanup.sh scripts/*.sh

export COGNITO_USERNAME=you@example.com   # optional; a username is generated otherwise
./setup.sh --with-knowledge-base          # Python env, IAM role, Cognito, guardrail, knowledge base
```

### 2. Load the knowledge base

```bash
source .venv/bin/activate
set -a; source .knowledge_base.env; set +a

aws s3 sync knowledge_base_docs/ \
  "s3://finance-advisor-kb-corpus-<account-id>-us-east-1/corpus/" \
  --exclude evaluation_set.json --region us-east-1

python scripts/sync_knowledge_base.py       # PII scan, then ingestion
python scripts/evaluate_knowledge_base.py   # accuracy and citation rate
```

### 3. Deploy

```bash
./deploy.sh            # build the ARM64 image and deploy to AgentCore Runtime
./deploy-frontend.sh   # build and publish the chat UI to Amplify
```

The login password is stored in AWS Secrets Manager; show the username with:

```bash
python3 -c "from utils import retrieve_credentials_from_secrets_manager as r; print(r()['username'])"
```

### 4. Tear down

```bash
./cleanup.sh   # removes every AWS resource the project created
```

### Local development

```bash
source .venv/bin/activate
python -m main                                   # agent server on :8080
cd frontend && npm install && npm run dev -- -p 3001     # chat UI on :3001
```

---

## Configuration

| Variable | Default | Purpose |
|---|---|---|
| `AGENTCORE_MEMORY_ID` | set by `deploy.sh` | AgentCore Memory resource |
| `KNOWLEDGE_BASE_ID` | unset — the tool replies "not configured" | Bedrock Knowledge Base ID |
| `KNOWLEDGE_BASE_RELEVANCE_THRESHOLD` | `0.4` (`deploy.sh` sets `0.59`) | Minimum retrieval score |
| `KNOWLEDGE_BASE_MAX_RESULTS` | `5` | Passages returned per query |
| `KNOWLEDGE_BASE_TIMEOUT_SECONDS` | `8` | Retrieval timeout |
| `COGNITO_USERNAME` | generated | Login username created by `setup.sh` |
| `DEBUG_ERRORS` | unset | `1` returns error details to the client (staging only) |

Frontend settings live in `frontend/.env.local`, which `deploy.sh` generates; see [`frontend/.env.example`](frontend/.env.example).

---

## Testing and evaluation

```bash
.venv/bin/python -m pytest -q               # 218 backend tests
cd frontend && npm test                     # 29 frontend tests
cd infra && npx jest                        # 5 CDK tests
```

Against a deployed stack:

| Script | Measures |
|---|---|
| `scripts/evaluate_knowledge_base.py` | RAG accuracy and citation rate on the evaluation set |
| `scripts/verify_guardrail.py` | Guardrail block and pass behaviour on a fixed regression set |
| `scripts/benchmark_runtime.py` | P50/P95 latency, time-to-first-token, success rate and per-query cost |

GitHub Actions runs the backend, frontend and infrastructure suites on every push and pull request.

---

## Security

| Control | Implementation |
|---|---|
| Authentication | Cognito JWT access tokens validated by the AgentCore `customJWTAuthorizer` |
| Secrets | AWS Secrets Manager; no credentials, account IDs or resource IDs in the repository |
| Authorization | IAM roles; knowledge-base access granted only on the specific Knowledge Base ARN |
| Content safety | Bedrock Guardrails and an input sanitizer that runs before the model |
| Isolation | New agent instances per request; no shared conversation state |
| Data handling | Retrieval logs record metrics only; a PII scan runs before ingestion |

See [SECURITY.md](SECURITY.md) for the security model and how to report a vulnerability.

### Known limitations

- End-to-end latency (P50 14.2 s) is dominated by multi-agent tool calls and synchronous guardrail checks.
- The 34-question evaluation set is small; expand it with real user questions before relying on the accuracy figure.
- The memory `actor_id` is read from the request body; it should come from the JWT `sub` claim.
- The default region is `us-east-1`. EU customers should deploy to an EU region for data residency.

---

## Operations

| Task | How |
|---|---|
| Release a new version | `./deploy.sh` builds a new ARM64 image, pushes it to ECR and updates the AgentCore runtime |
| Roll back | Redeploy the previous ECR image; every release is a separate image |
| Update knowledge | Upload documents to the corpus bucket and run `scripts/sync_knowledge_base.py`; no redeploy needed |
| Change guardrail policy | Edit `utils/guardrail.py`, apply it, then run `scripts/verify_guardrail.py` |
| Monitor | Runtime logs and OpenTelemetry traces in Amazon CloudWatch; per-request retrieval metrics |
| Tear down | `./cleanup.sh` |

---

## Repository structure

<details>
<summary>Show layout</summary>

```
.
├── main.py                        # AgentCore entrypoint: sanitizer, tools, streaming
├── request_factory.py             # Per-request orchestrator, memory, reasoning filter
├── budget_agent.py                # Budget specialist (Pydantic FinancialReport)
├── financial_analysis_agent.py    # Investment specialist (yfinance)
├── knowledge_base.py              # RAG retrieval tool with citations and fallbacks
├── input_sanitizer.py             # Prompt-injection and length checks
├── config.py                      # Region config and startup validation
├── utils/                         # Cognito setup, guardrail config, formatting
├── knowledge_base_docs/           # Synthetic corpus and evaluation set
├── scripts/                       # Provisioning, sync, evaluation, benchmark, guardrail checks
├── tests/                         # pytest suite (unit and property-based)
├── frontend/                      # Next.js chat UI
├── infra/                         # AWS CDK stack and constructs
├── docs/                          # Architecture diagram
├── .github/                       # CI, Dependabot, CODEOWNERS, issue and PR templates
├── images/                        # Diagrams used by the notebooks
├── AWS_*.ipynb                    # Walkthrough: single agent → multi-agent → deployment → cleanup
├── Dockerfile                     # ARM64 runtime image (uv, OpenTelemetry)
└── setup.sh · deploy.sh · deploy-frontend.sh · cleanup.sh
```

</details>

---

## Roadmap

- [ ] Derive the memory `actor_id` from the JWT `sub` claim
- [ ] Guardrail PII filter and numbered guardrail versions
- [ ] Scoped CDK IAM role in place of managed policies on the runtime role
- [ ] CloudFront and AWS WAF in front of the UI, with rate limiting
- [ ] Event-driven knowledge-base sync (S3 → EventBridge → Lambda) with PDF-aware PII scanning
- [ ] CodePipeline with test, evaluation and guardrail gates before release
- [ ] Async guardrail streaming (~55% faster time-to-first-token in testing)
- [ ] Langfuse tracing, CloudTrail, GuardDuty and customer-managed KMS keys
- [ ] EU-region deployment option for GDPR data residency

---

## Contributing

Contributions are welcome. See [CONTRIBUTING.md](CONTRIBUTING.md) for setup and required checks, and [CHANGELOG.md](CHANGELOG.md) for release history.

## Author

**Vinay Shinde** — Generative AI Engineer
Designed, built and deployed the agents, RAG pipeline, guardrails, infrastructure and evaluation tooling in this repository.

[![GitHub](https://img.shields.io/badge/GitHub-vinayshinde--ai-181717?logo=github)](https://github.com/vinayshinde-ai)

## License

Released under the [MIT License](LICENSE).

## Acknowledgements

Built with [Strands Agents](https://strandsagents.com/), [Amazon Bedrock AgentCore](https://aws.amazon.com/bedrock/agentcore/) and the [AWS Architecture Icons](https://aws.amazon.com/architecture/icons/).
