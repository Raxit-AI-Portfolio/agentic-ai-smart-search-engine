# Adapt or Retrieve: Findings on the Development Sets

Should a policy assistant look facts up (retrieval) or have them trained in (fine-tuning)? This page records two tasks: policy questions and answers (facts), and support ticket triage (behaviour). All results are on development data. The runs on the separate test sets are still to come, so these numbers show a direction and are not final. Measured on 1 and 2 January 2027.

**The test runs are done.** The final results and decisions are in [decision-memo.md](decision-memo.md). They change one conclusion below: on the test messages, no ticket triage variant passes the bar.

## Summary

**For policy facts: retrieve. For ticket triage: fine-tune, as far as the development messages show.**

### Policy questions

| | Retrieval (C0) | Fine-tuning (D) |
| :--- | :--- | :--- |
| Correct answers | **16 of 21** | 7 of 21 |
| Question with no answer in the documents | Abstained on 4 of 4 | Answered all 4, with invented facts |
| Source document correct | **100%** | 80% |
| Latency p95 | 20.0 s | **3.8 s** |
| Mean input tokens | 1,406 | **149** |
| When a policy changes | Index the document again | Create new training data and train again |

- **Fine-tuning taught the form, not the facts.** With the same short prompt, the correct source document rose from 8% to 80% and correct answers from 2 to 7 of 21. Exact limits and conditions are often wrong. For example, D allows a personalized item to be cancelled for 1 hour 30 minutes; the policy says 1 hour.
- **Fine-tuning made the model answer when it should not.** D never abstained, although 52 of its 410 training examples teach abstaining. It stated an hourly wage of $15 and an instalment fee of 19.9% APR. Neither is in the documents.
- **A better prompt alone does not help with facts.** B has the full rules and still answers only 2 of 21 correctly.
- **Grading the search results shows no gain in correct answers.** C and C0 differ by one question, and C is slower.
- **Fine-tuning is the fast and cheap option per request.** This is why it is tested next on ticket triage, where the task is to apply fixed rules and not to recall facts.

### Ticket triage

- **Fine-tuning is the only variant that passes the bar.** D gets all three fields right on 18 of 20 messages with p95 latency of 2.0 s. The bar, set before the first run, is 90% and under 3 s.
- **The same short prompt goes from 1 to 18 of 20** through training.
- **Full rules in the prompt reach 15 of 20.** Adding search gives no gain and takes 12.7 s.
- **The pass is narrow.** D is exactly on the bar, so one more error would fail it.

## Setup

| Item | Value |
| :--- | :--- |
| Questions | 25 development questions: 21 answerable, 4 not answerable |
| Documents | 6 policy documents. D was trained on 5 of them; no development question needs the sixth |
| Model for all variants | `Qwen/Qwen3-4B`, thinking off, temperature 0, served by vLLM on a Colab T4 |
| Judge for answer correctness | `gemini-3.5-flash-lite` |

| Variant | What it is |
| :--- | :--- |
| A | Short prompt |
| B | Full rules, examples and the list of documents the role can see |
| C0 | B plus one document search |
| C | B plus a search whose results are graded, with one rewritten search if they are not enough |
| D | Fine-tuned model (QLoRA adapter) with A's short prompt and no search |

## Answers

Reranker on. The judge scores only the answerable questions. Everything else is scored by code.

| Measure | A | B | C0 | C | D |
| :--- | ---: | ---: | ---: | ---: | ---: |
| Correct answers (judge) | 2/21 | 2/21 | **16/21** | 15/21 | 7/21 |
| Valid JSON | 96% | 100% | 100% | 100% | 100% |
| Category correct | 72% | 84% | 84% | **88%** | 80% |
| Source document correct | 8% | 80% | **100%** | **100%** | 80% |
| Abstained when it should | 2/4 | 4/4 | 4/4 | 4/4 | **0/4** |
| Abstained when it should not | 0/21 | 4/21 | 0/21 | 0/21 | 0/21 |
| Latency p95 | 11.2 s | 6.1 s | 20.0 s | 27.8 s | **3.8 s** |
| Mean input tokens | 149 | 695 | 1,406 | 2,234 | 149 |
| Mean output tokens | 100 | 65 | 98 | 189 | **43** |

**Where retrieval still fails.** C0 and C share five wrong answers. In two (`dev-002`, `dev-020`) the search did not return the right section. In the other three (`dev-001`, `dev-006`, `dev-014`) the model had the right section and used it wrongly.

**Two judge verdicts are doubtful.** All verdicts for D and all wrong verdicts for C0 and C were read by an AI assistant. `dev-013` for D was marked correct, but its advice differs from the policy. `dev-005` for C was marked wrong, but it gives the right reasons and adds two more. With both changed, the result is C0 16, C 16 and D 6. The table keeps the judge's verdicts.

## Training of variant D

| Item | Value |
| :--- | :--- |
| Training data | 410 examples for training, 50 for validation, written by `gpt-6-luna` from 5 documents and filtered by the judge |
| Method | QLoRA, rank 16, learning rate 0.0002, 3 epochs |
| Validation loss after epochs 1, 2 and 3 | 0.770, **0.695**, 0.753 |
| Adapter used | Epoch 2 (`checkpoint-104`), chosen on the validation loss before D answered any development question |

**Forgetting check.** The base model and the adapter answered the same 100 questions per task, with `lm-eval` 0.4.13.

| Task | Base model | Adapter |
| :--- | ---: | ---: |
| Arithmetic (`gsm8k`, flexible match) | 75% | 86% |
| Following instructions (`ifeval`, strict, per prompt) | 75% | 73% |
| Following instructions (`ifeval`, loose, per prompt) | 81% | 75% |

