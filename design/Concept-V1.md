# Enterprise Federated Smart Search Engine

## 1. Concept
A **federated smart search engine** that takes one natural-language query, routes it to the right data source(s) via MCP servers, retrieves in parallel, and returns a single synthesized, cited answer. It demonstrates agentic orchestration (LangGraph), the Model Context Protocol (multiple real MCP servers), and Retrieval-Augmented Generation — without the enterprise infrastructure (multi-database sprawl, full RBAC, multimodal pipelines) that a larger-scale system would eventually need.

## 2. Executive Summary
EFSSE is a complete, production-shaped slice of the full vision: a LangGraph orchestrator resolves a follow-up question against the conversation so far, guards the query, splits it into independent **branches** (sub-intents), and for each branch tries a ranked **approach** — a dependency-ordered plan of steps mapped to one of **three MCP servers** (SQL database, RAG vector store, mock REST API). RAG retrieval can grade its own results and retry with a rewritten query (off by default). Each approach is self-evaluated against its branch's sub-question; a failed approach is refined into the next-ranked alternative and retried before the branch gives up. A synthesis node then merges every branch's best (or partial) results into one cited answer. The model behind every agent is switchable through a gateway. Everything not required to prove these skills (MCP, RAG, smart federated search, self-correction, model choice) is deferred (see §10).

## 3. System Architecture & High-Level Workflow
* **Request Inception:** User submits a natural-language query; the caller's role (`customer`/`worker`/`manager`) comes from their JWT — see §8.
* **Conversation Memory:** The chat remembers the conversation until the user logs out or switches. A follow-up ("how was it paid?") is rewritten into a standalone question from the last three question-and-answer pairs; a first question is used as asked, with no extra LLM call.
* **Guardrail:** A gate node rejects empty/gibberish input, out-of-scope requests, questions unanswerable in principle, and prompt-injection/instruction-override attempts before any planning happens — a rejected query short-circuits straight to a refusal answer.
* **Intent & Planning:** A node filters the source catalog (APIs / DB views / RAG doc headings) to what the caller's role can access. Planning then runs in two stages: it splits the query into independent branches (sub-intents), and for each branch proposes up to three ranked approaches (a strategy + confidence score each), fully decomposing only the top-ranked approach into typed, dependency-linked steps up front. Steps referencing a resource outside the role-filtered catalog are dropped (cascading to their dependents).
* **Branch-Parallel, Approach-Sequential Execution:** The orchestrator runs every branch concurrently. Within a branch, the current approach's steps execute in dependency order via MCP (steps with no unmet dependencies run concurrently, and a step's output threads into any step depending on it).
* **Self-Evaluation & Refine-Retry:** After an approach's steps finish, an evaluator judges whether the collected results actually answer the branch's sub-question (any step producing only errors/empty output fails immediately without an LLM call). If insufficient and a lower-ranked approach exists, the failure reason is fed back to the planner, which decomposes that next approach's steps, and the branch retries — up to as many ranked approaches as planning proposed (max 3).
* **Self-Correcting Text-to-SQL:** Independently of branch-level retry, the SQL Agent revises and retries its own query once on execution error or an empty result set.
* **Hybrid Retrieval:** The RAG Agent runs keyword (BM25) and vector search in parallel, fuses candidates by Reciprocal Rank Fusion, and filters by the caller's role during both searches. An optional cross-encoder reranker (off by default) reorders the fused candidates.
* **Graded Retrieval (off by default, `RAG_GRADED_RETRIEVAL`):** An LLM grades whether the retrieved chunks can answer the step query. If they cannot, the query is rewritten and retrieval runs once more.
* **Synthesis Node:** For each branch, takes the succeeded approach's results (or the last-tried approach's partial results if every approach failed), merges them across branches, attributes each fact to its source, and produces one cited natural-language answer.
* **Response:** The live "reasoning trace" (guardrail verdict, branches/approaches tried, retries, and why) streams to the UI step by step; the synthesized, cited answer is delivered when synthesis completes. Token-level streaming of the answer is deferred (§10).
* **Model Access:** Every LLM call goes through one model factory to the LiteLLM gateway, so changing `AGENT_MODEL` changes the provider for all agents with no code change.

