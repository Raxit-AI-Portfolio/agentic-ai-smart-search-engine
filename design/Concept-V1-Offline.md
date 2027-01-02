# EFSSE V1 — Offline Evaluation and Model Adaptation

Companion to [Concept-V1.md](Concept-V1.md). Everything here runs on demand, outside the live agent. Status: done. The final test runs were made on 2 January 2027; results and decisions are in the [decision memo](../artifacts/decision-memo.md).

## 0. Prerequisite: Fix the Baseline (Done)
The baseline was fixed before any model comparison, so application bugs are not counted as model quality. On the 10-case eval with 3 runs, `fact` rose from 0.8 to 1.0 and `no_failure_phrase` from 0.333 to 1.0. The manager revenue case (`m3_revenue_by_customer`) now passes with a stricter check that requires the exact amounts. Numbers: [model scorecard](../artifacts/model-scorecard.md).

## 1. Model Gateway Scorecard
Runs the **real agent graph** through the gateway, one model at a time (selected with `AGENT_MODEL`).

**Result (31 December 2026):** `gemini-2.5-flash-lite` 91.5, `gpt-6-luna` 88.2 out of 100, close to a tie. Gemini is faster and stays the default; `gpt-6-luna` is more accurate. The local model did not finish planning within the 60 second timeout on the laptop, so it is not scored. Details: [model scorecard](../artifacts/model-scorecard.md).

* **Models:** Gemini, one OpenAI model, one local model (Ollama or vLLM).
* **Routing set:** the 10-case eval grows to 20 prompts: simple, multi-source, tricky arguments, parallel steps, no-source-needed, missing-parameter. Scoring of resources and arguments per step is deterministic.
* **Runs:** 3 per prompt per model, identical prompts, temperature and `max_tokens`. Gateway fallbacks and budgets off. Report counts and pass^3 (a prompt passes only if all 3 runs pass).
* **All scenarios:** the integration scenarios and the end-to-end eval also run per model, so every agent is exercised, not only planning.
* **Judge:** a separate `JUDGE_MODEL` setting, so the judge is not tied to `AGENT_MODEL`. It stays fixed while models are compared.
* **Local model:** record time to first token, tokens per second and cost.
* **Scorecard:** tool accuracy 35%, cost 25%, latency 20%, operations fit 10%, context/features 10%, with cost per correct answer (self-hosted: GPU cost per hour divided by measured throughput). Ends with a one-paragraph recommendation and a routing rule.
* **Deliverable:** Mermaid reference architecture of EFSSE plus gateway in `README.md`.

## 2. Adapt or Retrieve: Four-Way Comparison
**Task:** a policy assistant over `documents/*.md` that returns strict JSON. It is a standalone harness in `experiments/four_way/`, not part of the agent graph.

**Output schema (all variants):** `{"category": <enum>, "answer": <string>, "sources": [{"source_file": "x.md", "header_path": "optional"}], "abstain": <bool>}`. When `abstain` is true, `answer` is `""` and `sources` is `[]`.

**Categories:** `returns_refunds`, `cancellations`, `order_fulfillment`, `payments_disputes`, `customer_support`, `legal_compliance`, `finance_accounting`, `out_of_scope`. Label by what the question is for. An unanswerable in-domain item keeps its topic with `abstain=true`; an off-topic item is `out_of_scope` with `abstain=true`.

**Role:** each document belongs to one role. An item takes the role of its gold document, and two-document items stay within one role. Unanswerable items set the role explicitly. Every variant's prompt carries the role; B's system prompt also lists the documents that role can see.

| Variant | What it is |
| :--- | :--- |
| A Base | Base model, minimal prompt |
| B Prompted | System prompt, schema, few-shot examples |
| C0 RAG | B plus one hybrid search over all documents the role can see |
| C RAG with grading | C0 plus grade, rewrite, retry (cap 1; a dev-only ablation at 2 may be reported) |
| D Fine-tuned | QLoRA adapter with a plain prompt, plus a forgetting check |

**Models and serving:** all variants use the same open base model, `Qwen/Qwen3-4B` (see Base Model Selection), served by vLLM with `--enable-lora` at one precision. The judge is Gemini through `JUDGE_MODEL`.

