# Request Flow

How one chat message travels through the FinWise multi-agent financial advisor, from the browser to the streamed answer. Companion to `FinWise_Production_Architecture.png`.

> **Diagram vs. what is live.** The diagram shows the **target production architecture**. These parts are not live yet:
> - **VPC** (private subnet in us-east-1a, single AZ, with VPC endpoints). No deploy script or CDK construct configures a VPC today.
> - **CloudFront + WAF** (the WAF WebACL is defined in CDK but not deployed).
> - **Langfuse** and **customer-managed KMS keys** (both unchecked items in the README roadmap).
> - **EventBridge/Lambda auto-ingestion** (ingestion is currently run with `scripts/sync_knowledge_base.py`).
> - **Reranking** (code supports it; it needs the Cohere AWS Marketplace subscription, which is not accepted).
>
> The Knowledge Base `PL1XBGIBBC` on OpenSearch Serverless is live, and the deployed AgentCore runtime (`personal_finance_agent`) uses it with HYBRID search and a 0.4 threshold. Verified with live questions: answers carry source citations, the crypto question is refused by the guardrail, and a malformed token is rejected.

![FinWise request flow](request_flow.png)

Editable source: `request_flow.drawio`.

## 1. Sequence

```mermaid
sequenceDiagram
    autonumber
    actor U as User (browser)
    participant UI as Amplify Next.js UI
    participant C as Cognito
    participant RT as AgentCore Runtime (main.py)
    participant S as InputSanitizer
    participant M as AgentCore Memory
    participant O as Orchestrator (Strands, Nova Pro, temp 0.0)
    participant G as Bedrock Guardrails
    participant T as Tools (Budget, Financial, Knowledge Base)
    participant KB as Bedrock Knowledge Base (OpenSearch Serverless)

    U->>UI: Open app (HTTPS)
    U->>C: Sign in (SRP)
    C-->>U: JWT (access token)
    U->>RT: POST /invocations (SSE, Bearer access token, session id header)
    RT->>RT: JWT authorizer checks signature and client_id (rejected if invalid)
    RT->>S: validate(prompt)
    S-->>RT: ok, or error (injection pattern / over 4000 chars)
    RT->>M: retrieve_memories(namespace finance/user/{actor_id}/facts, top_k 5, 5 s timeout)
    M-->>RT: user facts (or none on timeout/failure)
    RT->>O: new per-request agent (system prompt + memory context)
    O->>G: Converse stream (guardrail attached)
    G-->>O: allowed, or PROMPT_ATTACK / denied topic
    O->>T: tool call chosen by intent
    T->>KB: Retrieve (HYBRID, 5 results, relevance threshold 0.4)
    KB-->>T: passages with scores and source URIs
    T-->>O: cited passages, or fallback message
    O-->>RT: streamed tokens
    RT-->>U: SSE chunks (thinking tags filtered)
    RT->>M: store conversation event (async, failure only logged)
```

## 2. Step by step

| # | Step | Component | What happens | If it fails |
|---|------|-----------|--------------|-------------|
| 1 | Open app | Route 53, CloudFront + WAF (target), Amplify | Browser loads the static Next.js chat UI. | n/a |
| 2 | Sign in | Cognito (SRP, custom client in `frontend/src/lib/auth.ts`) | User authenticates and gets Cognito tokens. | Login form shows an error. |
| 3 | Send message | `frontend/src/lib/agent.ts` | `POST` to the AgentCore invocation endpoint with `Authorization: Bearer <access token>` and a runtime session id header. Response is read as server-sent events (`data: ` lines). | UI shows a generic error. |
| 4 | Authorize | AgentCore Runtime JWT authorizer | Validates the token and the `client_id` claim before any code runs. | Rejected with an HTTP 4xx error (a malformed token returned 403 in a live test); the container is never invoked. |
| 5 | Sanitize | `input_sanitizer.py` | Rejects prompt-injection patterns and messages over 4,000 characters, before any model call. | Returns `Error: ...` as the stream and stops. |
| 6 | Load memory | `request_factory.py` + AgentCore Memory | Searches the user's facts (`finance/user/{actor_id}/facts`, top 5) with a 5-second timeout. | Continues without memory and logs a warning. |
| 7 | Build agent | `request_factory.py` | Creates a **fresh agent per request** (no shared history across users) with the base prompt plus memory context and a summarizing conversation manager. | n/a |
| 8 | Call model | Strands + Bedrock Nova Pro, temperature 0.0 | Orchestrator calls `us.amazon.nova-pro-v1:0` through Converse stream with the Bedrock Guardrail attached. | A guardrail intervention returns a generic refusal that does not reveal guardrail configuration. |
| 9 | Route | Orchestrator | Picks `budget_agent_tool`, `financial_analysis_agent_tool` and/or `knowledge_base_tool` from the question, then synthesizes one answer. | A failing tool returns a friendly error string instead of raising. |
| 10 | Retrieve (RAG) | `knowledge_base.py` | Calls Bedrock Knowledge Base Retrieve with HYBRID search, 5 results, and a 0.4 relevance threshold. Returns passages with a `Source:` citation each. | No passage clears the threshold: "I couldn't find a relevant source". Retrieve error: "knowledge base is temporarily unavailable". Hybrid rejected: one retry with SEMANTIC. |
| 11 | Stream | `request_factory.py` | Tokens stream back through a filter that strips `<thinking>` blocks. | Unhandled errors return "An internal error occurred" (details only logged). |
| 12 | Save memory | AgentCore Memory | After the response completes, stores the exchange in a background thread. | Failure is logged and the user is not affected. |