### Workflow Diagram
```mermaid
sequenceDiagram
    actor U as User (role: customer/worker/manager)
    participant UI as Chat UI
    participant C as Contextualize Node<br/>(conversation memory)
    participant G as Guardrail Node
    participant I as Intent Node<br/>(catalog + role filter)
    participant P as Planning Node<br/>(branches + ranked approaches)
    participant O as Orchestrator Node<br/>(per-branch dispatch)
    participant B as Branch Subgraph<br/>(execute -> evaluate -> refine)
    participant SQL as MCP: SQL Server
    participant RAG as MCP: RAG/Vector Server
    participant API as MCP: Mock API Server
    participant S as Synthesis Node

    U->>UI: Ask natural-language question
    UI->>C: query + role + conversation thread
    opt earlier messages in the thread
        C->>C: rewrite follow-up as a standalone question
    end
    C->>G: standalone question
    alt query rejected (empty/out-of-scope/injection)
        G-->>UI: refusal answer (short-circuit to END)
    else query allowed
        G->>I: filter catalog by role
        I->>P: role-filtered catalog
        P-->>UI: stream: "branch b1: 2 approach(es), trying rank 1 [strategy] (confidence 0.8)"
        P->>O: branches, each with rank-1 approach decomposed into steps
        par every branch runs concurrently
            O->>B: dispatch branch b1
            B->>SQL: rank-1 step (text-to-SQL request)
            Note over B,SQL: on error/empty result,<br/>revise query & retry (max 1x)
            SQL-->>B: step result
            B->>RAG: rank-1 step depending on prior step<br/>(hybrid search, fused + role-filtered)
            Note over B,RAG: chunks graded as insufficient,<br/>rewrite query and retry (max 1x)
            RAG-->>B: fused chunks + citations
            B->>B: evaluate_approach: does result set<br/>answer the branch sub-question?
            alt insufficient and a lower-ranked approach exists
                B->>P: refine_approach(failure_reason) -> next approach's steps
                B->>API: rank-2 step (REST lookup request)
                API-->>B: JSON payload
                B->>B: evaluate_approach again
            end
            B-->>O: branch result: succeeded approach,<br/>or last-tried approach if all failed
        end
        O->>S: aggregate every branch's winning results
        S-->>UI: synthesized, cited answer
    end
    UI-->>U: display answer + reasoning trace
```

### Architecture Overview

#### Microservices
The `integration/` layer (customer/operations microservices + their shared infra) that the SQL MCP server queries against. Auth is fully externalized to its own `auth-api` service — every other API calls it over HTTP (`POST /auth/verify`) instead of decoding JWTs or touching membershipdb itself. Dashed arrows are that auth check; solid arrows are direct DB/cache/HTTP calls.
```mermaid
flowchart TB
    subgraph APIs["Application services"]
        direction LR
        AuthAPI["auth-api :8003<br/>token / logout / verify"]
        SharedAPI["shared-api :8002<br/>cache + documents"]
        CustomerAPI["customer-api :8000"]
        OperationsAPI["operations-api :8001"]
    end

    CachingWorker["caching-worker<br/>(no exposed port)<br/>loads Redis lookups at startup"]

    subgraph Infra["Infrastructure"]
        direction LR
        PG[(Postgres<br/>customerdb / operationsdb / membershipdb)]
        Redis[(Redis)]
        Qdrant[(Qdrant)]
    end

    SharedAPI -. verify .-> AuthAPI
    CustomerAPI -. verify .-> AuthAPI
    OperationsAPI -. verify .-> AuthAPI
    OperationsAPI -->|cross-db lookup, e.g. payment type| CustomerAPI

    AuthAPI --> PG
    AuthAPI --> Redis
    SharedAPI --> Redis
    SharedAPI --> Qdrant
    CustomerAPI --> PG
    OperationsAPI --> PG
    CachingWorker --> PG
    CachingWorker --> Redis
```

#### Gen AI - Architecture
High-level layering — each box is a layer, not an implementation detail; internals (contextualize/guardrail/intent/planning/branch/synthesis nodes) are covered separately in the "Gen AI - Node Graph" section below.

