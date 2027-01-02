# EFSSE — Enterprise Federated Smart Search Engine

A portfolio project demonstrating **agentic orchestration (LangGraph)**, the **Model Context Protocol (MCP)**, and **hybrid Retrieval-Augmented Generation (RAG)** through a realistic federated search use case.

One natural-language question comes in; the system plans a set of sub-queries, fans them out — in dependency order and in parallel where possible — across three independent data sources (a SQL database, a RAG vector store, and a REST API), each behind its own MCP server, then merges the results into a single cited answer.

## Why this project exists

Most RAG demos hit one vector store. Most agent demos call one tool. EFSSE is built to show what it looks like when an LLM has to **decide which of several heterogeneous sources actually answer a question**, respect **per-role access control** while doing it, and **recover from its own mistakes** (a bad SQL query, a thin retrieval) instead of just failing.

## Skills demonstrated

| Area | What's shown |
| :--- | :--- |
| **Agentic orchestration** | A stateful LangGraph pipeline (`intent → plan → fan-out → synthesis`) where a node dynamically builds and compiles its own per-query subgraph to express step dependencies as graph edges. |
| **Model Context Protocol** | Three standalone MCP servers (SQL, RAG, API) served over streamable HTTP and called through an MCP client. Each server is a thin tool layer over its raw backend; business logic (planning, SQL self-correction, fan-out) lives in `services/`, not in the protocol layer. |
| **Federated / smart search** | A single query is decomposed into typed sub-queries, each mapped to exactly one resource across three heterogeneous backends, executed concurrently where dependencies allow. |
| **Hybrid RAG retrieval** | BM25 keyword search + vector search run in parallel and are fused by rank, instead of relying on embedding similarity alone. An optional cross-encoder reranker (off by default) reorders the results. |
| **Measured model choices** | A model gateway scorecard, and a retrieve-or-fine-tune comparison (prompt, RAG, QLoRA) with frozen test sets, a calibrated judge and an access-control check. |
| **Self-correcting text-to-SQL** | The SQL agent validates its own output; on an error or empty result it feeds the failure back to the LLM for one revised attempt. |
| **Role-based access control end-to-end** | A real JWT auth service (`auth-api`) gates every downstream API; the same role model filters what the planner is even allowed to see, and RAG documents carry per-document `allowed_roles`. |
| **Microservice system design** | Four independently deployable FastAPI services + Postgres/Redis/Qdrant, wired through Docker Compose, with auth fully externalized rather than duplicated per service. |

## How a query flows

```mermaid
flowchart LR
    U([User]) --> UI[/Streamlit Chat UI/]
    UI --> Intent[Intent Node<br/>catalog fetch + role filter]
    Intent --> Plan[Planning Node<br/>LLM decomposes query into steps]
    Plan --> Fanout{{Dependency-ordered fan-out}}
    Fanout --> SQLNode[SQL Agent<br/>+ self-correct retry]
    Fanout --> RAGNode[RAG Agent<br/>+ hybrid search]
    Fanout --> APINode[API Agent]
    SQLNode --> Synth[Synthesis + Citation Node]
    RAGNode --> Synth
    APINode --> Synth
    Synth --> UI

    SQLNode <-.MCP.-> M1[(SQL MCP Server)]
    RAGNode <-.MCP.-> M2[(RAG MCP Server)]
    APINode <-.MCP.-> M3[(API MCP Server)]
    M1 --> DB[(Postgres)]
    M2 --> VDB[(Qdrant + BM25)]
    M3 --> Ext[Mock REST API]
```

1. **Intent** — builds a catalog of every queryable resource (SQL views, RAG documents, API endpoints), filtered down to what the caller's role (`customer` / `worker` / `manager`) is allowed to see.
2. **Planning** — one LLM call (Gemini) decomposes the question into a plan of typed steps, each mapped to a single resource, with dependencies inferred from which steps consume another step's output. Steps that point outside the role-filtered catalog are rejected.
3. **Fan-out** — for each query, a *fresh* LangGraph subgraph is compiled from the plan's steps and dependency edges. Independent steps run concurrently; a dependent step only fires once its predecessors complete — LangGraph's native fan-in, no custom scheduler.
4. **Synthesis** — merges every step's result, attributes each fact to its source, and returns one cited answer to the UI after a reasoning trace that streams step by step.

See [design/Concept-V1.md](design/Concept-V1.md) for the system design and [design/Concept-V1-Offline.md](design/Concept-V1-Offline.md) for the offline evaluation and model adaptation.

## Architecture

### Reference architecture with the model gateway

Every LLM call goes through one model factory to a LiteLLM proxy, so changing `AGENT_MODEL` changes the model for all agents with no code change.