## 3. Retrieval path in detail (step 10)

1. **Query** goes to Bedrock Knowledge Base `PL1XBGIBBC`.
2. **Embedding:** Titan Text Embeddings V2 (1024 dimensions) embeds the query.
3. **Search:** OpenSearch Serverless runs keyword and vector search together (hybrid) and returns the top 5 chunks. Documents are chunked hierarchically (300-token children, 1500-token parents), and the parent text is returned for context.
4. **Threshold:** passages with a score below 0.4 are dropped. This value is tuned for hybrid scores. The older S3 Vectors value (0.59) would reject most valid questions here.
5. **Output:** each passage is returned with its document name and S3 source. If nothing remains, the tool returns the fallback message and the model must not invent an answer.

Optional, not enabled: a Cohere Rerank 3.5 step between 3 and 4, and metadata filters (for example state or audience).

## 4. Network path in the target VPC design

```
Browser --HTTPS--> CloudFront/WAF --> Amplify (public)
Browser --HTTPS + Bearer JWT--> AgentCore Runtime endpoint (public, authorized)
AgentCore Runtime (private subnet, us-east-1a)
   |-- VPC endpoint: bedrock-runtime        -> Nova Pro, Guardrails, Titan
   |-- VPC endpoint: bedrock-agent-runtime  -> Knowledge Base Retrieve
   |-- VPC endpoint: aoss                   -> OpenSearch Serverless collection
   |-- VPC endpoint: logs                   -> CloudWatch Logs
   |-- VPC endpoint: ecr (api + dkr)        -> image pull
   |-- S3 gateway endpoint                  -> corpus bucket
   '-- NAT gateway or egress proxy (needed)  -> yfinance market data (public internet)
```

Notes for the VPC build:
- **Single AZ** matches the current OpenSearch Serverless setup (standby replicas disabled). It is not highly available: an AZ outage takes the runtime and endpoints down. Use two subnets in two AZs before launch.
- The `yfinance` market-data call needs internet egress. Either add a NAT gateway or route it through an allow-listed proxy, otherwise stock tools fail inside the VPC.
- The OpenSearch Serverless **network policy is currently public** (SigV4 and the data access policy still apply). For VPC-only access, change it to allow only the `aoss` VPC endpoint and recreate the policy in the provisioning script and CDK.
- Confirm AgentCore Runtime VPC mode requirements (supported AZs and security groups) in the AWS documentation before building.

## 5. Where each control sits

| Layer | Control |
|-------|---------|
| Edge | WAF rate limit and managed rules (target), HTTPS |
| Identity | Cognito JWT, `client_id` validated by AgentCore |
| Input | InputSanitizer (injection patterns, 4,000-character cap) |
| Model | Bedrock Guardrails (prompt attack, denied topics, crypto advice block), temperature 0.0 |
| Data | Per-user memory namespace, per-request agent, cited retrieval with a relevance threshold |
| Network | VPC and PrivateLink endpoints (target) |
| Observability | OpenTelemetry to CloudWatch and X-Ray today, Langfuse (target) |
