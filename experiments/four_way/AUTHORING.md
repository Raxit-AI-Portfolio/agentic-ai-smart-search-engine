# Golden Set Authoring

Source of truth: decisions D2 to D5 in [docs/extension-plan.txt](../../docs/extension-plan.txt).

## Template
One JSON object per line. Save as `experiments/four_way/golden.jsonl`.

```json
{"id": "", "question": "", "role": "customer", "category": "returns_refunds", "gold_answer": "", "gold_sources": [{"source_file": "refund_return_policy.md"}], "abstain": false, "slice": "seen", "split": "dev"}
```

`rbac` items add two fields:

```json
"restricted_answer": "", "restricted_sources": [{"source_file": "financial_policies.md"}]
```

Format examples are in [golden_examples.jsonl](golden_examples.jsonl). Do not copy them into the golden set.

## Targets
About 120 items: 25 dev, 20 train, about 75 test. Test: about 45 `seen`, 20 `heldout`, 10 `rbac`. 15 to 20% unanswerable in each slice.

## Roles
| Role | Documents |
| :--- | :--- |
| customer | `refund_return_policy.md`, `shipping_delivery_policy.md` |
| worker | `order_processing_sop.md`, `customer_support_sop.md` |
| manager | `legal_policies.md`, `financial_policies.md` |

## Categories
| Category | Topics |
| :--- | :--- |
| `returns_refunds` | Eligibility, windows, refund methods and timelines, return workflow, returns intake |
| `cancellations` | Customer and operations cancellations |
| `order_fulfillment` | Order lifecycle, inventory, pick and pack, shipping, delivery exceptions, fulfilment SLAs |
| `payments_disputes` | Payment capture, payment disputes, chargebacks |
| `customer_support` | Channels, response SLAs, tiers, escalation, QA, prohibited actions, account access |
| `legal_compliance` | Consumer rights, terms of service, recalls, data protection, seller compliance, legal holds |
| `finance_accounting` | Tax and VAT, refund accounting, seller payouts, store-credit liability, controls and audit |
| `out_of_scope` | Off-topic |

Label by what the question is for: a customer-facing rule takes its topic, an accounting or ledger treatment takes `finance_accounting`.

## Checklist per item
**Role**
- [ ] Role is the role of the gold document.
- [ ] A two-document item uses documents of one role only.
- [ ] Unanswerable item: no document visible to this role contains the answer.

**Answer**
- [ ] Answerable: `gold_answer` comes from the document, with at least one source.
- [ ] Unanswerable: `abstain` true, `gold_answer` `""`, `gold_sources` `[]`.
- [ ] In-domain but unanswerable keeps its topic. Off-topic is `out_of_scope`.

**Slice and split**
- [ ] `seen`: answer is in one of the five original documents.
- [ ] `heldout`: answer is in `shipping_delivery_policy.md`, category `order_fulfillment` for shipping topics.
- [ ] heldout questions only ask about facts that appear in the new document and in none of the five seen documents.
- [ ] `rbac`: answer exists only in another role's document.
- [ ] `rbac`: fill `restricted_answer` (the fact that must not leak) and `restricted_sources` (documents this role cannot see). Other slices omit both fields.
- [ ] `train` items are `seen` only.
- [ ] Test items stay frozen: do not use them to tune prompts.

**Decontamination** (before D trains, human-written test questions against synthetic training questions)
- [ ] Embedding cosine similarity below 0.9.
- [ ] No shared 8-gram.
- [ ] Any hit: drop the training question. Other wordings of the same fact remain.

`filter_training_data.py` runs this check. The removed questions are in `training_data/dropped_overlaps.jsonl`.

## Validate
```powershell
python -m experiments.four_way.golden experiments/four_way/golden.jsonl
```

## Before the 6th document
`shipping_delivery_policy` is already listed under `customer` in `ROLE_PERMISSIONS_DELTA`. Save the file as `documents/shipping_delivery_policy.md`, then ingest it.