There is no clear loss of general ability: no drop is above the limit of about 10 points set before the run. The gain in arithmetic is mostly a scoring effect. In 9 of the 15 questions that only the adapter got right, the base model's answer was also right, but the scorer could not read its format. Counting those, the base model has at least 84%.

## Document search

Scored on the 21 answerable questions. These runs predate the sixth document, and the grading model was `gemini-2.5-flash-lite`, not Qwen.

| Measure | C0, no reranker | C0, reranker | C, no reranker | C, reranker |
| :--- | ---: | ---: | ---: | ---: |
| Right section in top 1 | 33% | 52% | 38% | **57%** |
| Right section in top 3 | 52% | 81% | 62% | **86%** |
| Right section in top 5 | 62% | 86% | 81% | **95%** |
| MRR at 5 | 0.44 | 0.67 | 0.53 | **0.72** |

The reranker is `BAAI/bge-reranker-base`. Without it, vector and keyword results are merged by rank only (RRF).

## Ticket triage

Each customer message gets three fields: category, escalation tier and urgency. The rules come from the support procedure. Code scores the fields, so no judge is used. Same base model and runtime as above.

| Variant | What it is |
| :--- | :--- |
| A | Short prompt that names the fields and allowed values, without the rules |
| B | Full rules and examples |
| C0 | B plus one search in the support procedure |
| D | Fine-tuned model (QLoRA adapter) with A's short prompt |

| Measure (20 development messages) | A | B | C0 | D |
| :--- | ---: | ---: | ---: | ---: |
| All three fields correct | 1/20 | 15/20 | 15/20 | **18/20** |
| Category correct | 65% | 90% | 85% | **95%** |
| Escalation tier correct | 30% | 85% | 90% | **95%** |
| Urgency correct | 40% | 95% | 95% | **100%** |
| Valid JSON | 100% | 100% | 100% | 100% |
| Latency p95 | **1.2 s** | 1.4 s | 12.7 s | 2.0 s |
| Mean input tokens | **154** | 713 | 1,480 | **154** |
| Mean output tokens | 29 | 28 | 27 | 22 |
| Passes the bar | No | No | No | **Yes** |

**Errors of D.** In `dev-011`, a long message asks for a refund of $1,150 and gets tier 2 instead of tier 3. A possible cause, not tested, is that the training data never writes an amount with a comma. In `dev-020`, a product safety problem with a request for a manager gets the right tier and urgency but the wrong category.

**Effect of the B prompt change.** In an earlier run, B had 12 of 20 and C0 had 14 of 20 (commit `7ab47e3`). Three examples with combined rules were then added to the full rules, and the prompt was frozen.

### Training of the triage adapter

| Item | Value |
| :--- | :--- |
| Method of making the data | Code chose the content and label of each message, `gpt-6-luna` wrote the text, and a judge labelled it again |
| Messages | 718 written, 649 accepted by the judge, 62 more accepted on review, 1 dropped for overlap |
| Training data | 660 examples for training, 50 for validation ([dataset card](../experiments/triage/training_data/README.md)) |
| Method | QLoRA, rank 16, learning rate 0.0002, 3 epochs |
| Validation loss after epochs 1, 2 and 3 | 0.0126, 0.0200, **0.0010** |
| Adapter used | Epoch 3, chosen on the validation loss before D saw any development message |

The very low validation loss shows that the validation messages are close to the training messages. It is not a measure of quality on other messages.

## Design decisions and the measurements behind them

| Decision | Measurement |
| :--- | :--- |
| Retrieval for policy questions, no further fine-tuning on them | 16/21 correct with one search, against 7/21 for the fine-tuned model, which also never abstained. |
| Use the epoch 2 adapter for D | Validation loss 0.695, against 0.753 after epoch 3. |
| Use the reranker in the comparison | Right section in the top 5: 13/21 without, 18/21 with (C0). The application default is still off. |
| Keep C0 and C as separate variants | C0 has 16/21 correct and C has 15/21, while p95 latency rises from 20.0 s to 27.8 s. |
| Add support ticket triage as a second task | Triage tests behaviour: the same rules on every message, in a fixed format and quickly. This is where fine-tuning has a fair chance. |
| Fine-tuning for ticket triage, to be confirmed on the test messages | 18/20 all correct for the fine-tuned model, against 15/20 with full rules and 15/20 with search. |
| No search for ticket triage | 15/20 with and without search, and p95 latency rises from 1.4 s to 12.7 s. |
| `Qwen/Qwen3-4B` as the base model | About 8 GB of weights at 16-bit, against about 16 GB for the 8B model, on a 16 GB T4. These sizes are estimates. The model then ran all 125 answers without an error. |

## Limits

- The set is small. One question is about 5 percentage points, and only 4 questions test abstention.
- These are development questions, which were used to tune the prompts. The separate test set has not been used.
- The questions were drafted by an AI model that had read the documents, so they may be easier than real customer questions.
- D was trained once, with one set of settings and 410 examples. More data could raise its score.
- This run replaces an earlier one with four variants. Five development questions were corrected and a sixth document was added in between, so the two runs cannot be compared.
- Latency includes the reranker running on the Colab CPU. A GPU or a smaller reranker would change it.
- The judge runs without a fixed temperature, so its verdicts can vary slightly between runs.
- The triage set is small: one message is 5 percentage points.
- Errors on the triage development messages shaped the added prompt examples and the training scenarios, so the scores of B, C0 and D are likely optimistic.
- The triage messages and training messages were written by AI models, so real messages may be harder.

## Source files

Result files are in [experiments/four_way/results/](../experiments/four_way/results/), with the forgetting check under `forgetting/`, and in [experiments/triage/results/](../experiments/triage/results/). The design is in [Concept-V1-Offline.md](../design/Concept-V1-Offline.md).
