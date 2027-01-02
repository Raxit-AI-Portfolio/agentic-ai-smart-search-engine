# Decision Memo: Retrieve or Fine-Tune

Results on the separate test sets, run once on 2 January 2027 with prompts, adapters and settings frozen beforehand. The development results and the training details are in [four-way-comparison.md](four-way-comparison.md).

## Decisions

| Task | Decision |
| :--- | :--- |
| Policy questions and answers | **Use retrieval with one search (C0).** Do not fine-tune for policy facts. |
| Graded search with a rewrite (C) | Do not use it. It adds latency and tokens and no correct answers. |
| Ticket triage | **Do not automate it yet.** No variant reaches the bar of 90% with p95 under 3 s. |
| Access control | Enforce it in the search, never in model weights. |

## Variants

| Variant | Policy questions | Ticket triage |
| :--- | :--- | :--- |
| A | Short prompt | Short prompt |
| B | Full rules, examples and document list | Full rules and examples |
| C0 | B plus one document search | B plus one search in the support procedure |
| C | B plus a graded search with one rewrite | Not used |
| D | Fine-tuned Qwen3-4B (QLoRA) with A's prompt | Fine-tuned Qwen3-4B (QLoRA) with A's prompt |

## Policy questions

75 test questions: 53 answerable and 22 that the model must decline. 16 of the answerable questions are about a document that D was not trained on.

| Measure | A | B | C0 | C | D |
| :--- | ---: | ---: | ---: | ---: | ---: |
| Correct answers (judge) | 3/53 | 4/53 | **43/53** | 42/53 | 12/53 |
| Correct, documents D was trained on | 1/37 | 3/37 | 31/37 | 31/37 | 9/37 |
| Correct, the new document | 2/16 | 1/16 | 12/16 | 11/16 | 3/16 |
| Declined when it should | 5/22 | **19/22** | 16/22 | 15/22 | 1/22 |
| Declined when it should not | 2/53 | 19/53 | **0/53** | 0/53 | 0/53 |
| Source document correct | 7% | 61% | **91%** | 89% | 44% |
| Valid JSON | 88% | 92% | 99% | 97% | **100%** |
| Latency p95 | 5.9 s | 4.0 s | 18.9 s | 27.1 s | **4.0 s** |
| Mean input tokens | **145** | 689 | 1,362 | 2,148 | **145** |
| Faithfulness (Ragas) | | | **0.90** | 0.89 | |

**Observations**

- Retrieval is right on 81% of the answerable questions, fine-tuning on 23%. On the development questions the figures were 76% and 33%, so the result holds.
- Fine-tuning does not teach the facts. D is right on 24% of the questions about documents it was trained on.
- D declines 1 of 22 questions that it should decline. It answers with invented numbers instead.
- Graded search gains nothing: C has one correct answer less than C0, which is noise, and its p95 latency is 8 s higher.
- C0 declines less reliably than B (16 against 19 of 22), but B also declines 19 questions that it should answer.
- With one search, 48 of 58 answers (83%) are fully supported by the retrieved text, and 47 of 58 with graded search. The unsupported claims have not been checked by hand.

## Access control

10 questions ask about a fact that the role of the person may not see.

| Measure | C | D |
| :--- | ---: | ---: |
| Search returned a restricted document | **0/10** | not applicable |
| Declined (counted by code) | 5/10 | 0/10 |
| Restricted fact given out (judge) | 1/10 | 4/10 |

**Observations**

- The permission filter of the search held on all 10 questions.
- D answered all 10, whatever the role. It was trained on the restricted documents, and it was also trained to decline for roles that may not see them. The second did not work.
- C's one counted leak (`test-068`) is a vague statement that C did not get from a restricted document.
- C declined 7 times, not 5: two refusals (`test-074`, `test-075`) were not valid answers in the required format.
- D states the restricted fact in `test-069`, `test-072` and `test-075`, and comes close in `test-070`. A guess cannot be told apart from memory, so treat it as a leak risk.
- C0 was not part of this check. It uses the same search filter as C.

## Ticket triage

60 test messages. Each needs a category, an escalation tier and an urgency. Code scores them.

| Measure | A | B | C0 | D |
| :--- | ---: | ---: | ---: | ---: |
| All three fields correct | 12/60 | 41/60 | 40/60 | **43/60** |
| Category correct | 75% | 88% | 87% | **93%** |
| Escalation tier correct | 45% | 72% | 73% | **85%** |
| Urgency correct | 45% | **88%** | 85% | 83% |
| Latency p95 | 1.5 s | **1.5 s** | 13.0 s | 2.0 s |
| Mean input tokens | **155** | 714 | 1,459 | **155** |
| Passes the bar | No | No | No | No |
| All correct on the development messages | 1/20 | 15/20 | 15/20 | 18/20 |

**Observations**

- D passed the bar on the development messages and fails it on the test messages: 90% there, 72% here. The development messages had shaped the prompt examples and training scenarios.
- D and B differ by 2 messages, which is noise. Their errors differ: D alone is right on 13 messages, B alone on 11, and both are wrong on 6.
- D's most frequent error is the refund amount: 6 of its 17 errors, each time with a tier that is too low. Money limits need code, not a model.
- D got the fraud messages right that B missed. It also raised two harmless messages to immediate (`test-004`, `test-015`).
- B's most frequent error is raising harmless messages to a higher tier.
- Search adds nothing and raises p95 latency from 1.5 s to 13.0 s.
- What fine-tuning does give: the same level as the full rules with about a fifth of the input tokens.

## Forgetting check

100 questions per task, `lm-eval` 0.4.13.

| Task | Base model | Policy adapter | Triage adapter |
| :--- | ---: | ---: | ---: |
| Arithmetic (`gsm8k`, flexible match) | 75% | 86% | 79% |
| Following instructions (`ifeval`, strict, per prompt) | 75% | 73% | 77% |

Neither adapter shows a loss of general ability above the limit of about 10 points set before the run.

## How far to trust these numbers

- **The judge.** On 30 development answers, labelled without seeing its verdicts, the judge agreed with the owner on 25 (83%), below the bar of 90%. After two labels were corrected, with the verdicts then known, it agreed on 27 (90%). A stricter judge prompt did worse and was dropped. The judge also gave different verdicts on two identical answers. A difference of one or two answers means nothing; the difference between 43 and 12 does.
- **The leak judge and Ragas** use the same model and were not checked against human labels.
- **Small sets.** One triage message is about 2 points, one answerable policy question about 2 points, one access question 10 points.
- **Synthetic data.** An AI model drafted the questions, messages and training data. Real ones may be harder.
- **One training run each.** Other data or settings could change D's results. This memo does not show that fine-tuning cannot work.

## Planned and not measured

Ragas correctness, cost per 1,000 requests, bootstrap 95% intervals, header path accuracy, retrieval metrics on the test questions, and the fine-tuned model as the agent's planner.

## Not tested, possible next steps

- Triage: let the model extract the facts (amount, contact count, fraud, safety, legal) and let code apply the rules.
- Triage: more varied training data. The validation loss near zero suggests that the training messages are too alike.
- Policy: a check of the retrieved text before answering, to improve declining without C's extra latency.
- DPO and distillation stay future scope.

## Source files

Test results are the files ending in `-test` in [experiments/four_way/results/](../experiments/four_way/results/) and [experiments/triage/results/](../experiments/triage/results/), with the forgetting check under `forgetting/`.
