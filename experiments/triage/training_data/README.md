# Dataset card: ticket triage training data for variant D

Synthetic customer messages for eKart, an invented company. They train the QLoRA adapter of variant D on the ticket triage task.

| File | Content |
|---|---|
| `raw_messages.jsonl` | Teacher output before filtering |
| `verdicts.jsonl` | The judge's label per raw message |
| `reviewed_accepted.jsonl` | Messages that the judge rejected and the review accepted |
| `dropped_overlaps.jsonl` | Messages removed because they are too close to a dev or test message |
| `train.jsonl`, `validation.jsonl` | Final files, read by `experiments/finetuning/train_adapter.py` |

## How it is made

1. **Scenarios:** code decides the topic, the escalation rules and the refund amount of each message, and computes its label (`label_rules.py`).
2. **Teacher:** `gpt-6-luna` writes one message per scenario. It does not see the dev or test messages.
3. **Judge:** `gemini-3.5-flash-lite`, a different model family, labels each message from the full rules without seeing the label from the code. Messages with all three fields equal are kept.
4. **Review of rejected messages:** an AI coding assistant (Claude) read every message that the judge rejected. A message is kept when its text shows the scenario and the label of the code is right. The judge's verdicts are not changed.
5. **Overlap check:** messages with an embedding cosine of 0.9 or more, or 8 equal words in a row, compared with a dev or test message are dropped.
6. **Split:** 50 validation examples, the rest for training, with a fixed seed.

## Counts

| Stage | Messages |
|---|---|
| Written by the teacher | 718 |
| Accepted by the judge | 649 |
| Rejected by the judge | 69 |
| Of those, accepted by the review | 62 |
| Accepted in total | 711 |
| Dropped for overlap | 1 |
| Dropped as repeats | 0 |
| Training | 660 |
| Validation | 50 |

Seven messages stay rejected:

| Scenario | Reason |
|---|---|
| `lawyer_friend-008`, `office_manager-012` | The text describes a product safety problem that the scenario does not have. |
| `legal_safety-008` | The text shows no legal threat and no safety problem. |
| `legal_billing-003` | The text shows no legal threat. |
| `billing-035`, `office_manager-011`, `order-019` | Two topics have equal weight, so the category is unclear. |

Most judge errors were in the category: the judge took the topic of the message where a legal threat or a request for a manager decides the category. It also read some mentions of a lawyer friend or relative as a legal threat.

## Terms of the teacher model

The same teacher and the same limits as for the [policy Q&A data](../../four_way/training_data/README.md). This is not legal advice.

## Limits

- The teacher may write more clearly than real customers do.
- The judge filter can remove hard cases more often than easy ones. The review puts back the cases that it removed wrongly.
- The review was not done by a person, and it did not cover the messages that the judge accepted.