```mermaid
flowchart TB
    U([User]) --> UILayer

    subgraph UILayer["UI Layer"]
        UI[/Streamlit Chat App<br/>streams answer + reasoning trace/]
    end

    UILayer --> AgentLayer

    subgraph AgentLayer["Agentic AI Layer"]
        Orchestrator[["LangGraph Orchestrator<br/>contextualize -> guardrail -> intent -> planning -><br/>branch/approach execution -> synthesis"]]
    end

    AgentLayer <-.MCP protocol.-> MCPLayer

    subgraph MCPLayer["MCP Layer"]
        direction LR
        M1[(SQL MCP Server)]
        M2[(RAG MCP Server)]
        M3[(API MCP Server)]
    end

    MCPLayer --> DataLayer

    AgentLayer -->|every LLM call| GW["LiteLLM gateway"]
    GW --> Gemini["Gemini (default)"]
    GW --> OpenAI[OpenAI model]
    GW --> Local["Local model<br/>(Ollama)"]

    subgraph DataLayer["Data Sources Layer"]
        direction LR
        APIs[Integration APIs<br/>customer-api / operations-api]
        DB[(Postgres<br/>customerdb / operationsdb)]
        Redis[(Redis<br/>role-permission cache)]
        VDB[(Qdrant Vector Store<br/>+ BM25 index)]
    end

    M1 --> DB
    M2 --> VDB
    M3 --> APIs
    M1 -. permissions .-> Redis
    M3 -. permissions .-> Redis
```

#### Document Upload (RAG Ingestion)
A manager-only path, separate from the query-time graph above, that adds/replaces/removes a RAG source document at runtime.

```mermaid
flowchart LR
    Mgr([Manager]) --> UILayer2[/UI Layer<br/>document upload form/]
    UILayer2 -->|POST/DELETE /shared/documents<br/>+ allowed_roles| Ingest["Agentic AI Layer:<br/>rag_ingestion pipeline<br/>chunk + embed (bge-small-en-v1.5)"]
    Docs[(documents/*.md)] --> Ingest
    Ingest -->|upsert / delete by source| VDB[(Vector DB — Qdrant<br/>+ BM25 corpus)]
```

#### Gen AI - Node Graph (`agentic_core/graph.py`)
The graph nests three levels of dynamically-built subgraph inside one static top-level graph. Rather than one crowded diagram, each level is shown separately below, in the order execution reaches them — treat `orchestrator_node`, `branch_graph`, and the step-subgraph as call-outs of the box they replace in the diagram above them.

**Level 1 — top-level graph.** Flat and statically wired: `contextualize_node → guardrail_node → intent_node → planning_node → orchestrator_node → synthesis_node`, with one conditional edge after `guardrail_node` that short-circuits a rejected query straight to `END`.
```mermaid
flowchart LR
    START([START]) --> contextualize_node["contextualize_node<br/>follow-up to standalone question"]
    contextualize_node --> guardrail_node["guardrail_node<br/>reject empty/out-of-scope/injection"]
    guardrail_node -->|rejected| END1([END])
    guardrail_node -->|passed| intent_node["intent_node<br/>catalog fetch + role filter"]
    intent_node --> planning_node["planning_node<br/>branches + ranked approaches<br/>(rank-1 decomposed)"]
    planning_node --> orchestrator_node["orchestrator_node<br/>(see Level 2)"]
    orchestrator_node --> synthesis_node["synthesis_node<br/>per branch: succeeded, else<br/>last-tried approach's results"]
    synthesis_node --> END2([END])
```

**Level 2 — `orchestrator_node`'s dispatch graph.** Built fresh per query: one node per `branch_id` in `state.branches`, all wired from `START` so every branch runs concurrently. Each branch node invokes the compiled `branch_graph` (Level 3) on a state copy scoped to that branch, and returns only that branch's own `step_results`/`trace` so concurrent branches never clobber each other.
```mermaid
flowchart LR
    dispatchStart(("dispatch<br/>START")) --> Branch1["branch b1 node<br/>runs branch_graph<br/>(see Level 3)"]
    dispatchStart --> Branch2["branch b2 node<br/>runs branch_graph"]
    dispatchStart --> BranchN["branch bN node<br/>one node per branch<br/>in state.branches"]
    Branch1 --> dispatchEnd(("dispatch<br/>END"))
    Branch2 --> dispatchEnd
    BranchN --> dispatchEnd
```

