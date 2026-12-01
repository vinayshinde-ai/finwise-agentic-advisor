# FinWise — Agentic AI Financial Advisor

**A multi-agent GenAI advisory platform on Amazon Bedrock AgentCore, with RAG, guardrails, memory and a streaming chat UI.**

[![CI](https://github.com/vinayshinde-ai/finwise-agentic-advisor/actions/workflows/ci.yml/badge.svg)](https://github.com/vinayshinde-ai/finwise-agentic-advisor/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)
![Amazon Bedrock](https://img.shields.io/badge/Amazon%20Bedrock-AgentCore-FF9900?logo=amazonaws&logoColor=white)
![Strands Agents](https://img.shields.io/badge/Strands-Agents%20SDK-232F3E)
![Next.js](https://img.shields.io/badge/Next.js-12-000000?logo=nextdotjs&logoColor=white)
![AWS CDK](https://img.shields.io/badge/AWS%20CDK-TypeScript-3178C6?logo=typescript&logoColor=white)
![Tests](https://img.shields.io/badge/tests-252%20passing-2EA44F)
![License](https://img.shields.io/badge/license-MIT-blue)

FinWise answers personal-finance and insurance questions through one conversational interface. An orchestrator agent routes each question to specialist agents for budgeting, investment analysis and knowledge-base retrieval, then combines their output into a single answer with cited sources. It runs as a serverless ARM64 container on Amazon Bedrock AgentCore Runtime, behind Cognito authentication and Bedrock Guardrails.

Designed for insurance and financial-services organizations that need grounded, auditable AI answers with strict content controls. The knowledge-base documents shipped in this repository are synthetic samples; replace them with your approved content.

## Contents

- [Architecture](#architecture)
- [Features](#features)
- [Results](#results)
- [Tech stack](#tech-stack)
- [Repository structure](#repository-structure)
- [Getting started](#getting-started)
- [Configuration](#configuration)
- [Testing and evaluation](#testing-and-evaluation)
- [Security](#security)
- [Operations](#operations)
- [Roadmap](#roadmap)
- [Contributing](#contributing)
- [Author](#author)

---

## Architecture

![FinWise production architecture](docs/architecture.png)

The diagram shows the target production architecture; the editable source is [`docs/architecture.drawio`](docs/architecture.drawio). Items listed in the [roadmap](#roadmap) (CloudFront and WAF, CodePipeline, event-driven ingestion, CloudTrail and GuardDuty, Langfuse) are designed but not yet deployed by the scripts in this repository.

**Request flow**

1. The user signs in through Amazon Cognito and receives a JWT access token.
2. The Next.js UI (hosted on AWS Amplify) streams the question to AgentCore Runtime over SSE with the bearer token.
3. AgentCore validates the JWT, and the orchestrator loads the user's context from AgentCore Memory.
4. The orchestrator (Amazon Nova Pro, through Bedrock Guardrails) calls one or more tools:
   - **Budget agent**: 50/30/20 budgets, spending analysis and charts, returned as a validated Pydantic `FinancialReport`.
   - **Financial analysis agent**: live stock analysis, risk-based portfolios and multi-stock comparison through yfinance.
   - **Knowledge base tool**: semantic retrieval from Bedrock Knowledge Bases (S3 Vectors, Titan Text Embeddings V2) with source citations.
5. The answer streams back to the browser, with the model's internal `<thinking>` text removed.

---

## Features

| Area | What it does |
|---|---|
| **Multi-agent orchestration** | Strands Agents "agents as tools" pattern: one orchestrator routes to specialist agents and synthesizes their answers. |
| **RAG with citations** | Bedrock Knowledge Bases on Amazon S3 Vectors with Titan Embeddings V2. Answers cite the source document, and a relevance threshold suppresses off-topic matches. |
| **Responsible AI** | Bedrock Guardrails (prompt-attack filter, cryptocurrency-advice denied topic, content filters), a 22-pattern input sanitizer and deterministic inference (temperature 0.0). |
| **Memory** | AgentCore Memory with semantic, user-preference and summary strategies (90-day retention). |
| **Isolation** | A fresh orchestrator and fresh sub-agents per request, so no conversation history is shared between users. |
| **Streaming UI** | Next.js chat client with Cognito SRP sign-in, SSE streaming and Markdown rendering. |
| **Serverless deployment** | ARM64/Graviton container built in CodeBuild, stored in ECR and run on AgentCore Runtime. No local Docker needed. |
| **Infrastructure as code** | AWS CDK (TypeScript) constructs for IAM, Cognito, WAF, AgentCore Memory and the Knowledge Base. |
| **Evaluation and benchmarking** | Scripts for RAG accuracy evaluation, guardrail regression testing and live latency and cost benchmarking. |

---

## Results

Measured on the deployed system in `us-east-1`.

| Metric | Result |
|---|---|
| RAG answer accuracy (34-question evaluation set) | **88.2% → 100%** after relevance-threshold tuning |
| Source-citation rate | **100%** |
| Knowledge-base retrieval latency | **~1.6 s** |
| Guardrail: prohibited crypto-advice prompts blocked | **12 / 12 (100%)** |
| Guardrail: false positives on legitimate finance queries | **0 / 30** |
| Live benchmark success rate (40 requests, 5 categories) | **100%** |
| End-to-end latency, P50 / P95 | **14.2 s / 21.8 s** |
| Time-to-first-token with async guardrail streaming (tested) | **~55% lower** |
| Model cost per query (measured token usage) | **$0.003 – $0.008** |
| Unauthenticated requests rejected | **100% (HTTP 401)** |
| Automated tests | **252** (218 Python, 29 frontend, 5 infrastructure) |

Latency profiling showed that synchronous guardrail processing accounts for 40–55% of response time; see the [roadmap](#roadmap).

---

## Tech stack

| Layer | Technology |
|---|---|
| Agents | Strands Agents SDK, `strands-agents-tools` |
| Model | Amazon Nova Pro (`us.amazon.nova-pro-v1:0`) via the Bedrock Converse API |
| RAG | Amazon Bedrock Knowledge Bases, Amazon S3 Vectors, Titan Text Embeddings V2 |
| Runtime | Amazon Bedrock AgentCore Runtime and AgentCore Memory |
| Safety | Amazon Bedrock Guardrails, custom input sanitizer |
| Auth | Amazon Cognito (JWT authorizer on AgentCore), AWS Secrets Manager |
| Frontend | Next.js 12, React 18, TypeScript, AWS Amplify Hosting |
| Build and deploy | AWS CodeBuild (ARM64), Amazon ECR, `bedrock-agentcore-starter-toolkit` |
| IaC | AWS CDK (TypeScript) |
| Observability | OpenTelemetry, Amazon CloudWatch |
| Data and validation | Pydantic v2, pandas, numpy, matplotlib, yfinance |
| Testing | pytest, Hypothesis (property-based tests), Jest |

---

## Repository structure

```
.
├── main.py                        # AgentCore entrypoint: sanitizer, tools, streaming
├── request_factory.py             # Per-request orchestrator, memory, <thinking> filter
├── budget_agent.py                # Budget specialist agent (Pydantic FinancialReport)
├── financial_analysis_agent.py    # Investment specialist agent (yfinance)
├── knowledge_base.py              # RAG retrieval tool with citations and fallbacks
├── input_sanitizer.py             # Prompt-injection and length checks
├── config.py                      # Region config and startup validation
├── utils/                         # Cognito setup, guardrail config, formatting
├── knowledge_base_docs/           # Synthetic corpus and evaluation set
├── scripts/                       # KB provisioning, sync, evaluation, benchmark, guardrail checks
├── tests/                         # pytest suite (unit and property-based)
├── frontend/                      # Next.js chat UI
├── infra/                         # AWS CDK stack and constructs
├── docs/                          # Architecture diagram
├── .github/                       # CI workflow, issue and PR templates
├── images/                        # Diagrams used by the notebooks
├── AWS_*.ipynb                    # POC notebooks: single agent → multi-agent → deployment → cleanup
├── Dockerfile                     # ARM64 runtime image (uv, OpenTelemetry)
├── setup.sh · deploy.sh · deploy-frontend.sh · cleanup.sh
└── requirements.txt · requirements-test.txt · pyproject.toml
```

---

## Getting started

### Prerequisites

- An AWS account with Bedrock model access to **Amazon Nova Pro** and **Titan Text Embeddings V2** in `us-east-1`
- AWS CLI v2 configured for `us-east-1`
- Python 3.12 and [uv](https://docs.astral.sh/uv/)
- Node.js 18
- Docker is **not** required; CodeBuild builds the image.

### 1. Provision resources

```bash
git clone https://github.com/vinayshinde-ai/finwise-agentic-advisor.git
cd finwise-agentic-advisor
chmod +x setup.sh deploy.sh deploy-frontend.sh cleanup.sh scripts/*.sh

# Optional: choose the Cognito login username (defaults to a generated one)
export COGNITO_USERNAME=you@example.com

# Creates the Python env, IAM role, Cognito pool, guardrail and knowledge base
./setup.sh --with-knowledge-base
```

### 2. Load the knowledge base

```bash
source .venv/bin/activate
set -a; source .knowledge_base.env; set +a

aws s3 sync knowledge_base_docs/ \
  "s3://finance-advisor-kb-corpus-<account-id>-us-east-1/corpus/" \
  --exclude evaluation_set.json --region us-east-1

python scripts/sync_knowledge_base.py      # PII scan, then ingestion
python scripts/evaluate_knowledge_base.py  # accuracy and citation rate
```

### 3. Deploy

```bash
./deploy.sh            # build the ARM64 image and deploy to AgentCore Runtime
./deploy-frontend.sh   # build and publish the Next.js UI to Amplify
```

Show the login username (the password is in AWS Secrets Manager):

```bash
python3 -c "from utils import retrieve_credentials_from_secrets_manager as r; print(r()['username'])"
```

### 4. Tear down

```bash
./cleanup.sh   # deletes every AWS resource created by this project
```

### Run locally

```bash
source .venv/bin/activate
python -m main                      # agent server on :8080
cd frontend && npm install && npm run dev -- -p 3001
```

---

## Configuration

| Variable | Default | Purpose |
|---|---|---|
| `AGENTCORE_MEMORY_ID` | set by `deploy.sh` | AgentCore Memory resource |
| `KNOWLEDGE_BASE_ID` | unset (tool returns a "not configured" message) | Bedrock Knowledge Base ID |
| `KNOWLEDGE_BASE_RELEVANCE_THRESHOLD` | `0.4` (`deploy.sh` sets `0.59`) | Minimum retrieval score |
| `KNOWLEDGE_BASE_MAX_RESULTS` | `5` | Passages returned per query |
| `KNOWLEDGE_BASE_TIMEOUT_SECONDS` | `8` | Retrieval timeout |
| `COGNITO_USERNAME` | generated | Login username created by `setup.sh` |
| `DEBUG_ERRORS` | unset | Set to `1` to return error details (staging only) |

Frontend settings live in `frontend/.env.local`, which `deploy.sh` generates. See [`frontend/.env.example`](frontend/.env.example) for the variables.

---

## Testing and evaluation

```bash
.venv/bin/python -m pytest -q              # 218 backend tests
cd frontend && npm test                    # 29 frontend tests
cd infra && npx jest                       # 5 CDK tests

python scripts/evaluate_knowledge_base.py  # RAG accuracy and citation rate
python scripts/verify_guardrail.py         # guardrail block / pass regression set
python scripts/benchmark_runtime.py        # live latency, success rate and cost
```

---

## Security

- **Authentication:** Cognito JWT access tokens validated by the AgentCore `customJWTAuthorizer`.
- **Secrets:** stored in AWS Secrets Manager. No credentials are committed to this repository.
- **Least privilege:** knowledge-base access is granted only on the specific Knowledge Base ARN.
- **Content safety:** Bedrock Guardrails plus an input sanitizer that runs before the model.
- **Data handling:** retrieval logs record metrics only, never query or passage text, and a PII scan runs before ingestion.

See [SECURITY.md](SECURITY.md) for the security model and how to report a vulnerability. Remaining hardening items are tracked in the roadmap.

---

## Operations

| Task | How |
|---|---|
| **Deploy a new version** | `./deploy.sh` builds a new ARM64 image in CodeBuild, pushes it to ECR and updates the AgentCore runtime to a new version. |
| **Roll back** | Redeploy the previous ECR image to the runtime; every release is a separate image. |
| **Update knowledge** | Upload documents to the corpus bucket and run `scripts/sync_knowledge_base.py`; no code change or redeploy needed. |
| **Change guardrail policy** | Edit `utils/guardrail.py`, apply it, then run `scripts/verify_guardrail.py` to confirm block and pass behaviour. |
| **Monitor** | Runtime logs and OpenTelemetry traces in Amazon CloudWatch; retrieval metrics (passage count, top score, latency) are logged per request. |
| **Measure cost and latency** | `scripts/benchmark_runtime.py` reports P50/P95 latency, success rate and per-query token cost. |
| **Tear down** | `./cleanup.sh` removes every AWS resource the project created. |

---

## Roadmap

Production hardening backlog:


- [ ] Derive the memory `actor_id` from the JWT `sub` claim instead of the request body
- [ ] Add a guardrail sensitive-information (PII) filter and publish numbered guardrail versions
- [ ] Replace managed policies on the runtime role with the scoped CDK IAM role
- [ ] CloudFront and WAF in front of Amplify, with rate limiting
- [ ] Event-driven knowledge-base sync (S3 → EventBridge → Lambda) with PDF-aware PII scanning
- [ ] CodePipeline with test, evaluation and guardrail gates before each release
- [ ] Async guardrail streaming to cut time-to-first-token by ~55%
- [ ] Langfuse tracing over OpenTelemetry, CloudTrail, GuardDuty and customer-managed KMS keys
- [ ] EU-region deployment option for GDPR data residency

---

## Contributing

Contributions are welcome. Read [CONTRIBUTING.md](CONTRIBUTING.md) for the development setup and checks, and [CHANGELOG.md](CHANGELOG.md) for release history.

---

## Author

**Vinay Shinde** — Generative AI Engineer

Designed, built and deployed the agents, RAG pipeline, guardrails, infrastructure and evaluation tooling in this repository.

- GitHub: [@vinayshinde-ai](https://github.com/vinayshinde-ai)

---

## License

Released under the [MIT License](LICENSE).