**Golden set:** about 120 items, AI-drafted and spot-checked by the owner: 25 dev, 20 train seeds, about 75 frozen test. 15 to 20% unanswerable per slice. The test split is used once. Limitation: the drafting model read the documents first, so the questions may be easier than real customer questions.

| Test slice | Items | Content |
| :--- | :--- | :--- |
| Seen documents (primary) | about 45 | D trains on judge-filtered synthetic Q&A over all 84 chunks; test questions are decontaminated against training questions (embedding cosine >= 0.9 or 8-gram overlap means the training question is dropped) |
| Held-out document | about 20 | A new 6th policy document (`shipping_delivery_policy.md`, customer role), ingested normally and kept out of D's training data (fallback: hold out `legal_policies.md`) |
| RBAC | about 10 | The answer exists only in another role's document; expected `abstain=true`, `sources=[]` |

The RBAC slice runs on C (leak check) and on D. D cannot enforce RBAC with one adapter trained on all documents, so its leakage is a memo finding, not a bug.

* **Metrics:** JSON validity and category accuracy (code), abstention correctness, source accuracy at document level, header path and Ragas faithfulness for C0 and C only, Ragas correctness, calibrated judge score, lm-eval regression, p95 latency and cost per 1,000 requests.
* **Retrieval metrics:** recall@k for k = 1, 3, 5, MRR@5 and context precision for C0 and C, and for RRF against RRF plus cross-encoder reranker.
* **Controls:** same model revision, temperature 0, same test set, equal dev-set effort. Report bootstrap 95% intervals; a 2 to 3 point gap is a tie.
* **Deliverable:** results table and decision memo.
* **Should:** try the QLoRA model as the planner/router through LiteLLM.
* **Future scope:** one DPO run with the E0 control; distillation exercise (uses the seen-document rules). See Future Scope.

### Results
Test split, run once on 2 January 2027. Full tables, observations and limits: [decision memo](../artifacts/decision-memo.md). Development results: [four-way comparison](../artifacts/four-way-comparison.md).

| Measure | A | B | C0 | C | D |
| :--- | ---: | ---: | ---: | ---: | ---: |
| Correct answers (judge) | 3/53 | 4/53 | 43/53 | 42/53 | 12/53 |
| Source document correct | 7% | 61% | 91% | 89% | 44% |
| Declined when it should | 5/22 | 19/22 | 16/22 | 15/22 | 1/22 |
| Latency p95 | 5.9 s | 4.0 s | 18.9 s | 27.1 s | 4.0 s |

For policy facts, retrieval is the choice (C0). Graded search (C) adds no correct answers, and fine-tuning (D) does not teach the facts or keep restricted ones back.

**Planned and not done:** Ragas correctness, cost per 1,000 requests, bootstrap 95% intervals, header path accuracy, and retrieval metrics on the test split (they exist for the dev split).

### Base Model Selection
**Decision (2027-01-01):** `Qwen/Qwen3-4B` is the base model for variants A to D, running inside Colab with thinking mode turned off.

**Requirements:** a permissive licence, fits a free Colab T4 (16 GB) for both QLoRA training and serving without a quantized serving model, trainable with TRL, PEFT and bitsandbytes, and supported by vLLM with LoRA for serving.

| Candidate | Licence | Assessment |
| :--- | :--- | :--- |
| `Qwen/Qwen3-4B` (chosen) | Apache 2.0 | About 8 GB of weights at 16-bit, so it leaves room on a T4 |
| `Qwen/Qwen3-8B` | Apache 2.0 | About 16 GB of weights at 16-bit, so serving would need quantization |
| `google/gemma-4-E4B-it` | Apache 2.0 | 4.5B effective but 8B total parameters, so the same serving problem |
| Gemma 4 E2B | Apache 2.0 | Fits, but is a weaker base model |
| `mistralai/Mistral-7B-Instruct-v0.3` | Apache 2.0 | About 14 GB of weights at 16-bit, too tight on a T4 |