**Level 3 — `branch_graph`** (`agentic_core/nodes/branch_node.py`), one instance per branch. A fixed 3-node retry loop: try the current approach, evaluate it, and either stop or refine the next-ranked approach and try again — up to 3 ranked approaches per branch.
```mermaid
flowchart LR
    bStart(("branch<br/>START")) --> execute_approach["execute_approach<br/>builds + runs step-subgraph<br/>for current approach (see Level 4)"]
    execute_approach --> evaluate_approach["evaluate_approach<br/>does result answer<br/>the branch's sub-query?"]
    evaluate_approach -->|succeeded, or no<br/>lower-ranked approach left| bEnd(("branch<br/>END"))
    evaluate_approach -->|insufficient +<br/>next approach exists| refine_approach["refine_approach<br/>decompose next-ranked approach"]
    refine_approach --> execute_approach
```

**Level 4 — step-subgraph for one approach**, built fresh by `execute_approach` via `build_step_graph` (`agentic_core/nodes/step_graph.py`): one node per step (`sql_node`/`rag_node`/`api_node`, each bound to its specific `PlanStep` via `functools.partial`), with edges taken from each step's `depends_on`. LangGraph's normal fan-in semantics (a node runs once all its incoming edges have fired) give dependency-ordered, concurrent-where-possible execution for free. The shape below is one *example* (2 independent steps, one feeding a third) — actual step count and edges vary per plan, and a refined approach gets its own step-subgraph built the same way.
```mermaid
flowchart LR
    stepStart(("step<br/>START")) --> StepSQL["sql_node<br/>bound to step s1"]
    stepStart --> StepAPI["api_node<br/>bound to step s3,<br/>no dependencies"]
    StepSQL --> StepRAG["rag_node<br/>bound to step s2,<br/>depends_on: [s1]"]
    StepRAG --> stepEnd(("step<br/>END"))
    StepAPI --> stepEnd
```

#### Model Gateway
* **Model rule:** Gemini is the default model. Other providers (one OpenAI model, one local Ollama model) are used only for the gateway and the model scorecard, and only through the gateway. The offline evaluation and the prompt, RAG and QLoRA comparison run their own open and judge models outside the agent (see [Concept-V1-Offline.md](Concept-V1-Offline.md)).
* **One factory:** a single function builds the chat model. The follow-up rewrite, planning (decompose and refine), SQL, guardrail and evaluation services and the synthesis node all get their model from it. No provider client is constructed anywhere else in the agent.
* **One proxy:** LiteLLM runs as a service in `docker-compose.yaml` and exposes an OpenAI-compatible endpoint, so the factory needs one client type for all providers.
* **Integrated, not separate:** because the factory is the only integration point, every agent and every scenario (guardrail rejection, multi-branch planning, refine-retry, SQL self-correction, graded retrieval, synthesis) can be run against any configured model.
* **Fallbacks and budgets:** configured, but off during benchmarks so results belong to the named model.
* **Not routed through the gateway:** embeddings (`fastembed`, local).
* **Known risk:** the agents rely on structured output. Support differs between providers, and small local models may fail it. Such failures are scorecard results, not reasons to add per-model code paths.

#### Graded Retrieval
The loop lives in the service layer (`rag_service`), so `rag_node` (which uses it behind a setting) and the offline evaluation harness share it. It runs inside one plan step: search, grade, and if the grade fails, rewrite the query and search once more. The setting is off by default: in the offline test it added latency and no correct answers (see the [decision memo](../artifacts/decision-memo.md)). The retry cap is one, matching the SQL self-correction. The role filter applies to both attempts. It sits below the branch refine-retry loop: the inner loop repairs a weak query, the outer loop changes the approach.

#### Reranker
A cross-encoder in the RAG server backend, behind a flag that is off by default. With the flag on, retrieval takes 20 vector and 20 BM25 candidates, fuses them, reranks the fused list and returns the top 5. With the flag off, it takes 10 of each and returns the top 5 of the fusion.

