# Request Flow

How one chat message travels through the FinWise multi-agent financial advisor, from the browser to the streamed answer. Companion to `architecture.png`.

> **What is live (us-east-1).** Everything in this document is deployed and was verified with live questions: the three tools, hybrid RAG on OpenSearch Serverless (Knowledge Base `PL1XBGIBBC`), session memory, the crypto guardrail, Cognito JWT authorization, and the AgentCore runtime running in a single-AZ VPC (CloudFormation stack `FinWise-Platform`, deployed by CDK and GitHub Actions).
>
> **Not live:** CloudFront and AWS WAF in front of Amplify (Amplify's own HTTPS hosting is used), Langfuse, customer-managed KMS keys, EventBridge/Lambda auto-ingestion (ingestion runs with `scripts/sync_knowledge_base.py`) and reranking (needs the Cohere AWS Marketplace subscription).

![FinWise request flow](request_flow.png)

Editable source: `request_flow.drawio`.

## 1. Sequence

```mermaid
sequenceDiagram
    autonumber
    actor U as User (browser)
    participant UI as Amplify Next.js UI
    participant C as Cognito
    participant RT as AgentCore Runtime (main.py, in VPC)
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
    RT->>RT: user id = username claim of the validated token (forwarded Authorization header)
    RT->>S: validate(prompt)
    S-->>RT: ok, or error (injection pattern / over 4000 chars)
    par Long-term facts
        RT->>M: retrieve_memories(finance/user/{user}/facts, top 5)
    and This session's last turns
        RT->>M: list_events(user, session id) -> last 5 turns, blocked turns skipped
    end
    M-->>RT: facts + session history (or none on timeout/failure)
    RT->>O: new per-request agent (prompt + facts, history as messages)
    O->>G: Converse stream (guardrail attached)
    G-->>O: allowed, or PROMPT_ATTACK / denied topic (crypto)
    O->>T: tool call chosen by intent
    T->>KB: Retrieve (HYBRID, 5 results, relevance threshold 0.4)
    KB-->>T: passages with scores and source URIs
    T-->>O: cited passages, or fallback message
    O-->>RT: streamed tokens
    RT-->>U: SSE chunks (thinking tags filtered)
    RT->>M: create_event(user, session id) unless the answer was blocked
```

## 2. Step by step

| # | Step | Component | What happens | If it fails |
|---|------|-----------|--------------|-------------|
| 1 | Open app | Amplify Hosting | Browser loads the static Next.js chat UI over HTTPS. | n/a |
| 2 | Sign in | Cognito (SRP, `frontend/src/lib/auth.ts`) | User authenticates and gets Cognito tokens. | Login form shows an error. |
| 3 | Send message | `frontend/src/lib/agent.ts` | `POST` to the AgentCore invocation endpoint with `Authorization: Bearer <access token>` and a runtime session id header. Response is read as server-sent events. | UI shows a generic error. |
| 4 | Authorize | AgentCore Runtime JWT authorizer | Validates the token and the `client_id` claim before any code runs. A session id is bound to the user who started it. | HTTP 4xx (403 for a malformed token or another user's session); the container is never invoked. |
| 5 | Identify user | `caller_identity.py`, `main.py` | The runtime forwards the validated `Authorization` header (request-header allowlist). The username in the token keys memory; the `actor_id` sent by the client is ignored. | No header (local runs only): falls back to the payload `actor_id`. |
| 6 | Sanitize | `input_sanitizer.py` | Rejects prompt-injection patterns and messages over 4,000 characters, before any model call. | Returns `Error: ...` and stops. |
| 7 | Load memory | `request_factory.py` + AgentCore Memory | In parallel: the user's long-term facts (top 5) and this session's last 5 turns (short-term memory), each with a 5-second timeout. Blocked turns are skipped so one refused question cannot block the rest of the chat. | Continues without memory and logs a warning. |
| 8 | Build agent | `request_factory.py` | Creates a **fresh agent per request** with the base prompt plus facts, and the session turns as its conversation history, so follow-ups such as "now over 1 year" keep their context. | n/a |
| 9 | Call model | Strands + Bedrock Nova Pro, temperature 0.0 | Converse stream with the Bedrock Guardrail attached (content filters, prompt-attack filter, denied topic: cryptocurrency investing). | Guardrail intervention returns one generic blocked message. |
| 10 | Route | Orchestrator | Picks `budget_agent_tool`, `financial_analysis_agent_tool` and/or `knowledge_base_tool`, then synthesizes one answer. | A failing tool returns a friendly error string instead of raising. |
| 11 | Retrieve (RAG) | `knowledge_base.py` | Bedrock Knowledge Base Retrieve, HYBRID search, 5 results, 0.4 relevance threshold. Each passage carries a `Source:` citation. | No passage over threshold: "I couldn't find a relevant source". Retrieve error: "temporarily unavailable". Hybrid rejected: one retry with SEMANTIC. |
| 12 | Stream | `request_factory.py` | Tokens stream back through a filter that strips `<thinking>` blocks. | Unhandled errors return "An internal error occurred" (details only logged). |
| 13 | Save memory | AgentCore Memory | Stores the exchange under the user and session id (background thread). Blocked answers are not stored. | Failure is logged; the user is not affected. |

## 3. Retrieval path in detail (step 11)

1. **Query** goes to Bedrock Knowledge Base `PL1XBGIBBC`.
2. **Embedding:** Titan Text Embeddings V2 (1024 dimensions) embeds the query.
3. **Search:** OpenSearch Serverless runs keyword and vector search together (hybrid) and returns the top 5 chunks. Documents are chunked hierarchically (300-token children, 1500-token parents), and the parent text is returned for context.
4. **Threshold:** passages with a score below 0.4 are dropped. Lower values let off-topic questions through; the older S3 Vectors value (0.59) rejects most valid questions.
5. **Output:** each passage is returned with its document name and S3 source. If nothing remains, the tool returns the fallback message.

Optional, not enabled: a Cohere Rerank 3.5 step between 3 and 4, and metadata filters (for example state or audience).

## 4. Network path (live)

```
Browser --HTTPS--> Amplify Hosting (static UI)
Browser --HTTPS + Bearer JWT--> AgentCore Runtime endpoint (AWS-managed, authorized)

AgentCore Runtime ENI  (VPC finwise-runtime-vpc 10.20.0.0/16, private subnet, us-east-1a / use1-az2)
   |-- security group finwise-runtime-sg: no inbound, HTTPS (443) outbound only
   |-- S3 gateway endpoint        -> S3 (free)
   |-- DynamoDB gateway endpoint  -> DynamoDB (free)
   '-- NAT gateway (public subnet) -> Bedrock (Nova Pro, Guardrails, Titan, KB Retrieve),
                                      AgentCore Memory, OpenSearch Serverless, CloudWatch,
                                      Yahoo Finance (yfinance)
```

Notes:
- **Single AZ.** An outage in us-east-1a takes the runtime down. Add a second private subnet in another supported AZ (use1-az1, use1-az4) for high availability.
- **No interface endpoints.** AWS API calls leave through the NAT gateway (TLS, SigV4). Interface endpoints (bedrock-runtime, aoss, logs, ...) would keep that traffic private at about $7 per endpoint per month per AZ.
- **OpenSearch Serverless network policy is public** (SigV4 and the data access policy still apply). VPC-only access needs an `aoss` VPC endpoint.
- `scripts/apply_runtime_config.py` (run by `deploy.sh`) re-applies VPC mode and the header allowlist after every launch, because the AgentCore starter toolkit resets them.

## 5. Where each control sits

| Layer | Control |
|-------|---------|
| Edge | Amplify HTTPS hosting (no WAF) |
| Identity | Cognito JWT, `client_id` validated by AgentCore; user id from the validated token |
| Input | InputSanitizer (injection patterns, 4,000-character cap) |
| Model | Bedrock Guardrails (content filters, prompt attack, crypto investing denied topic), temperature 0.0 |
| Data | Per-user and per-session memory keyed by the verified user, per-request agent, cited retrieval with a relevance threshold |
| Network | Runtime in a private subnet, no inbound, HTTPS-only egress through one NAT gateway |
| Delivery | GitHub Actions CI (tests, CDK synth) and CD (`cdk deploy` via OIDC role `finwise-github-deploy`) |
| Observability | OpenTelemetry to CloudWatch and X-Ray |
