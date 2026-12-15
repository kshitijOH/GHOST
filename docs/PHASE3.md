# Phase 3 validation record

On 16 December 2026 (India time), Step 8 completed the core engine checkpoint
on Python 3.12.16 with LangGraph 1.3.3 and google-genai 3.9.0. The [compiled
graph](ARCHITECTURE.md#langgraph-orchestration) ran with the configured
Gemini Developer API model `gemini-3.5-flash-lite`.

## Live objective and outcome

> A business sells 120 products at INR 850 each. The cost of each product is INR 540, and fixed operating expenses are INR 12,000. Calculate total revenue, total expenses, net profit and net profit margin. Prepare a concise business performance summary.

No plan or expected answers were supplied. Gemini selected the tools and
dependencies. The graph validated the objective and plan, visited
`execute_task` and `coordinate` seven times, and finalised as `completed`.
Execution ID was `28d6ceeb-c282-422b-82dd-c9b0eeaca0d5`. All tasks were
pending at creation. None required approval. Each emitted a running event
followed by a completed event with a passed check and zero recovery attempts.

The table uses short task numbers for the generated UUIDs. Event times are
UTC on 15 December 2026. The run occurred after midnight in India.

| Task | Actual operation | Dependencies | Output | Running → completed (UTC) |
| --- | --- | --- | --- | --- |
| 1 | Revenue, 120 × 850 | None | 102000 | 21:39:53.893144 → 21:39:53.894584 |
| 2 | Variable cost, 120 × 540 | None | 64800 | 21:39:53.897427 → 21:39:53.898590 |
| 3 | Expenses, T2 + 12000 | 2 | 76800 | 21:39:53.901596 → 21:39:53.902528 |
| 4 | Profit, T1 − T3 | 1, 3 | 25200 | 21:39:53.905247 → 21:39:53.906123 |
| 5 | Scaled profit, T4 × 100 | 4 | 2520000 | 21:39:53.908762 → 21:39:53.909662 |
| 6 | Margin percentage, T5 ÷ T1 | 1, 5 | 24.705882352941178 | 21:39:53.912258 → 21:39:53.913087 |
| 7 | Summarise the four requested metrics | 1, 3, 4, 6 | Text below | 21:39:53.915884 → 21:39:58.159013 |

Tasks 1–6 used the registered local `calculator`. Task 7 used `gemini_text`
with four named references to verified calculator outputs. Its actual reply
was as follows.

> The business performance summary is as follows: total revenue is 102000.00 INR, total expenses are 76800.00 INR, resulting in a net profit of 25200.00 INR and a net profit margin percentage of 24.71%.

## Independent checks

After the live run, a separate Python calculation used contribution per
product to compute profit. It matched all monetary amounts exactly. The
exact percentage is 420/17. The calculator returned the nearest Python float.
The four displayed numbers, labels and units in this specific reply were
also checked against the independent results. The automated text verifier
checks numeric coverage only. It does not establish general factual accuracy.

```python
from fractions import Fraction

revenue = 120 * 850
expenses = 120 * 540 + 12000
profit = 120 * (850 - 540) - 12000
margin_percent = Fraction(100 * profit, revenue)
print(revenue, expenses, profit, margin_percent, round(float(margin_percent), 2))
```

## Request accounting

The successful invocation took 11.222 seconds including workflow setup.
Its two outbound generations were planning and summary writing. Three
earlier launches stopped during planning after one attempt each. Their
durations were 0.753, 2.128 and 1.997 seconds. The first returned a generic
provider error with no retained cause. The second was transient and the third
reported HTTP 503. The workflow never reached a tool in those launches.
Five of eight authorised requests were used across Step 8. Each subsequent
launch reduced the transport and workflow ceilings by the attempts already
spent. No billing change or model switch was made.

The text tool previously accepted one prompt and could not bind several
numeric references. Step 8 added named metric references and numeric coverage
checks. The provider schema was simplified while retaining local validation.
Failure diagnostics now preserve sanitised categories without provider bodies.

## Reproduction and boundaries

From the repository root after [setup](../README.md#local-setup), the following
commands run offline. The checkpoint passed 283 tests, up from 272. The
dependency check found no broken requirements. The local demo exercises
successful arithmetic, rejection of division by zero and dependency blocking.
The approval demo uses a harmless calculator without a reviewer. Positive
review, provider failures and transient fault injection are controlled tests.

```sh
source .venv/bin/activate
python -m pytest -q
python -m pip check
python -m scripts.demo_workflow
python -m scripts.demo_workflow --approval
python -m scripts.demo_workflow --mermaid
```

For a separate live run, first verify [Google's free-tier eligibility](https://ai.google.dev/gemini-api/docs/pricing#gemini-3.5-flash-lite)
and the project's available quota. Use only an unbilled project and the
configured model. The following command matches the successful launch's
five-request ceiling. It consumes quota and starts a fresh counter. Model
output and service availability can vary.

```sh
python -m scripts.test_business_workflow --max-requests 5
```

Phase 3 is complete for the local core engine. Checkpoints, outstanding
reviews and duplicate protection are process-local. There is no durable
recovery, authenticated review UI, connected execution dashboard, deployment,
web research, document generation or private external integration.