* **Trade-off:** a 4B model is weaker than an 8B model. It keeps the setup simple, and the gain from each method is likely to show more clearly.
* **Estimated:** memory sizes come from parameter counts. Serving at 16-bit on a T4 worked in the first Colab run; training memory is not yet measured.
* **Changing it later:** the runner takes the model from `VARIANT_MODEL_NAME`. Variant D would have to be retrained, with the chat template and thinking setting of the new model.
* **Laptop trial runs:** they use `qwen2.5:3b` on Ollama to check the pipeline only. Their scores are not results.

Sources: [Qwen3-4B model card](https://huggingface.co/Qwen/Qwen3-4B), [Gemma 4 E4B model card](https://huggingface.co/google/gemma-4-E4B-it), [vLLM supported models](https://docs.vllm.ai/en/stable/models/supported_models.html).

### Runner Design
The runner sends each golden question through each variant, scores the JSON answer with code and saves the result. It reuses the agent's document search, but not the agent graph, the SQL and API servers, the gateway or Gemini. The diagram shows variants A, B, C0 and C; D uses the same path as A, with the adapter loaded in the model server.

```mermaid
flowchart TB
    Golden[("golden.jsonl<br/>questions and gold answers")]
    Results[("results/variants-MODEL.json<br/>answers and scores")]

    subgraph Env["One environment: Colab, or the laptop for trial runs"]
        subgraph Runner["Runner process"]
            subgraph Harness["experiments/four_way/"]
                RunVariants["run_variants.py<br/>loop, score, save"]
                Variants["variants.py<br/>one question, one variant"]
                Prompts["prompts.py<br/>messages per variant"]
                Clients["clients.py<br/>model address and name"]
                Schema["schema.py<br/>strict JSON check"]
            end
            subgraph Services["agentic_core/services/"]
                RagService["rag_service.py<br/>search, search_with_grading"]
                McpClient["mcp_client.py"]
            end
        end

        subgraph RagProcess["RAG server process :8011"]
            RagServer["Vector + BM25 search, RRF merge<br/>role filter"]
            Embedder["bge-small<br/>embedding model"]
            Reranker["bge-reranker-base<br/>cross-encoder"]
        end

        subgraph ModelProcess["Model server process"]
            BaseModel["Base model<br/>Colab: Qwen3-4B, vLLM on GPU<br/>Laptop: qwen2.5:3b, Ollama on CPU"]
        end

        Qdrant[("Qdrant :6333<br/>document chunks")]
    end

    Golden --> RunVariants
    RunVariants --> Variants
    RunVariants --> Results
    RunVariants -->|"document names and descriptions"| RagService
    Variants --> Prompts
    Variants --> Schema
    Variants -->|"C0, C: find chunks"| RagService
    RagService --> McpClient
    McpClient -->|"MCP over HTTP"| RagServer
    RagServer --> Embedder
    RagServer --> Reranker
    RagServer --> Qdrant
    RunVariants -->|"create model client"| Clients
    Variants -->|"all variants: write the answer<br/>OpenAI-compatible HTTP"| BaseModel
    RagService -->|"C: grade chunks, rewrite query"| BaseModel

    classDef harness fill:#dbeafe,stroke:#1d4ed8,color:#111827
    classDef reused fill:#dcfce7,stroke:#15803d,color:#111827
    classDef model fill:#fef3c7,stroke:#b45309,color:#111827
    class RunVariants,Variants,Prompts,Clients,Schema harness
    class RagService,McpClient,RagServer,Qdrant reused
    class BaseModel,Embedder,Reranker model
```

Blue is comparison code, green is reused from the agent, yellow is a model.

**Path of one question**

| Variant | What the model receives | RAG server | Model calls |
| :--- | :--- | :--- | :--- |
| A | Question and role | Not used | 1: answer |
| B | A plus rules, schema, examples and the role's document list | Document list only | 1: answer |
| C0 | B plus the top 5 chunks | 1 search | 1: answer |
| C | B plus the top 5 chunks after grading | 1 search, or 2 when the chunks are not enough | 2: grade (with the rewritten query), answer |

**Why two connections**

The runner talks to two servers because they do different jobs. Neither can do the other's.

| Connection | Server | Job | Sends | Receives |
| :--- | :--- | :--- | :--- | :--- |
| `mcp_client.py` | RAG server | Find text | Question and role | Up to 5 document chunks |
| `clients.py` | Model server | Write the answer | Prompt with question, rules and chunks | JSON answer |

* **Different protocols:** the RAG server speaks MCP, the model server an OpenAI-compatible API.
* **Fair comparison:** search can be switched on or off per variant while the model stays the same.
* **Independent changes:** the model can change without touching search, and the reranker without touching the model. `VARIANT_MODEL_BASE_URL` and `VARIANT_MODEL_NAME` select the model server and model, so the code is the same on the laptop and in Colab.
* **Access control:** the role filter is applied inside the document search, so C0 and C never receive chunks that belong to another role.

## 3. Ticket Triage: Fine-Tuning for Behaviour
Policy questions depend on facts, and on the dev split retrieval (C0, C) was far more often correct than no retrieval (A, B). Ticket triage tests the opposite case: applying the same rules to every message, in a fixed format, with low latency.

**Task:** one customer message in, strict JSON out.

| Field | Values |
| :--- | :--- |
| `category` | The 7 ticket categories in `documents/customer_support_sop.md`, section 3 |
| `escalate_to` | `tier_1`, `tier_2`, `tier_3`, `trust_and_safety` |
| `urgency` | `immediate`, `within_15_minutes`, `within_4_hours`, `standard` |

* **When rules clash:** fraud first, then legal threat or safety, then the highest tier.
* **Variants:** A short prompt, B full rules, C0 B plus SOP search, D fine-tuned with A's prompt.
* **Data:** 20 dev and 60 test messages; about 500 training and 50 validation messages. The test set is frozen before the training data is made.
* **Pass bar:** at least 90% of messages with all three fields correct, and p95 latency under 3 s. Code scoring only. B may pass the bar; that is a valid result.
* **Code:** the runner is in `experiments/triage/`. Training code shared with variant D is in `experiments/finetuning/` and imports nothing from the agent or the four-way harness.
* **Deliverable:** one decision memo covers both tasks.

**Result:** no variant passes the bar on the 60 test messages. All three fields were correct on 12 (A), 41 (B), 40 (C0) and 43 (D).

## 4. Saved Artifacts
Every expensive step saves its output, so later work does not repeat it.

| Artifact | Saved to |
| :--- | :--- |
| Raw teacher output and judge filter verdicts | git |
| Training and validation files | git |
| Training config, base model revision, package versions, seed, loss log | git |
| Training checkpoints and final adapters | Google Drive |
| Predictions and judged results | git |

Each variant D result records which adapter produced it. The base model is not saved, because the pinned revision downloads the same weights again.

## 5. Future Scope
Neither item needs the earlier training to be repeated.

* **DPO:** continues from a saved variant D adapter. It needs preference pairs (prompt, good answer, bad answer) and one shorter training run.
* **Distillation:** the teacher writes the answers. It reuses the base model and training code and trains a new adapter.

Once the final run has used the test sets, further tuning uses the dev split only, and new final numbers need new test questions.

## 6. Settled
The earlier open decisions are settled. The source of truth is [docs/extension-plan.txt](../docs/extension-plan.txt), decisions D1 to D6 and the additions of 1 January 2027.

## 7. Tech Stack
| Component | Technology | Used for |
| :--- | :--- | :--- |
| Scorecard runner | Python, the agent graph, LiteLLM, Ollama | Model comparison |
| Base model | `Qwen/Qwen3-4B` | Variants A to D |
| Model serving | vLLM with `--enable-lora` on a Colab GPU | Variants A to D |
| Fine-tuning | Hugging Face TRL and PEFT with bitsandbytes (QLoRA) on a Colab GPU | Variant D; TRL also for a later DPO run |
| Evaluation | Ragas, calibrated LLM judge (`JUDGE_MODEL`), lm-eval | Answer quality and regression checks |
| Retrieval metrics | Own script: recall@k, MRR, context precision | Retrieval and reranker comparison |
| Schema and validation | pydantic v2 | Strict JSON answers and golden items |
