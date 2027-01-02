# Dataset card: policy Q&A training data for variant D

Synthetic questions and answers on the five seen policy documents of eKart, an invented company. They train the QLoRA adapter of variant D in the four-way comparison.

| File | Content |
|---|---|
| `raw_examples.jsonl` | Teacher output before filtering |
| `verdicts.jsonl` | The judge's verdict and reason per raw example |
| `dropped_overlaps.jsonl` | Questions removed because they are too close to a dev or test question |
| `train.jsonl`, `validation.jsonl` | Final files, read by `experiments/finetuning/train_adapter.py` |

## How it is made

1. **Teacher:** `gpt-6-luna` writes up to 7 questions per document chunk, and questions that should not be answered.
2. **Hidden from role:** some answerable questions are given to a role that may not see the source document. The right reply is to abstain.
3. **Judge:** `gemini-3.5-flash-lite`, a different model family, removes unsupported answers and questions that should not be abstained on.
4. **Overlap check:** questions with an embedding cosine of 0.9 or more, or 8 equal words in a row, compared with a dev or test question are dropped.
5. **Split:** 50 validation examples, the rest for training, with a fixed seed.

The teacher does not see the dev questions, the test questions or `shipping_delivery_policy.md`, which tests knowledge that is not in the training data.

## Counts

| Stage | Examples |
|---|---:|
| Written by the teacher | 496 |
| Accepted by the judge | 470 |
| Dropped for overlap with a dev or test question | 10 |
| Training | 410, of which 52 abstain |
| Validation | 50, of which 6 abstain |

The 496 raw examples are 436 answerable, 30 not in the documents, 18 hidden from the role and 12 out of scope.

One chunk, `order_processing_sop.md::6` (checks on cash on delivery orders), has no answerable training example, because the judge rejected all four.

## Terms of the teacher model

Checked on 1 January 2027. The [OpenAI Services Agreement](https://openai.com/policies/services-agreement/) (effective 1 January 2026), clause 3.3(e), does not allow the use of output "to develop artificial intelligence models that compete with OpenAI's products and services", apart from a permitted exception. This data trains a small model that answers questions on one invented company's policies, for a portfolio experiment. The project owner accepted this use as not competing. This is not legal advice.

## Limits

- The teacher may phrase questions more clearly than real customers do.
- Validation questions cover the same facts as the training questions, in other words.