```mermaid
flowchart LR
    U([User]) --> UI[/Streamlit UI/]

    subgraph Agent["agentic_core (LangGraph)"]
        direction TB
        Guard[Guardrail] --> Intent[Intent] --> Plan[Planning] --> Orch["Orchestrator<br/>SQL, RAG and API steps,<br/>evaluation and retry"] --> Synth[Synthesis]
        Factory[Model factory]
    end

    UI --> Guard
    Synth --> UI

    Guard -. LLM .-> Factory
    Plan -. LLM .-> Factory
    Orch -. LLM .-> Factory
    Synth -. LLM .-> Factory

    Factory --> GW["LiteLLM proxy :4000"]
    GW --> Gemini["Gemini API<br/>(default)"]
    GW --> OpenAI[OpenAI API]
    GW --> Ollama["Ollama<br/>(on the host)"]

    Orch -->|MCP| SQL[SQL server :8010]
    Orch -->|MCP| RAG[RAG server :8011]
    Orch -->|MCP| API[API server :8012]

    SQL --> PG[(Postgres)]
    RAG --> QD[(Qdrant + BM25)]
    API --> Services[Integration APIs]
```

The MCP servers make no LLM calls, and embeddings run locally, outside the gateway. For how the models compare on accuracy, cost and latency, see the [model gateway scorecard](artifacts/model-scorecard.md).

### Application layer (`agentic_core/`)

```
graph.py       LangGraph StateGraph wiring — no business logic
nodes/         guardrail, intent, planning, orchestrator, branch, sql, rag, api, synthesis; step_graph.py
services/      business logic (planning, SQL generation + self-correction, evaluation, input resolution) and mcp_client.py, the single path to the MCP servers
mcp_servers/   3 standalone MCP servers (sql/rag/api); each has server.py (tool layer) over backend.py (raw I/O)
state/         LangGraph state + pydantic models
models/        shared enums/constants, incl. the role→resource permission map
prompts/       prompt templates as plain functions/constants
```

`nodes → services → mcp_servers` is a one-way dependency. Nodes never reach a source directly; services call each source through `mcp_client.call_tool` over streamable HTTP. Each server's `backend.py` owns the raw I/O (asyncpg and parameter coercion for SQL, httpx and the Redis route manifest for the API, Qdrant + BM25 for RAG), so the servers stay thin and the logic stays in `services/`. The servers listen on `127.0.0.1` (SQL 8010, RAG 8011, API 8012).

### Data & retrieval

- **`rag_ingestion/`** — standalone pipeline: chunk `documents/*.md` (markdown-header + recursive splitting) → embed with `bge-small-en-v1.5` (fastembed, CPU-only) → upsert into Qdrant. Tracks a manifest so re-ingestion skips unchanged files and preserves granted roles. Reused at query time by the RAG MCP server's backend and by the manager document-upload API.
- **Postgres** — one instance, three databases (`customerdb`, `operationsdb`, `membershipdb`), each with least-privilege `customer`/`worker`/`manager` login roles scoped to a view/function schema — no direct table access.
- **Qdrant** — vector store for the RAG corpus (384-dim embeddings).
- **Redis** — auth-token cache and shared API-permission cache.

### Microservices (`integration/`)

A separate, already-built enterprise-data layer that the SQL MCP server queries against — not part of the LangGraph app itself.

```mermaid
flowchart TB
    subgraph APIs["Application services"]
        direction LR
        AuthAPI["auth-api :8003"]
        SharedAPI["shared-api :8002"]
        CustomerAPI["customer-api :8000"]
        OperationsAPI["operations-api :8001"]
    end
    CachingWorker["caching-worker<br/>(no port — loads Redis lookups at startup)"]
    subgraph Infra
        direction LR
        PG[(Postgres)]
        Redis[(Redis)]
        Qdrant[(Qdrant)]
    end
    SharedAPI -. verify .-> AuthAPI
    CustomerAPI -. verify .-> AuthAPI
    OperationsAPI -. verify .-> AuthAPI
    OperationsAPI -->|cross-db lookup| CustomerAPI
    AuthAPI --> PG
    AuthAPI --> Redis
    SharedAPI --> Redis
    SharedAPI --> Qdrant
    CustomerAPI --> PG
    OperationsAPI --> PG
    CachingWorker --> PG
    CachingWorker --> Redis
```

- **auth-api** — the *only* service holding the JWT secret or a membershipdb connection. Issues tokens on login, caches identity in Redis (`auth:{jti}`), and every other service calls `POST /auth/verify` over HTTP instead of decoding JWTs itself — so revocation is just "is the cache entry still there."
- **shared-api** — generic Redis cache endpoints + manager-only document management (`POST`/`DELETE /shared/documents`), which drives RAG ingestion for runtime document upload/removal.
- **customer-api** / **operations-api** — domain CRUD services (profile/addresses/payments; products/orders/invoices/deliveries), each with its own thin `auth_client.py` calling auth-api rather than importing a shared auth module — keeps every service independently deployable.
- **caching-worker** — loads lookup data (locations, product categories, statuses) into Redis once at startup, and publishes each API's role-permission map (via route reflection) for the Intent node to read.