## 4. Tech Stack
| Component | Technology | Why |
| :--- | :--- | :--- |
| **Orchestration & State Machine** | LangGraph (Python) | Core skill to demonstrate; unchanged from full concept |
| **Agent LLM** | Gemini (`gemini-2.5-flash-lite`) by default, reached through the model gateway | Fast, cheap default for bounded calls; the provider is a configuration choice |
| **Model Gateway** | LiteLLM proxy (docker-compose service) | One endpoint for Gemini, an OpenAI model and a local Ollama model; fallbacks and budgets |
| **Gateway Client** | `langchain-openai` | One client type for every provider behind the gateway |
| **Model Providers** | Gemini API (default), OpenAI API, Ollama (local, on the host) | Two hosted and one local model to switch between and compare |
| **Reranker** (optional) | Cross-encoder such as `BAAI/bge-reranker-base` on CPU, off by default | Better result order without an API fee |
| **Protocol Standard** | Python MCP SDK (FastMCP servers over streamable HTTP; SDK client in `services/mcp_client.py`) | 3 lightweight MCP servers instead of 5+; real network hops between the graph and each source |
| **Structured Data** | Postgres (single instance, 3 databases) | Already the `integration/` layer's data store (customerdb/operationsdb/membershipdb via `docker-compose.yaml`); zero/low ops overhead vs. a full Postgres cluster |
| **Vector Store** | Qdrant (docker-compose service) | Real server-mode vector DB (vs. an embedded store) to demonstrate a production-shaped RAG setup; consistent with the rest of the project already running its infra via compose |
| **Embeddings** | `bge-small-en-v1.5` via `fastembed` | Small, CPU-friendly ONNX embedding model with no torch dependency |
| **Keyword Search / Fusion** | `rank_bm25` (+ RRF score fusion), optional cross-encoder reranker | Cheap hybrid retrieval, no extra infrastructure |
| **API Source** | One mock/local FastAPI endpoint | Proves API-fan-out pattern without needing a real enterprise API |
| **UI Interface** | Streamlit multipage app (`frontend/`) | Fast to stand up; `Smart_Search.py` is the chat entrypoint, `pages/1_Upload_Documents.py` the manager-only document upload page, `components/stepper.py` renders the live reasoning trace scoped by `view_mode` |

**Deliberately left out:** MongoDB/NoSQL, MinIO/S3 blob storage, SQL OLAP warehouse, full dynamic RBAC engine (query rewriting/metadata-filter injection), multimodal/vision pipeline. See §10. (Document-level RBAC for RAG — see §8 — is a lighter, static version of this that *is* in scope.)

## 5. AI & DS Areas
* **Model Gateway & Scorecard:** Provider-independent model access, plus a measured comparison of models on accuracy, cost and latency.
* **Graded Retrieval:** Grade, rewrite and retry on weak RAG results.
* **Input Guardrailing:** An LLM gate that rejects empty/gibberish input, out-of-scope questions, questions unanswerable in principle, and prompt-injection/instruction-override attempts before any planning or retrieval happens.
* **Federated Agentic Search & Routing:** Query decomposition into independent branches (sub-intents) → parallel MCP tool invocation across sources (the headline skill).
* **Multi-Approach Planning with Self-Evaluation & Refine-Retry:** Each branch gets up to 3 ranked candidate approaches (strategy + confidence); an evaluator judges whether a completed approach's results actually answer the sub-question, and an insufficient approach triggers refinement of the next-ranked alternative before falling back to a partial answer.
* **Hybrid RAG Retrieval:** Chunking + embedding, combined BM25 keyword + vector search fused by Reciprocal Rank Fusion, and role-based filtering before citation.
* **Self-Correcting Text-to-SQL:** Natural-language → SQL translation and execution, with a bounded retry loop that revises the query on error or empty result.
* **Result Synthesis with Live Trace:** Merging multi-branch, multi-source payloads into one coherent, attributed answer, delivered to the UI after a reasoning trace that streams step by step.

