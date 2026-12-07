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
[![Tests](https://img.shields.io/badge/Tests-291%20Passed-success?style=flat-square&logo=pytest&logoColor=white)](tests/)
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

<sub>Live in us-east-1: the agent runtime in a single-AZ VPC, hybrid RAG on OpenSearch Serverless, session memory, guardrails and GitHub Actions CI/CD. Components labelled <i>target</i> (Route 53, CloudFront, WAF, KMS customer-managed keys, Langfuse, event-driven ingestion) are designed but not deployed. Editable source: <a href="docs/architecture.drawio"><code>docs/architecture.drawio</code></a>. Step-by-step flow: <a href="docs/request_flow.md"><code>docs/request_flow.md</code></a>.</sub>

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
| **Knowledge Base Tool** | Titan Text Embeddings V2 | Hybrid retrieval over approved documents (Amazon OpenSearch Serverless, hierarchical chunks) with a 0.4 relevance threshold | Passages with document name and S3 source |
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

* **Grounded RAG with Citations**: Built on **Amazon Bedrock Knowledge Bases** with **Amazon OpenSearch Serverless**, **Titan Text Embeddings V2** (1024-dim) and hierarchical chunking (1500-token parents, 300-token children). Retrieval is hybrid (5 results, no reranking). On the 34-question set the relevance threshold of 0.4 gives **94.1%** accuracy with a **100% citation rate**; lower thresholds let out-of-corpus questions through, and 0.59 (the old semantic value) refuses most in-corpus questions.
* **Right-Sized Vector Store**: Evaluated **OpenSearch Serverless**, **Aurora pgvector** and **S3 Vectors**. For production, **OpenSearch Serverless** was chosen for hybrid (keyword plus vector) search, which matters for exact terms such as form numbers and statute citations, and for richer metadata filtering. It has an hourly capacity floor (about $345/month single AZ, about $690/month with standby replicas; verify current pricing). S3 Vectors remains available with `KB_VECTOR_STORE=S3_VECTORS`.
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
| **RAG Retrieval Accuracy** (34-question set) | 88.2% | 100% | **+11.8 pts** |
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
| Knowledge-base citation rate / ingestion failures | **100% / 0** |
| Model cost per query | **$0.003 – $0.008** (≈ $3–$8 per 1,000 queries) |
| Unauthenticated requests rejected | **100% (HTTP 401)** |
| Automated tests | **291** (242 Python · 29 frontend · 20 infrastructure) |

---

## 🛠 Tech Stack

* **AI & Orchestration**: Amazon Bedrock AgentCore Runtime, Strands Agents SDK, Bedrock Converse API
* **Foundation Models**: Amazon Nova Pro (`us.amazon.nova-pro-v1:0`), Amazon Titan Text Embeddings V2
* **Retrieval (RAG)**: Amazon Bedrock Knowledge Bases on Amazon OpenSearch Serverless (hybrid search, hierarchical chunking), Amazon S3 for the document corpus. Opt-in and not yet enabled: Cohere Rerank 3.5 (needs an AWS Marketplace subscription) and metadata filters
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
| `KNOWLEDGE_BASE_RELEVANCE_THRESHOLD` | `0.4` (`deploy.sh` sets `0.4` for OpenSearch Serverless, `0.59` for S3 Vectors) | Minimum retrieval score |
| `KNOWLEDGE_BASE_MAX_RESULTS` | `5` | Passages returned per query |
| `KNOWLEDGE_BASE_TIMEOUT_SECONDS` | `8` | Retrieval timeout |
| `KNOWLEDGE_BASE_SEARCH_TYPE` | empty (semantic on S3 Vectors) | Opt-in: `HYBRID` or `SEMANTIC`. `HYBRID` needs OpenSearch Serverless; `deploy.sh` sets it only when `.knowledge_base.env` has `KNOWLEDGE_BASE_VECTOR_STORE=OPENSEARCH_SERVERLESS` |
| `KNOWLEDGE_BASE_RERANK_MODEL_ARN` | empty (reranking off) | Opt-in: Bedrock reranker model ARN, for example `arn:aws:bedrock:us-east-1::foundation-model/cohere.rerank-v3-5:0` |
| `KNOWLEDGE_BASE_CANDIDATE_RESULTS` | `20` | Reranking only: passages retrieved before reranking (1-100) |
| `KNOWLEDGE_BASE_RERANK_THRESHOLD` | `0.2` | Reranking only: minimum score when reranking is on; replaces the relevance threshold |
| `KNOWLEDGE_BASE_METADATA_FILTER` | empty (no filter) | Opt-in: JSON Bedrock retrieval filter, for example `{"equals":{"key":"category","value":"faq"}}`. Invalid JSON is ignored with a warning |
| `COGNITO_USERNAME` | generated | Login username created by `setup.sh` |
| `DEBUG_ERRORS` | unset | `1` returns error details to the client (staging only) |

Frontend settings live in `frontend/.env.local`, generated by `deploy.sh`; see [`frontend/.env.example`](frontend/.env.example).

**White-label branding:** the UI defaults to "FinWise". Set `NEXT_PUBLIC_BRAND_PRODUCT_NAME`, `NEXT_PUBLIC_BRAND_CLIENT_NAME`, `NEXT_PUBLIC_BRAND_LOGO_TEXT` and `NEXT_PUBLIC_BRAND_TAGLINE` in a git-ignored `frontend/.env.production.local` to brand a deployment for a client without committing the client name.

---

## 📦 Knowledge Base Pipeline

Approved documents are uploaded to Amazon S3, scanned for PII, then embedded and indexed into the vector store (Amazon OpenSearch Serverless by default in production). Knowledge updates go live without a code change or redeploy.

**Deployed configuration:** OpenSearch Serverless (single AZ), Titan Text Embeddings V2 (1024-dim), hierarchical chunking (1500/300/60 tokens), HYBRID Retrieve with 5 results and a 0.4 relevance threshold, no reranking, and a source citation on every passage. Measured on a 34-question set: retrieval accuracy 94.1%, citation rate 100%, and ingestion had 0 failures (24 of 24 documents). The earlier S3 Vectors configuration scored 100% at its 0.59 threshold. These figures measure whether the right source document is retrieved, not the correctness of the generated answer.

### Vector store

OpenSearch Serverless was chosen for production on hybrid search and metadata filtering for a financial and insurance corpus with exact identifiers. The trade-off is an hourly capacity floor. Enable standby replicas (`KB_AOSS_STANDBY_REPLICAS=ENABLED`) for multi-AZ before launch. S3 Vectors is cheaper and fits small, simple corpora.

| Variable | Default | Purpose |
|---|---|---|
| `KB_VECTOR_STORE` | `S3_VECTORS` | `S3_VECTORS` (deployed default, semantic search) or `OPENSEARCH_SERVERLESS` (opt-in scale-up, supports hybrid search) |
| `KB_AOSS_STANDBY_REPLICAS` | `ENABLED` | OpenSearch Serverless only. `DISABLED` for dev/test to lower the minimum OCUs. Cannot be changed after the collection is created |

**Opt-in scale-up (OpenSearch Serverless).** Consider it when the corpus grows into long, sectioned policy documents, when users search for exact identifiers (policy numbers, tickers, product codes), or when answers must be filtered per customer. With `KB_VECTOR_STORE=OPENSEARCH_SERVERLESS` the script creates an encryption policy (AWS-owned key), a network policy (public endpoint, still protected by SigV4 and the data access policy), a data access policy for the Knowledge Base role and the current caller, the `finance-advisor-kb` VECTORSEARCH collection, and a k-NN index (faiss HNSW, 1024 dimensions, `l2`) with the Bedrock fields `bedrock-knowledge-base-default-vector`, `AMAZON_BEDROCK_TEXT_CHUNK` and `AMAZON_BEDROCK_METADATA`. The index is created with a SigV4-signed request, so there is no extra Python dependency. The chosen store is saved as `KNOWLEDGE_BASE_VECTOR_STORE` in `.knowledge_base.env`.

> **Cost (OpenSearch Serverless only):** a collection bills per OCU-hour while it exists, even when idle. Based on AWS documentation and re:Post answers (check the current pricing page): about 4 OCUs minimum with standby replicas (roughly $690/month in us-east-1 at $0.24 per OCU-hour), about 2 OCUs with `KB_AOSS_STANDBY_REPLICAS=DISABLED` (roughly $345/month). Run `KB_VECTOR_STORE=OPENSEARCH_SERVERLESS ./scripts/provision_knowledge_base.sh --dry-run` to preview, and `./cleanup.sh` to delete the collection and policies.

A Knowledge Base cannot change vector store after creation. If one already exists with a different store, the script stops before creating anything billed. The CDK construct (`infra/lib/knowledge-base-construct.ts`) takes the same choice as a `vectorStore` prop (default `S3_VECTORS`) and creates the OpenSearch index natively with `CfnIndex`.

```bash
# Provision the corpus bucket, vector store, Knowledge Base and data source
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

### Hybrid search, reranking and filters (opt-in)

These options are built into `knowledge_base_tool` and are **not enabled in the deployed configuration**, which uses semantic retrieval only (no search type, no reranker, no filter). Turn them on through the environment variables above when the corpus outgrows it: long sectioned policy documents, exact identifiers, or per-customer filtering.

- **Hybrid search** (`KNOWLEDGE_BASE_SEARCH_TYPE=HYBRID`) combines keyword and vector matching, which helps with exact terms such as tickers and product names. It requires an OpenSearch Serverless vector store. If Retrieve rejects it, the tool retries once with `SEMANTIC` and logs the downgrade.
- **Reranking** (`KNOWLEDGE_BASE_RERANK_MODEL_ARN`) retrieves `KNOWLEDGE_BASE_CANDIDATE_RESULTS` passages, reranks them, and returns the top `KNOWLEDGE_BASE_MAX_RESULTS`. In us-east-1 only Cohere Rerank 3.5 (`cohere.rerank-v3-5:0`) is available; Amazon Rerank 1.0 is not supported there ([supported models](https://docs.aws.amazon.com/bedrock/latest/userguide/rerank-supported.html)). The account must first accept the Cohere AWS Marketplace subscription, and the Knowledge Base service role needs `bedrock:Rerank` plus invoke on the model (`provision_knowledge_base.sh` and the CDK construct now grant both). If the reranked call fails, the tool retries once without reranking.
- **Metadata filter** (`KNOWLEDGE_BASE_METADATA_FILTER`) restricts results by document metadata using the Bedrock filter operators (`equals`, `in`, `andAll`, and so on), for example to scope answers to one customer.

Reranker scores use a different scale from vector similarity, so reranked results are checked against `KNOWLEDGE_BASE_RERANK_THRESHOLD`, not `KNOWLEDGE_BASE_RELEVANCE_THRESHOLD`. The `0.59` relevance threshold was tuned on the deployed S3 Vectors configuration; if you enable any option above, re-tune both thresholds with `python scripts/evaluate_knowledge_base.py`.

### Chunking

The data source uses Bedrock **fixed-size chunking**: 300 tokens per chunk with 20% overlap. Bedrock's default chunking splits content into chunks of approximately 300 tokens and honors sentence boundaries ([AWS docs](https://docs.aws.amazon.com/bedrock/latest/userguide/kb-chunking.html)). The provisioning script sets the values explicitly so the configuration is deterministic. This suits short documents such as glossary entries, FAQs and disclaimers.

| Variable | Default | Purpose |
| :--- | :--- | :--- |
| `KB_CHUNKING_STRATEGY` | `FIXED_SIZE` | `FIXED_SIZE` (300 tokens, 20% overlap) or `HIERARCHICAL` (opt-in) |
| `KB_PARENT_MAX_TOKENS` | `1500` | `HIERARCHICAL` only: parent chunk size (1-8192, greater than child) |
| `KB_CHILD_MAX_TOKENS` | `300` | `HIERARCHICAL` only: child chunk size (1-8192) |
| `KB_CHUNK_OVERLAP_TOKENS` | `60` | `HIERARCHICAL` only: overlap between chunks (at least 1, below child size) |

The CDK construct takes the same choice as a `chunkingStrategy` prop (default `FIXED_SIZE`, with optional `fixedSizeMaxTokens` and `fixedSizeOverlapPercentage`; `parentMaxTokens`, `childMaxTokens` and `chunkOverlapTokens` apply to `HIERARCHICAL`).

**Hierarchical chunking.** Enabled on the new OpenSearch Serverless Knowledge Base (opt-in with `KB_CHUNKING_STRATEGY=HIERARCHICAL` in the provisioning script). Use it for long, sectioned policy documents. Documents are split into 1500-token parent chunks and 300-token child chunks with 60 tokens of overlap. Retrieval matches the small child chunks, then replaces each match with its parent chunk so the model receives the whole section, including the conditions and exceptions around a clause. Because child chunks are swapped for parents, a query can return fewer passages than `KNOWLEDGE_BASE_MAX_RESULTS`. AWS documents hierarchical chunking as not recommended for S3 vector buckets, because large chunks can exceed the per-vector metadata size limit (over about 8000 tokens combined). At 1500 + 300 tokens the configuration stays under that, and the provisioning script prints a warning when it is combined with S3 Vectors.

Bedrock cannot change chunking on an existing data source. If `provision_knowledge_base.sh` finds a data source with different chunking, it prints a warning and changes nothing. To apply new settings, delete the data source, re-run the script to recreate it, then re-ingest with `scripts/sync_knowledge_base.py`. The 0.59 threshold was tuned on the deployed fixed-size chunking, so re-run `python scripts/evaluate_knowledge_base.py` after switching to hierarchical.

---

## 🗺 Roadmap

- [x] Derive the memory `actor_id` from the validated JWT (username claim)
- [x] Session (short-term) memory so follow-up questions keep their context
- [x] Knowledge base on OpenSearch Serverless with hybrid search and hierarchical chunking
- [x] Agent runtime in a VPC (single AZ, NAT gateway, HTTPS-only egress)
- [x] GitHub Actions CI/CD: tests and CDK synth on every push; `cdk deploy` of `FinWise-Platform` via OIDC after CI passes on `main`
- [ ] Second AZ for the runtime subnet (high availability) and interface VPC endpoints
- [ ] Reranking (Cohere Rerank 3.5, needs the AWS Marketplace subscription) and metadata filters
- [ ] Guardrail PII filter and numbered guardrail versions
- [ ] Scoped CDK IAM role in place of managed policies on the runtime role
- [ ] CloudFront and AWS WAF in front of the UI, with rate limiting
- [ ] Event-driven knowledge-base sync (S3 → EventBridge → Lambda) with PDF-aware PII scanning
- [ ] Agent container deploy in CI/CD with evaluation and guardrail gates (today: `./deploy.sh`)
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