### Role-based access control

`ROLE_PERMISSIONS_DELTA` (`agentic_core/models/constants.py`) is the single source of truth for which role can reach which resource. It's projected out to each source at its own layer: SQL access is manager-only by design, API permissions are derived from live route decorators and cached in Redis, and RAG documents carry a per-document `allowed_roles` list (stored in the Qdrant payload and the ingestion manifest) that a manager can override on upload.

## 🧰 Tech stack

**🤖 Agentic AI & LLMs**  
![LangGraph](https://img.shields.io/badge/LangGraph-1C3C3C?style=flat-square&logo=langchain&logoColor=white) ![LangChain](https://img.shields.io/badge/LangChain-1C3C3C?style=flat-square&logo=langchain&logoColor=white) ![Gemini 2.5 Flash-Lite](https://img.shields.io/badge/Gemini_2.5_Flash--Lite-8E75B2?style=flat-square&logo=googlegemini&logoColor=white) ![MCP](https://img.shields.io/badge/MCP-000000?style=flat-square&logo=modelcontextprotocol&logoColor=white) ![LangSmith](https://img.shields.io/badge/LangSmith-1C3C3C?style=flat-square&logo=langchain&logoColor=white)

**🔎 Retrieval (RAG)**  
![Qdrant](https://img.shields.io/badge/Qdrant-DC244C?style=flat-square&logo=qdrant&logoColor=white) ![BM25](https://img.shields.io/badge/BM25-555555?style=flat-square) ![bge-small-en-v1.5](https://img.shields.io/badge/bge--small--en--v1.5-FFD21E?style=flat-square&logo=huggingface&logoColor=white) ![fastembed](https://img.shields.io/badge/fastembed-555555?style=flat-square) ![RRF fusion](https://img.shields.io/badge/RRF_fusion-555555?style=flat-square)

**🗄️ Data & Cache**  
![PostgreSQL](https://img.shields.io/badge/PostgreSQL-4169E1?style=flat-square&logo=postgresql&logoColor=white) ![asyncpg](https://img.shields.io/badge/asyncpg-4169E1?style=flat-square) ![Redis](https://img.shields.io/badge/Redis-DC382D?style=flat-square&logo=redis&logoColor=white)

**⚙️ Services & Auth**  
![FastAPI](https://img.shields.io/badge/FastAPI-009688?style=flat-square&logo=fastapi&logoColor=white) ![JWT](https://img.shields.io/badge/JWT-000000?style=flat-square&logo=jsonwebtokens&logoColor=white) ![Pydantic v2](https://img.shields.io/badge/Pydantic_v2-E92063?style=flat-square&logo=pydantic&logoColor=white) ![Docker Compose](https://img.shields.io/badge/Docker_Compose-2496ED?style=flat-square&logo=docker&logoColor=white)

**🖥️ UI & Testing**  
![Streamlit](https://img.shields.io/badge/Streamlit-FF4B4B?style=flat-square&logo=streamlit&logoColor=white) ![pytest](https://img.shields.io/badge/pytest-0A9EDC?style=flat-square&logo=pytest&logoColor=white) ![Python 3.11](https://img.shields.io/badge/Python_3.11-3776AB?style=flat-square&logo=python&logoColor=white)

## Repository layout

```
agentic_core/       LangGraph app: graph, nodes, services, mcp_servers, state, models, prompts
rag_ingestion/       Offline/on-demand RAG ingestion pipeline (chunk, embed, upsert, manifest)
integration/         Independent microservice layer: auth-api, shared-api, customer-api,
                     operations-api, caching-worker + their Postgres schemas
frontend/            Streamlit chat UI (app.py, components, pages, session/graph runner)
documents/           Source markdown policy/SOP documents ingested into RAG
scripts/             Incremental ingestion CLI, DB setup scripts
tests/               pytest suite
experiments/         Offline work: four_way (policy Q&A), triage (ticket triage), finetuning (QLoRA)
artifacts/           Measured results and decisions
design/              Design documents
docs/                Execution and extension plans
litellm/             Model gateway configuration
docker-compose.yaml  Full stack: postgres, redis, qdrant, auth-api, shared-api,
                     customer-api, operations-api, caching-worker
main.py              CLI runner for the graph (no UI)
app.py               Streamlit entrypoint
```

## Running it

> Startup order matters — Compose does not create or seed the databases.

```bash
docker compose up -d postgres redis
```

Run the database setup script once Postgres is healthy (`scripts/recreate-databases.ps1`), then:

```bash
docker compose up -d
```

Ingest the RAG corpus:

```bash
python scripts/ingest_documents.py
```

Start the MCP servers (SQL 8010, RAG 8011, API 8012). The graph reaches every source through them, so they must be running before a query:

```powershell
.\scripts\start_mcp_servers.ps1
```

Launch the chat UI:

```bash
streamlit run app.py
```

Or drive the graph directly without the UI:

```bash
python main.py
```

Copy `.env.example` to `.env` and fill in your Gemini API key and any local overrides before running.

## Automated executions

PowerShell helper scripts under `scripts/` for local dev — each reads config from `.env` at the repo root.

**`app-start.ps1`** — brings up Postgres/Redis, optionally (re)seeds the databases, brings up the rest of the stack, installs Python deps, optionally ingests the RAG corpus, starts the MCP servers, and launches the Streamlit UI.

```bash
.\scripts\app-start.ps1                    # start stack (no DB reset/rebuild) + launch UI
.\scripts\app-start.ps1 -SeedDb             # also recreate/seed databases first
.\scripts\app-start.ps1 -Build              # rebuild docker images before starting
.\scripts\app-start.ps1 -SkipIngest         # skip RAG document ingestion
.\scripts\app-start.ps1 -Port 8600          # run Streamlit on a different port
```

**`recreate-databases.ps1`** — drops and recreates `customerdb`, `operationsdb`, and `membershipdb` on the Postgres container, then reapplies their schema and seed scripts.

```bash
.\scripts\recreate-databases.ps1
```

**`ingest-documents-vdb.ps1`** — brings up Qdrant and (re)ingests `documents/*.md` into it for RAG.

```bash
.\scripts\ingest-documents-vdb.ps1
```

**`start_mcp_servers.ps1`** — starts the SQL, RAG and API MCP servers in their own windows (skipping any already listening) and waits until all three accept connections.

```bash
.\scripts\start_mcp_servers.ps1
```

**`test-execution.ps1`** — runs everything `tests/test_execution.md` describes by hand: brings up the stack, (re)seeds the databases, ingests the RAG docs, starts the MCP servers, and runs the integration tests.

```bash
.\scripts\test-execution.ps1                           # full reset + run
.\scripts\test-execution.ps1 -SkipDbReset               # keep existing DB data
.\scripts\test-execution.ps1 -SkipIngest                # skip RAG (re)ingestion
.\scripts\test-execution.ps1 -SkipBuild                 # don't rebuild images first
.\scripts\test-execution.ps1 -TestArgs "-k customer"     # extra pytest args
```

## Results

**Agent.** Measured on a live stack through the model gateway: 10 questions, 3 runs each, 31 December 2026.

| Measure | `gemini-2.5-flash-lite` (default) | `gpt-6-luna` |
| :--- | ---: | ---: |
| Source routing and document citation | 100% | 100% |
| Expected facts in the answer | 88.9% | 100% |
| Role-based access leaks | 0 | 0 |
| Planning questions passed in all 3 runs | 15/20 | 18/20 |
| Latency p50 / p95 | 7.2 s / 10.5 s | 11.8 s / 20.4 s |
| Median tokens per query | 8,801 | 8,596 |

The integration tests reported no failures for either model. Known gaps: with Gemini, the damaged-item return question missed an expected fact in 2 of 3 runs; with both models, the planner guesses when an order question has no order number. Details: [model gateway scorecard](artifacts/model-scorecard.md). Reproduction steps: [tests/eval/README.md](tests/eval/README.md).

**Retrieve or fine-tune.** An offline comparison on `Qwen/Qwen3-4B`, with test sets that were run once on 2 January 2027.

| Policy questions (test) | Prompt only | Search (C0) | Graded search (C) | Fine-tuned (D) |
| :--- | ---: | ---: | ---: | ---: |
| Correct answers (judge) | 4/53 | **43/53** | 42/53 | 12/53 |
| Declined when it should | 19/22 | 16/22 | 15/22 | 1/22 |
| Latency p95 | 4.0 s | 18.9 s | 27.1 s | 4.0 s |

| Ticket triage (test) | Full rules | Rules and search | Fine-tuned |
| :--- | ---: | ---: | ---: |
| All three fields correct | 41/60 | 40/60 | 43/60 |
| Latency p95 | 1.5 s | 13.0 s | 2.0 s |

* **Retrieve for policy facts.** Fine-tuning did not teach the facts, and the fine-tuned model answered questions it should have declined.
* **Do not automate ticket triage yet.** No variant reaches the bar of 90% with p95 under 3 s.
* **Enforce access control in the search.** The search returned no restricted document in 10 tests; the fine-tuned model answered all 10 whatever the role.

The judge agreed with a human on 25 of 30 labels without seeing its verdicts (27 after two corrections), below and then at the bar of 90%. Details and limits: [decision memo](artifacts/decision-memo.md), [development results](artifacts/four-way-comparison.md).