## 6. Related Technologies/Libraries
* `langgraph`, `langchain-core`
* `litellm` proxy and `langchain-openai` (gateway client)
* Ollama (local model server, installed on the host)
* A cross-encoder reranker model, loaded by the RAG server only when the flag is on
* `mcp` (Model Context Protocol Python SDK)
* `pydantic` (state schema/validation)
* `qdrant-client`, `fastembed` (vector store + embeddings)
* `rank-bm25` (keyword search side of hybrid retrieval)
* `langchain-text-splitters` (markdown-header-aware + recursive chunking)
* `asyncpg` (Postgres driver, already used throughout `integration/`)
* `fastapi` (the integration APIs the API MCP server calls)
* `asyncio` (parallel fan-out)

## 7. Data Sources Description
* **SQL Database:** The already-built `integration/` schemas (customerdb, operationsdb — synthetic data) to prove text-to-SQL + structured retrieval; the SQL MCP server queries against these via a role-scoped Postgres connection, not a separate demo database.
* **RAG Docs:** Six eKart policy/SOP markdown documents (`documents/`), including a shipping and delivery policy, chunked and embedded into Qdrant via the `rag_ingestion` pipeline. Each document (and therefore each of its chunks) carries an `allowed_roles` tag — see §8 — so retrieval is scoped to the caller's role. A new document needs a `ROLE_PERMISSIONS_DELTA` entry for its default roles. A manager can add, replace, or remove a document at runtime through `POST`/`DELETE /shared/documents` (shared-api) instead of only via the offline ingestion script.
* **Mock API:** One FastAPI endpoint simulating a live internal service (e.g., "order status" or "inventory lookup") to prove the API-fan-out pattern.

*(NoSQL, blob/image storage, and OLAP data are not implemented.)*

