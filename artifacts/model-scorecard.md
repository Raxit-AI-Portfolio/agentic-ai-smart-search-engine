# Model Gateway Scorecard

Which model should drive the EFSSE agent? Each model ran the same agent through the LiteLLM gateway, with the same prompts and questions. Only `AGENT_MODEL` changed. All scoring is done by code, with no LLM judge. Measured on 31 December 2026.

## Result

| Criterion | Weight | `gemini-2.5-flash-lite` | `gpt-6-luna` |
| :--- | ---: | ---: | ---: |
| Tool accuracy | 35 | 29.2 | **35.0** |
| Cost per correct answer | 25 | 23.4 | **25.0** |
| Latency | 20 | **20.0** | 12.2 |
| Operations fit (judgement) | 10 | **9.0** | 7.0 |
| Context and features (judgement) | 10 | **10.0** | 9.0 |
| **Total** | 100 | **91.5** | 88.2 |

**This is close to a tie.** On the three measured criteria alone, the totals are 72.5 and 72.2 out of 80. Gemini leads overall because of the two judgement scores. The real difference is a trade-off: `gpt-6-luna` is more accurate, and Gemini is faster.

For each measured criterion, the better model gets the full weight and the other gets a share in proportion to its value.

## Measurements

### Planning and tool routing

20 questions, 3 runs each. Only planning runs: the catalog for the role, then the planner, without the guardrail. A question counts as passed (pass^3) only if every check passes in all 3 runs.

| Measure | `gemini-2.5-flash-lite` | `gpt-6-luna` |
| :--- | ---: | ---: |
| Questions passed (pass^3) | 15/20 | **18/20** |
| Runs passed | 48/60 | **54/60** |
| Expected resources chosen | 96.7% | **100%** |
| No unexpected step | 86.7% | **90%** |
| Arguments correct | 86.1% | **100%** |
| Step dependencies correct | 100% | 100% |
| Latency p50 | **2.0 s** | 4.2 s |
| Input / output tokens, all runs | 255,047 / 25,715 | 247,820 / 25,726 |
| Price per 1M tokens, input / output | $0.10 / $0.40 | $0.10 / $0.50 |
| Cost, all runs | **$0.0358** | $0.0376 |
| Cost per passed run | $0.00075 | **$0.00070** |

Both models fail the same two missing-parameter questions in every run. The planner looks for an order when the question gives no order number. This may be caused by the application, not the models, and is logged as an open issue.

`gpt-6-luna` failed only those two questions. Gemini's other failures moved between runs.

### End-to-end answers

10 questions, 3 runs each, through the full agent.

| Measure | `gemini-2.5-flash-lite` | `gpt-6-luna` |
| :--- | ---: | ---: |
| Routing and citation | 100% | 100% |
| Expected facts in the answer | 88.9% | **100%** |
| Role-based access leaks | 0 | 0 |
| Latency p50 / p95 | **7.2 s / 10.5 s** | 11.8 s / 20.4 s |
| Median tokens | 8,801 | 8,596 |

The integration tests reported no failures for either model.

The latency score uses the end-to-end p50.

### Local model

`qwen2.5:3b` through Ollama, on the development laptop (CPU only, about 1.5 GB of free memory). The gateway reached the model, but planning did not finish within the 60 second client timeout, so it is not scored.

| Call | Prompt tokens | Time | Prompt tokens per second |
| :--- | ---: | ---: | ---: |
| Small call, likely the guardrail | 259 | 16 s | about 32 |
| Larger call, likely planning | 1,941 | 1 min 50 s | about 39 |

Time to first token and output tokens per second were not measured. This result describes this laptop, not the model in general.

### Agent baseline before the comparison

The agent was fixed before the models were compared, so that application faults did not count as model quality. Same 10 questions, 3 runs each, `gemini-2.5-flash-lite`, before the gateway was added.

| Measure | Before the fixes | After the fixes |
| :--- | ---: | ---: |
| Routing and citation | 100% | 100% |
| Expected facts in the answer | 80% | **100%** |
| No failure phrase in the answer | 33% | **100%** |
| Role-based access leaks | 0 | 0 |
| Latency p50 / p95 | 7.3 s / 27.4 s | **5.1 s / 8.9 s** |
| Median tokens | 7,869 | 8,721 |

The check for the manager revenue question also became stricter: it now requires the exact amounts. The effect of each fix was not measured separately.

## Judgement scores

| Criterion | `gemini-2.5-flash-lite` | `gpt-6-luna` |
| :--- | :--- | :--- |
| Operations fit | 9: already the default, one key for the project. Google limits 2.5 models to accounts that used them before. | 7: needs a second account, key and prepaid credit. |
| Context and features | 10: about 1M input tokens, structured output and function calling, more input types. | 9: similar context and structured output. On the Chat Completions API, function calling needs `reasoning_effort` set to `none`. |

## Routing rule

- **Default to `gemini-2.5-flash-lite`** for interactive search, where response time matters.
- **Switch to `gpt-6-luna`** when a wrong resource or argument costs more than about 5 extra seconds, for example for reports or manager analysis.
- **Do not use `qwen2.5:3b` on this laptop.** Test it again only on a GPU.

Today the choice applies to the whole application through `AGENT_MODEL`. Choosing a model per request or per agent is not built. Fallbacks and budgets stayed off during the measurements.

## Limits

- The sets are small (20 and 10 questions), so a difference of one question is not significant.
- Latency includes network time from one laptop and will differ elsewhere.
- Costs use list prices and ignore cache discounts. The end-to-end runs record only total tokens, so cost comes from the routing runs.
- `gpt-6-luna` ran with its default reasoning effort. A lower setting may reduce its latency and may change its accuracy. This was not tested.

## Reproduce

Set `AGENT_MODEL` in `.env`, start the stack and the MCP servers, then run:

```powershell
python -m tests.eval.run_routing --runs 3
python -m tests.eval.run_eval --runs 3
```

Result files are in `tests/eval/results/`, named by model.

## Sources

- [Gemini API pricing](https://ai.google.dev/gemini-api/docs/pricing)
- [Gemini 2.5 Flash-Lite](https://ai.google.dev/gemini-api/docs/models/gemini-2.5-flash-lite)
- [OpenAI pricing](https://developers.openai.com/api/docs/pricing)
- [gpt-6-luna](https://developers.openai.com/api/docs/models/gpt-6-luna)
