<div align="center">

# 💼 FinWise — Enterprise Multi-Agent Financial Advisory Platform

### Agentic Budget Planning, Investment Analysis & Cited Policy Q&A on Amazon Bedrock AgentCore

[![CI](https://img.shields.io/github/actions/workflow/status/vinayshinde-ai/finwise-agentic-advisor/ci.yml?branch=main&style=flat-square&logo=githubactions&logoColor=white&label=CI)](https://github.com/vinayshinde-ai/finwise-agentic-advisor/actions/workflows/ci.yml)
[![Python Version](https://img.shields.io/badge/Python-3.12-3776AB?style=flat-square&logo=python&logoColor=white)](https://www.python.org/)
[![Amazon Bedrock](https://img.shields.io/badge/AWS-Bedrock%20AgentCore-FF9900?style=flat-square&logo=amazon-aws&logoColor=white)](https://aws.amazon.com/bedrock/agentcore/)
[![Model](https://img.shields.io/badge/Model-Amazon%20Nova%20Pro-8A2BE2?style=flat-square)](https://aws.amazon.com/ai/generative-ai/nova/)
[![Agents](https://img.shields.io/badge/Agents-Strands%20SDK-232F3E?style=flat-square)](https://strandsagents.com/)
[![UI](https://img.shields.io/badge/Frontend-Next.js-000000?style=flat-square&logo=nextdotjs&logoColor=white)](https://nextjs.org/)
[![IaC](https://img.shields.io/badge/IaC-AWS%20CDK-3178C6?style=flat-square&logo=typescript&logoColor=white)](infra/)
[![Tests](https://img.shields.io/badge/Tests-252%20Passed-success?style=flat-square&logo=pytest&logoColor=white)](tests/)
[![License](https://img.shields.io/badge/License-MIT-green?style=flat-square)](LICENSE)

<br/>

**Architected & Deployed by [Vinay Shinde](https://github.com/vinayshinde-ai)**
*Generative AI Engineer*

---

</div>

## 📌 Table of Contents

- [Executive Overview](#-executive-overview)
- [System Architecture](#-system-architecture)
- [Request Flow](#-request-flow)
- [Multi-Agent Collaboration Engine](#-multi-agent-collaboration-engine)
- [Key Engineering Innovations](#-key-engineering-innovations)
- [Cost & Performance Metrics](#-cost--performance-metrics)
- [Tech Stack](#-tech-stack)
- [Repository Structure](#-repository-structure)
- [Getting Started](#-getting-started)
- [Knowledge Base Pipeline](#-knowledge-base-pipeline)
- [Testing & Quality Assurance](#-testing--quality-assurance)
- [Production Deployment](#-production-deployment)
- [Security & Responsible AI](#-security--responsible-ai)
- [Roadmap](#-roadmap)
- [License & Attribution](#-license--attribution)

---

## 🌟 Executive Overview

**FinWise** is a cloud-native generative AI platform that delivers personal-finance and insurance guidance through a single conversational interface. It is designed for regulated financial-services organizations that need AI answers that are **grounded, auditable and kept within policy**.

Built on **Amazon Bedrock AgentCore Runtime**, **Amazon Nova Pro** and the **Strands Agents SDK**, FinWise replaces a single general-purpose chatbot with a **coordinated multi-agent system**. A supervisor orchestrator routes every question to specialist agents for budgeting, investment analysis and knowledge retrieval, then synthesizes one answer, with **source citations** whenever the answer comes from the knowledge base. Every request is authenticated with **Amazon Cognito JWTs**, screened by **Bedrock Guardrails**, and executed in an **isolated, per-request agent instance**.

> The knowledge-base documents in this repository are synthetic samples. Replace them with your organization's approved content.

---

## 🏛 System Architecture

<div align="center">
  <img src="docs/architecture.png" alt="FinWise AWS production architecture" width="100%" />
</div>

<sub>Production target architecture. Editable source: <a href="docs/architecture.drawio"><code>docs/architecture.drawio</code></a>. Items in the <a href="#-roadmap">roadmap</a> are designed but not yet provisioned by the deployment scripts.</sub>

---

## 🔄 Request Flow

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

---

## 🤖 Multi-Agent Collaboration Engine

The platform uses the **"agents as tools"** pattern: one supervisor keeps routing and synthesis in a single place, while each specialist stays small, focused and independently testable.

| Agent / Tool | Model | Responsibility | Key Outputs |
| :--- | :--- | :--- | :--- |
| **Supervisor Orchestrator** | `us.amazon.nova-pro-v1:0` | Intent routing, multi-agent coordination and response synthesis | Unified answer, cited sources, next steps |
| **Budget Planning Agent** | `us.amazon.nova-pro-v1:0` | 50/30/20 budgeting, spending analysis and chart generation | Pydantic `FinancialReport`: categories, recommendations, health score (1–10) |
| **Financial Analysis Agent** | `us.amazon.nova-pro-v1:0` | Live stock research, risk-based portfolios and multi-stock comparison | Price, 52-week range, performance, sector, allocations |
| **Knowledge Base Tool** | Titan Text Embeddings V2 | Semantic retrieval over approved documents with a relevance threshold | Passages with document name and S3 source |
| **Bedrock Guardrails** | — | Prompt-attack, denied-topic and content filtering on every model call | Allow / block decision |

**Example routing**

| User asks | Routed to |
| :--- | :--- |
| *"Create a 50/30/20 budget for $5,000 a month."* | Budget Planning Agent |
| *"Analyze Apple stock."* | Financial Analysis Agent |
| *"What does cyber liability insurance cover after ransomware?"* | Knowledge Base Tool |
| *"I earn $6,000 a month. Build a budget and a moderate-risk portfolio."* | Budget **and** Financial Analysis agents |
| *"Should I buy Bitcoin?"* | Blocked by Bedrock Guardrails |

---

## ⚡ Key Engineering Innovations

* **Grounded RAG with Citations**: Built on **Amazon Bedrock Knowledge Bases** with **Amazon S3 Vectors** (1024-dim, cosine) and **Titan Text Embeddings V2**. **Hierarchical chunking** (1500-token parents, 300-token children, 60 overlap) searches long, sectioned policy documents on small child chunks for precision and returns the parent section, so the model sees the full clause and its conditions. Relevance-threshold tuning (0.59, measured on the earlier default chunking) separates in-corpus matches (≥ 0.619) from off-topic queries (≤ 0.559), raising answer accuracy from **88.2% to 100%** with a **100% citation rate**.
* **Cost-Aware Vector Store Selection**: Evaluated **OpenSearch Serverless**, **Aurora pgvector** and **S3 Vectors**; selected S3 Vectors to avoid a fixed monthly compute floor while keeping native Knowledge Bases integration.
* **Single Guardrailed Generation Path**: Uses `Retrieve` rather than `RetrieveAndGenerate`, so all generation runs through one guardrail-protected orchestrator model with a single safety and IAM surface.
* **Precision-Tuned Guardrails**: Rewrote the denied-topic policy following AWS best practices. Blocking stayed at **100% (12/12)** while false positives on legitimate stock and budget queries dropped from **3 to 0 (out of 30)**.
* **Per-Request Agent Isolation**: Every request builds a fresh orchestrator and fresh sub-agents, which removed a cross-user conversation-history risk found during benchmarking.
* **Streaming Reasoning Filter**: A stateful stream filter strips the model's internal `<thinking>` text, handling tags split across chunk boundaries, and is validated with property-based tests.
* **Persistent Memory**: **AgentCore Memory** with semantic, user-preference and summary strategies (90-day retention), plus a summarizing conversation manager for long sessions.
* **Serverless ARM64 Delivery**: Graviton containers built in **AWS CodeBuild**, versioned in **Amazon ECR** and run on **AgentCore Runtime**, with no local Docker and one-command releases and rollbacks.

---

## 📊 Cost & Performance Metrics

Measured on a live deployment in `us-east-1`.

| Metric | Before Optimization | After Optimization | Engineering Impact |
| :--- | :---: | :---: | :---: |
| **RAG Answer Accuracy** (34-question set) | 88.2% | 100% | **+11.8 pts** |
| **Off-Topic Queries Returning Citations** | 4 / 4 | 0 / 4 | **Zero ungrounded citations** |
| **Guardrail False Positives** (30 legit queries) | 3 | 0 | **Zero wrongly blocked requests** |
| **Prohibited Advice Blocked** | — | 12 / 12 | **100% policy enforcement** |
| **Time-to-First-Token** (tested) | ~10–13 s | ~4–7 s | **~55% faster** |
| **Cross-User History Isolation** | Shared agents | Per-request agents | **Zero leakage verified** |

| Operational Metric | Result |
| :--- | :---: |
| Live benchmark success rate (40 requests, 5 categories) | **100%** |
| End-to-end latency P50 / P95 | **14.2 s / 21.8 s** |
| Knowledge-base retrieval latency | **~1.6 s** |
| Model cost per query | **$0.003 – $0.008** (≈ $3–$8 per 1,000 queries) |
| Unauthenticated requests rejected | **100% (HTTP 401)** |
| Automated tests | **252** (218 Python · 29 frontend · 5 infrastructure) |

---

## 🛠 Tech Stack

* **AI & Orchestration**: Amazon Bedrock AgentCore Runtime, Strands Agents SDK, Bedrock Converse API
* **Foundation Models**: Amazon Nova Pro (`us.amazon.nova-pro-v1:0`), Amazon Titan Text Embeddings V2
* **Retrieval (RAG)**: Amazon Bedrock Knowledge Bases, Amazon S3 Vectors, Amazon S3
* **Memory & Safety**: AgentCore Memory, Amazon Bedrock Guardrails, custom input sanitizer
* **Identity & Security**: Amazon Cognito (JWT authorizer), AWS IAM, AWS Secrets Manager
* **Frontend & UI**: Next.js 12, React 18, TypeScript, SSE streaming, AWS Amplify Hosting
* **Build & Deploy**: AWS CodeBuild (ARM64/Graviton), Amazon ECR, `bedrock-agentcore-starter-toolkit`
* **Infrastructure as Code**: AWS CDK (TypeScript)
* **Observability**: OpenTelemetry, Amazon CloudWatch
* **Data & Validation**: Pydantic v2, pandas, numpy, matplotlib, yfinance
* **Testing & DevOps**: pytest, Hypothesis (property-based), Jest, GitHub Actions, Dependabot

---

## 📂 Repository Structure

```
├── main.py                           # AgentCore entrypoint: input sanitizer, tools, streaming
├── request_factory.py                # Per-request orchestrator, memory lookup, reasoning filter
├── budget_agent.py                   # Budget Planning Agent (Pydantic FinancialReport)
├── financial_analysis_agent.py       # Financial Analysis Agent (yfinance)
├── knowledge_base.py                 # RAG retrieval tool with citations and safe fallbacks
├── input_sanitizer.py                # Prompt-injection and length validation
├── config.py                         # Region configuration and startup validation
├── utils/                            # Cognito setup, guardrail config, formatting helpers
├── knowledge_base_docs/              # Synthetic corpus and 34-question evaluation set
├── scripts/                          # Provisioning, ingestion, evaluation, benchmark, guardrail checks
├── tests/                            # pytest suite (unit and property-based)
├── frontend/                         # Next.js chat UI with Cognito SRP authentication
├── infra/                            # AWS CDK stack: IAM, Cognito, WAF, Memory, Knowledge Base
├── docs/                             # Architecture diagram (PNG and draw.io source)
├── .github/                          # CI, Dependabot, CODEOWNERS, issue and PR templates
├── AWS_*.ipynb                       # Walkthrough: single agent → multi-agent → deployment → cleanup
├── Dockerfile                        # ARM64 runtime image (uv, OpenTelemetry)
├── setup.sh · deploy.sh              # Provisioning and AgentCore deployment
├── deploy-frontend.sh · cleanup.sh   # UI deployment and full teardown
└── LICENSE                           # MIT License
```

---

## 🚀 Getting Started

### Prerequisites

* **Python 3.12**, [**uv**](https://docs.astral.sh/uv/) and **Node.js 18**
* **AWS CLI v2** configured for `us-east-1`
* Bedrock model access for **Amazon Nova Pro** and **Titan Text Embeddings V2**
* No local Docker required; AWS CodeBuild builds the container image

### Local Setup & Execution

```bash
# 1. Clone the repository
git clone https://github.com/vinayshinde-ai/finwise-agentic-advisor.git
cd finwise-agentic-advisor

# 2. Create the environment and install dependencies
uv venv --python 3.12 && source .venv/bin/activate
uv pip install -r requirements.txt -r requirements-test.txt

# 3. Run the agent server (port 8080)
python -m main

# 4. Run the chat UI (port 3001)
cd frontend && npm install && npm run dev -- -p 3001
```

### Environment Configuration

| Variable | Default | Purpose |
| :--- | :--- | :--- |
| `AGENTCORE_MEMORY_ID` | set by `deploy.sh` | AgentCore Memory resource |
| `KNOWLEDGE_BASE_ID` | unset (tool replies "not configured") | Bedrock Knowledge Base ID |
| `KNOWLEDGE_BASE_RELEVANCE_THRESHOLD` | `0.4` (`deploy.sh` sets `0.59`) | Minimum retrieval score |
| `KNOWLEDGE_BASE_MAX_RESULTS` | `5` | Passages returned per query |
| `KNOWLEDGE_BASE_TIMEOUT_SECONDS` | `8` | Retrieval timeout |
| `COGNITO_USERNAME` | generated | Login username created by `setup.sh` |
| `DEBUG_ERRORS` | unset | `1` returns error details to the client (staging only) |

Frontend settings live in `frontend/.env.local`, generated by `deploy.sh`; see [`frontend/.env.example`](frontend/.env.example).

**White-label branding:** the UI defaults to "FinWise". Set `NEXT_PUBLIC_BRAND_PRODUCT_NAME`, `NEXT_PUBLIC_BRAND_CLIENT_NAME`, `NEXT_PUBLIC_BRAND_LOGO_TEXT` and `NEXT_PUBLIC_BRAND_TAGLINE` in a git-ignored `frontend/.env.production.local` to brand a deployment for a client without committing the client name.

---

## 📦 Knowledge Base Pipeline

Approved documents are uploaded to Amazon S3, scanned for PII, then embedded and indexed into S3 Vectors. Knowledge updates go live without a code change or redeploy.

```bash
# Provision the corpus bucket, vector index, Knowledge Base and data source
./scripts/provision_knowledge_base.sh

# Upload documents (the evaluation set stays local)
aws s3 sync knowledge_base_docs/ \
  "s3://finance-advisor-kb-corpus-<account-id>-us-east-1/corpus/" \
  --exclude evaluation_set.json --region us-east-1

# PII scan, then ingestion
set -a; source .knowledge_base.env; set +a
python scripts/sync_knowledge_base.py

# Measure accuracy and citation rate
python scripts/evaluate_knowledge_base.py
```

### Chunking

The data source uses Bedrock **hierarchical chunking**. Documents are split into 1500-token parent chunks and 300-token child chunks with 60 tokens of overlap. Retrieval matches the small child chunks, which keeps search precise, then replaces each match with its parent chunk so the model receives the whole section, including the conditions and exceptions around a clause. Because child chunks are swapped for parents, a query can return fewer passages than `KNOWLEDGE_BASE_MAX_RESULTS`.

| Variable | Default | Purpose |
| :--- | :--- | :--- |
| `KB_CHUNKING_STRATEGY` | `HIERARCHICAL` | `HIERARCHICAL`, or `FIXED_SIZE` (300 tokens, 20% overlap) as a fallback |
| `KB_PARENT_MAX_TOKENS` | `1500` | Parent chunk size (1-8192, greater than child) |
| `KB_CHILD_MAX_TOKENS` | `300` | Child chunk size (1-8192) |
| `KB_CHUNK_OVERLAP_TOKENS` | `60` | Overlap between chunks (at least 1, below child size) |

The same defaults are optional props on the CDK construct (`parentMaxTokens`, `childMaxTokens`, `chunkOverlapTokens`).

Bedrock cannot change chunking on an existing data source. If `provision_knowledge_base.sh` finds a data source with different chunking, it prints a warning and changes nothing. To apply new settings, delete the data source, re-run the script to recreate it, then re-ingest with `scripts/sync_knowledge_base.py`.

AWS documents hierarchical chunking as not recommended for S3 vector buckets because very large chunks can exceed the per-vector metadata size limit (over about 8000 tokens combined). At 1500 + 300 tokens the configuration stays well under that.

> The 0.59 relevance threshold was tuned on the previous default chunking. After re-ingesting with hierarchical chunking, re-run `python scripts/evaluate_knowledge_base.py` and adjust `KNOWLEDGE_BASE_RELEVANCE_THRESHOLD` if accuracy or off-topic rejection changed.

---

## 🧪 Testing & Quality Assurance

**252 automated tests** run on every push and pull request through GitHub Actions, covering agent routing, tool behaviour, retrieval fallbacks, guardrail configuration, stream filtering, agent isolation, frontend authentication and the CDK stack.

```bash
.venv/bin/python -m pytest -q        # 218 backend tests (unit + property-based)
cd frontend && npm test              # 29 frontend tests
cd infra && npx jest                 # 5 infrastructure tests
```

Evaluation against a deployed stack:

| Script | Validates |
| :--- | :--- |
| `scripts/evaluate_knowledge_base.py` | RAG accuracy and citation rate |
| `scripts/verify_guardrail.py` | Guardrail block and pass behaviour on a fixed regression set |
| `scripts/benchmark_runtime.py` | P50/P95 latency, time-to-first-token, success rate and per-query cost |

---

## ☁ Production Deployment

Provision and deploy the full platform to AWS:

```bash
chmod +x setup.sh deploy.sh deploy-frontend.sh cleanup.sh scripts/*.sh

export COGNITO_USERNAME=you@example.com   # optional
./setup.sh --with-knowledge-base          # IAM role, Cognito, guardrail, knowledge base
./deploy.sh                               # ARM64 image → ECR → AgentCore Runtime
./deploy-frontend.sh                      # Next.js UI → AWS Amplify
```

| Operation | How |
| :--- | :--- |
| Release a new version | `./deploy.sh` builds a new image and updates the runtime to a new version |
| Roll back | Redeploy the previous ECR image |
| Update knowledge | Upload to the corpus bucket and run `scripts/sync_knowledge_base.py` |
| Change guardrail policy | Edit `utils/guardrail.py`, apply it, then run `scripts/verify_guardrail.py` |
| Monitor | OpenTelemetry traces and runtime logs in Amazon CloudWatch |
| Tear down | `./cleanup.sh` removes every AWS resource the project created |

---

## 🔐 Security & Responsible AI

| Control | Implementation |
| :--- | :--- |
| Authentication | Cognito JWT access tokens validated by the AgentCore `customJWTAuthorizer` |
| Secrets | AWS Secrets Manager; no credentials, account IDs or resource IDs in the repository |
| Authorization | IAM roles; knowledge-base access scoped to the specific Knowledge Base ARN |
| Content safety | Bedrock Guardrails (prompt attack, denied topics, content filters) and a 22-pattern input sanitizer |
| Isolation | New agent instances per request; no shared conversation state |
| Data handling | Retrieval logs record metrics only; PII scan before ingestion |
| Determinism | Temperature 0.0 for consistent financial guidance |

See [SECURITY.md](SECURITY.md) for the security model and vulnerability reporting.

---

## 🗺 Roadmap

- [ ] Derive the memory `actor_id` from the JWT `sub` claim
- [ ] Guardrail PII filter and numbered guardrail versions
- [ ] Scoped CDK IAM role in place of managed policies on the runtime role
- [ ] CloudFront and AWS WAF in front of the UI, with rate limiting
- [ ] Event-driven knowledge-base sync (S3 → EventBridge → Lambda) with PDF-aware PII scanning
- [ ] CodePipeline with test, evaluation and guardrail gates before release
- [ ] Async guardrail streaming in production (~55% faster time-to-first-token)
- [ ] Langfuse tracing, CloudTrail, GuardDuty and customer-managed KMS keys
- [ ] EU-region deployment option for GDPR data residency

---

## 📄 License & Attribution

This project is licensed under the **MIT License** — see the [LICENSE](LICENSE) file for details. Contributions are welcome; see [CONTRIBUTING.md](CONTRIBUTING.md) and [CHANGELOG.md](CHANGELOG.md).

### Author & Maintainer

**Vinay Shinde** · *Generative AI Engineer*

Architected and deployed FinWise on AWS:

- **Architecture:** designed the multi-agent orchestration, RAG pipeline and AWS production architecture
- **Deployment:** delivered serverless ARM64 releases on Amazon Bedrock AgentCore with CodeBuild, ECR, Amplify and AWS CDK, including a full region migration
- **Security & Operations:** configured Bedrock Guardrails, Cognito JWT and least-privilege IAM, and ran evaluation, benchmarking and CI

**GitHub:** [@vinayshinde-ai](https://github.com/vinayshinde-ai) · **Focus:** Agentic AI, Amazon Bedrock, RAG, LLMOps, Cloud Architecture