## 8. Intent Layer
* **Role Tagging (scoped):** Query-time role comes from the real JWT roles already used across `integration/` — `customer`/`worker`/`manager` — rather than a separate demo-only role pair.
* **Follow-up Questions (`contextualize_node` → `contextualize_service.rewrite_question`):** Runs first. With earlier messages in the conversation, one LLM call rewrites the user's message into a question that stands on its own; a message that is already complete or starts a new topic is returned unchanged. Without earlier messages there is no LLM call.
* **Guardrail (`guardrail_node` → `guardrail_service.check_query`):** Runs before the catalog is even fetched, on the standalone question, which is the only text the later nodes use. An empty/whitespace query is rejected without an LLM call; otherwise one LLM call (structured to a `GuardrailVerdict(allowed, reason)`) rejects out-of-scope questions, questions unanswerable in principle, and prompt-injection/instruction-override attempts. A rejection sets `guardrail_passed=False` and `answer=verdict.reason`, and `route_after_guardrail` routes straight to `END` — intent, planning, and execution never run for a rejected query.
* **Source Catalog Retrieval & Role Filtering (`intent_node` → `planning_service.build_catalog`):** The node assembles a catalog of everything queryable by calling each source's own `list_permissions()` (served by that source's MCP server) — `sql_service` (manager-only: the `ss` functions/views the manager connection is actually granted), `rag_service` (per-document `allowed_roles` from `rag_ingestion/data/manifest.json`, itself derived from `ROLE_PERMISSIONS_DELTA` via `rag_ingestion/permissions.py` at ingestion time), and `api_service` (reads the `api-permissions:*` Redis keys that `caching-worker` populates from customer-api's/operations-api's actual route decorators, via `integration/shared/permissions.py`) — then keeps only the entries the caller's role is listed against. `ROLE_PERMISSIONS_DELTA` (`agentic_core/models/constants.py`) is therefore the ultimate source of truth for RAG/API permissions, but the catalog is filtered against each source's own live-materialized view of it, not the static dict directly. Only the filtered catalog is ever shown downstream, so planning can't surface a resource the caller isn't permitted to use.
* **Branch Decomposition & Ranked Approaches (`planning_node` → `planning_service.decompose_query`):** One LLM call takes the user query plus the filtered catalog and splits it into independent **branches** — one per sub-intent of the query. For each branch, the same call proposes up to 3 ranked candidate **approaches** (a `strategy` description + `confidence` score), but only the top-ranked (rank 1) approach is fully decomposed into typed steps up front — each step has a natural-language description, literal inputs (`input_params`) and/or references to another step's output (`input_refs`), and a mapping to one specific resource (one API endpoint / one SQL view-function / one RAG document) within one of the 3 sources. `depends_on` is derived programmatically from `input_refs` rather than asked of the LLM, so ordering can't drift from what a step actually consumes. `planning_node` drops any branch that ends up with zero approaches.
* **Plan Validation (`planning_service.validate_plan`):** Every step's mapped resource is checked against the role-filtered catalog; a step referencing a resource outside the caller's permitted set is dropped, cascading to any step that depended on it. Validation runs on a branch's rank-1 steps at planning time, and again on a refined approach's steps when `refine_approach` produces them (see §9's branch/approach retry loop).
* This is still a **scoped** design: a catalog built from each source's own permission view (SQL signatures and API endpoint docstrings are introspected live), bounded planning LLM calls (one decompose call, plus at most one refine call per failed approach, capped at 3 ranked approaches per branch — no unbounded re-planning), and no learned/adaptive planner.

## 9. Agents, MCP Servers, & Workflows
* **Worker Nodes:** One node per source — SQL Agent (`sql_node` → `sql_service`, with self-correct retry and list-input fan-out for array parameters), RAG Retriever (`rag_node` → `rag_service`), API Handler (`api_node` → `api_service`, with per-row path fan-out) — each reaching its source only through the MCP client (`services/mcp_client.py`). Each is invoked **once per plan step mapped to it, per approach attempt** — a retried approach re-runs its own steps under a fresh composite key (`branch_id.approach_rank.step_id`, from `execution_service.step_result_key`), so results from a failed approach never collide with or leak into the retry.
* **RAG grade and rewrite:** when the setting is on, `rag_service` grades retrieved chunks and retries once with a rewritten query (see §3).
* **Input Resolution (`agentic_core/services/execution_service.py`):** Shared by all three worker nodes — `resolve_step_inputs` merges a step's literal `input_params` with values pulled from upstream `StepResult`s via `input_refs` (dict field extraction, per-row extraction from a list of dicts, or scalar-unwrap of a single-row list); `missing_refs`/`missing_refs_error` short-circuit a step whose required upstream data is missing or errored, without calling its MCP server.
* **MCP Servers:** Three standalone MCP servers built with the MCP Python SDK and served over streamable HTTP on `127.0.0.1` (SQL 8010, RAG 8011, API 8012). Each package splits into `server.py`, the tool layer, and `backend.py`, the raw I/O, so the servers stay thin and the logic stays in `services/`:
  * **SQL server** — `execute_sql(database, query, params)` runs a parameterized query on the manager connection (text params are coerced to the native types asyncpg needs, server-side); `list_sql_permissions` and `describe_sql_objects` return the granted `ss` functions/views with their live signatures, columns and comments.
  * **RAG server** — `search_documents(query, role, top_k, source_file)` runs the hybrid search (Qdrant vector + BM25, Reciprocal Rank Fusion, `allowed_roles` filter on both sides, optional rerank) off the server's event loop; `list_document_permissions` and `describe_documents` serve the ingestion manifest.
  * **API server** — `call_endpoint(service, method, path, authorization_header, params, json)` forwards the caller's bearer token to customer-api/operations-api and returns the JSON body (object or list); a non-2xx answer comes back as `{"_http_error": status}` so `api_service` can raise `ApiCallError` and `api_node` can word a 404 differently from a 422. `list_api_permissions` and `describe_api_endpoints` serve the route manifest in Redis.
* **MCP Client (`agentic_core/services/mcp_client.py`):** `call_tool(server, tool, arguments)` opens one short session to the named server, calls the tool, and returns its structured content. A session per call keeps it independent of whichever event loop (Streamlit, CLI, pytest) is running, and the handshake is negligible on localhost. Each call is traced as an `mcp_call` run in LangSmith. A tool-level error raises `McpToolError`.
* **RAG Ingestion:** A separate, non-graph pipeline (`rag_ingestion/`) chunks, embeds, and upserts `documents/*.md` into Qdrant. `scripts/ingest_documents.py` does this incrementally (skips files whose content hash is unchanged); `rag_ingestion/build_index.py` does a full from-scratch rebuild. The same single-file logic is reused by the manager document-upload endpoint (`POST`/`DELETE /shared/documents`), so an admin can add/replace/remove one RAG source document at runtime without re-running the whole pipeline (see the "Document Upload" diagram in §3).
* **Branch/Approach Retry Loop (`agentic_core/nodes/branch_node.py`, `agentic_core/routes/branch_retry_routing.py`):** The compiled `branch_graph` is a fixed 3-node cycle: `execute_approach` builds and runs a fresh per-approach step-subgraph (via `build_step_graph`), `evaluate_approach` calls `evaluation_service.evaluate_approach` to judge whether the collected results answer the branch's sub-query (an approach whose every step errored or returned nothing fails immediately with no LLM call; otherwise one structured LLM call judges sufficiency), and `route_after_evaluate` sends a succeeded (or exhausted) approach to `END`, or an insufficient one with a lower-ranked alternative still available to `refine_approach`. `refine_approach` calls `planning_service.refine_approach` (one LLM call, using the failure reason as feedback) to decompose the next-ranked approach's steps, validates them against the catalog, and loops back into `execute_approach`.
* **Conversation Memory (`agentic_core/graph.py`):** The chat UI runs `chat_graph`, compiled with LangGraph's in-memory checkpointer, under one `thread_id` per login, so one user's conversation is never visible to another. `State.messages` (reducer `add_messages`) carries over between turns; results, branches, trace and answer are cleared at the start of each turn. Only the top-level graph is saved: the nested graphs are compiled with `checkpointer=False`. The caller's JWT travels in the run context (`RunContext`), not in `State`, so it is never written to a checkpoint. The CLI and the evals run `graph`, the same workflow without a checkpointer. Conversations do not survive a restart of the UI process.
* **LangGraph Workflow:** `contextualize (follow-up to standalone question) → guardrail (reject bad input) → intent (catalog fetch + role filter) → plan (branch decomposition + ranked approaches) → orchestrate (per-branch dispatch of the branch/approach retry loop) → synthesis → stream respond` — a flat, statically-wired top-level graph (`agentic_core/graph.py`) with one conditional edge after `guardrail_node`. All the dynamic scheduling lives inside `orchestrator_node`, which builds a **dispatch graph** with one node per branch (all running concurrently from `START`), each invoking the compiled `branch_graph` on a state copy scoped to that branch so sibling branches' `step_results`/`trace` never clobber each other. Inside a branch, `execute_approach` builds a **fresh `StateGraph`** from the current approach's steps, wiring one node per step (`sql_node`/`rag_node`/`api_node`, each bound to its specific step via `functools.partial`) with edges taken directly from each step's `depends_on`. LangGraph's normal edge semantics already provide the DAG scheduling this needs — a step with multiple incoming edges only runs once all of them have completed, and independent steps execute concurrently — so no custom dispatcher/scheduler loop is needed anywhere in this nesting. The live reasoning trace (guardrail verdict, branches and approaches tried, retries triggered, what each step returned) streams to the UI for transparency.

## 10. Deferred to Future Versions
To keep the system focused, the following from the original concept are explicitly out of scope for now:
* MCP server pinning/allowlisting and on-behalf-of tokens (built in the Lumio tool gateway first)
* NoSQL store, Blob/S3 storage, SQL OLAP warehouse
* Full dynamic RBAC (query rewriting, metadata-filter injection)
* Multimodal / vision-language image processing
* Critic/validation node for cross-source discrepancy resolution (the synthesis node merges + cites per branch; it doesn't reconcile conflicting facts across branches)
* A dedicated per-row fan-out step type in the plan model. The system handles the common case inside `api_node` only: when exactly one path parameter resolves to a list, the endpoint is called once per value (de-duplicated, capped at 25) and the rows are merged. Two list-valued path params, or more than 25 values, still fail the step.

* Conversations that survive a restart (a database-backed checkpointer) and memory across logins.
* Token-level streaming of the synthesized answer. The system streams the reasoning trace per node and delivers the answer whole; streaming tokens would use LangGraph's `messages` stream mode, filtered to `synthesis_node`, plus a partial-answer area in the UI.
* An S3-compatible blob store (for example SeaweedFS) for the documents, manifest and corpus in place of the host-mounted `documents/` and `rag_ingestion/data/` directories.

These remain valid additions once the system proves the core MCP + RAG + smart-search pattern end-to-end.
