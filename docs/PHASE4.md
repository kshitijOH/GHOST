# Day 1, Phase 4 development tracker

## Step 1B — Standalone Tavily search completed

- Reused optional `TAVILY_API_KEY` and the existing locked SDK 0.8.5.
  [Setup and usage](../README.md#standalone-tavily-search) and
  [limits](ARCHITECTURE.md#standalone-tavily-client) are documented.
- Offline suite passed 314 tests, including 31 new transport and validation
  cases. Dependency checks passed.
- One live basic request for “Python 3.12 official documentation pathlib
  examples” returned five validated hits, including docs.python.org.
  Retries were disabled. Only hostnames and scores were displayed.
- Search results are unverified leads. Source retrieval, fact checking,
  research orchestration and tool registration remain outside this step.

## Step 2 — Research implemented, corrected live verdict pending verification

One real workflow asked for Australia's capital with two web citations.
The Gemini planner chose `web_research` without a supplied plan. Five snippets
were retained. Four cited answers named Canberra. Two Gemini requests and
one Tavily request were used, within caps of four and two respectively.

- [S1 Unacademy](https://unacademy.com/content/question-answer/gk/what-is-the-capital-of-australia)
- [S2 Inside Australia Travel](https://www.insideaustraliatravel.com/faqs/australia-capital-city)
- [S4 Cassie the Hag](https://cassiethehag.com/is-sydney-the-capital-of-australia)
- [S5 Flagdex](https://flagdex.net/capital/australia)

The live workflow returned **inconclusive**. The verifier incorrectly read
“Canberra, not Sydney or Melbourne” as a negative claim about Canberra.
After narrowing the rule, an offline replay of the four quoted sentences
with test metadata returned corroborated. Direct denials still conflict.
No second live run was made. The complete suite passed 334 tests (314 before
Step 2), and pip check passed. See [usage](../README.md#phase-4-step-2--cited-web-research)
and [assessment limits](ARCHITECTURE.md#cited-research-through-the-existing-graph).

## Step 3 — Local Excel generation completed

The supplied offline plan ran through LangGraph, calculator and Excel with
zero provider calls. The real sample was saved locally at
`outputs/105a41b4a05d418cb45f08c5f4754e0a/GHOST_test_data.xlsx` (6,616 bytes).
Reopening confirmed Overview, Test amounts and Calculation. Test amounts
contained 12,500 and 18,750 with an authorised SUM expression. The calculator
independently produced 31,250. No Excel recalculation was performed.
The 334-test baseline grew to 356 passing tests. Pip check passed.
Research links and planner selection were tested using offline fixtures.
Run `.venv/bin/python -m scripts.demo_excel` to generate a fresh sample.

### Pending Phase 4 integrated testing

Confirm the corrected Step 2 research verdict live. Test live planner
selection and research-to-Excel export together within an authorised budget.
Step 3 made no Gemini or Tavily requests.

## Step 4 — Local Word and PDF generation completed

One supplied LangGraph plan ran the calculator and two document tasks
using the same labelled test input. Both files passed readback with the
actual result 31,250 from 12,500 + 18,750.

| Local sample | Bytes | Readback |
| --- | ---: | --- |
| `outputs/11e86ffd8a2c45ca8b2ae96165777b5d/GHOST_test_data.docx` | 38,441 | Six section headings, table, lists, page break and calculated value |
| `outputs/8427b2bebafa4eab85049327bffdb336/GHOST_test_data.pdf` | 3,316 | Two numbered pages and matching text |

Run `.venv/bin/python -m scripts.demo_documents` for fresh files. No
visual rendering was inspected. The suite grew from 356 to 381 passing
tests. pip check passed. No Gemini or Tavily requests were made.
The integrated checkpoint still needs the corrected live research verdict,
live research-to-Excel and live research-to-document validation.

## Step 5 — Employee specialisation completed offline

Four profiles use the shared workflow, planner, executor and verifier.
Explicit IDs and deterministic automatic routing are available. The
Executive Assistant handles ambiguous or cross-functional objectives.
See [employee usage and permissions](../README.md#phase-4-step-5--specialised-employees).

The full suite grew from 381 to 400 passing tests. Dependency checks passed.
Run `.venv/bin/python -m pytest -q tests/test_employees.py` for 19 focused
cases. The offline workflow recovered an uppercase calculator operation and
doubled the verified sum to 62,500 under the Data Analyst. Controlled tests
covered planner repair, permission failures, budget exhaustion and approval
resumption. No live Gemini or Tavily requests were made.

The integrated checkpoint still needs genuine employee routing and planner
selection, confirmation of the corrected research verdict and live export
of retrieved evidence to Excel, Word and PDF. Step 6 has not started.

## Step 6 — Integrated checkpoint blocked

Run `023e7276-faa6-4f0a-94e8-08b02c6ad122` used the configured free-tier
clients, automatic routing and genuine Gemini planning. The objective
combined the Step 2 Australia capital question with a sum and three cited
exports. The Executive Assistant planned web research, calculator, Excel,
Word and PDF. Each export had two dependencies.

Tavily search and Gemini extraction ran. Research verification returned
`inconclusive` with reason `semantic_review`. The original check stopped
before recording the detailed category, quotes or URLs. Whether the evidence
was conflicting or insufficient is unknown. The independent calculation
was blocked by policy and all three exports by dependency. No artifacts
were created. The explicit employee run was not reached.

Consumed 2 of 4 Gemini attempts and 1 of 2 Tavily attempts. No retry,
plan repair or additional live launch was made. The script now reports
assessment category and counts even on failure. Each new invocation of
`scripts.check_phase4` would start a fresh budget and contact both providers.

Offline tests passed (400), including permissions, approval continuation,
recovery caps, request budgets and the retained Step 2 excerpts. These
checks do not resolve the outstanding live verdict, explicit employee
execution or cited Excel, Word and PDF validation. No checkpoint was made.

## Step 6A — Research verification diagnosis

Step 6 retained no query, snippets, findings or detailed verdict for
`023e7276-faa6-4f0a-94e8-08b02c6ad122`. The planner's default checks did
not request semantic review. A valid non-corroborated report triggered
`semantic_review`. The acceptance check exited before reporting why.
Recovery was disabled. The original evidence quality and any false
negative cannot be established from that record.

Two controlled offline runs with the original objective and five-task
shape reproduced the same reasons (semantic review, policy, three
dependencies) for a single cited host and for conflicting answers.
The live check now flushes a reason code, counts and cited IDs before
checking completion. It omits raw snippets and queries from this diagnostic.
Thresholds, citation matching, recovery and permissions remain unchanged.

One fresh diagnostic used the Step 6 objective and Executive Assistant
routing. Gemini proposed two searches plus calculation and three exports.
Only the first generated research task ran through LangGraph, execution
`f8b07ac4-1ec4-459c-b58c-a2b893822d6e`. Query `capital city of Australia official`
retained five snippets. S1 (simcorner.com) and S3 (ccgit.crown.edu) both
contained quoted spans naming Canberra. The report passed the existing
corroboration check. The query does not establish official source status.
Neither quote exercised the trailing contrast from Step 2. The earlier
contrast case passed offline. Two Gemini and one Tavily requests were used
without retries. No exports, second search or full integration run occurred.

30 research tests and 410 total tests passed. Dependency checks passed.
A separately authorised integrated rerun can proceed with the diagnostic
enabled. Live exports, explicit employee validation and the checkpoint
remain pending. Multiple searches warrant checking which report each
export consumed, since each artifact accepts a single report.

## Step 6B record and Step 6C offline diagnosis

Step 6B execution `efd2d458-7991-4db5-921e-b465fb0ef3a0` selected the
Executive Assistant. T1 corroborated Canberra across four cited hosts,
including the previously problematic contrast. T2 failed with
`execution_failed`. T3 (calculator) stopped under policy. Excel, Word
and PDF each declared T1, T2 and T3 as prerequisites but read only T1's
report and T3's value. No export ran. Three Gemini and two Tavily
attempts were counted. The record contains no T2 query, extraction payload
or exception. The reason for failure cannot be reconstructed. T1 met the
stated two-site requirement. No separate evidence requirement for T2
was apparent, but identical searches cannot be inferred.

Step 6C preserves mandatory edges. The planner requests reuse across
formats and distinguishes evidence requirements from source counts.
Only independent, unreviewed proposals with identical query, description,
expected output and criteria are merged, with references redirected to
the retained task. Distinct searches remain separate. Malformed model
selections now return `invalid_extraction`, and invalid evidence returns
`invalid_evidence`. Neither diagnostic proves the cause of the historical
failure.

By default independent work still stops on failure. Trusted callers may
supply `ExecutionPolicy(supplement=ResearchSupplement(...))` for a specific
objective, required and optional queries, minimum cited hosts and set of
export tools. Only timeout, temporary failure or empty output on that
supplement can allow remaining independent local exports. Each must
reference the verified primary report and have every prerequisite verified.
The run stays partial. No model-supplied label relaxes an edge. This
exception would not bypass the original Step 6B dependencies.

Offline results: 158 focused tests and 426 total passed. Pip check passed.
Mock providers and real temporary exports exercised reuse, optional and
essential failures, provenance and evidence rejection. Step 6C consumed
zero live requests. The next authorised integrated run must still confirm
actual plan efficiency, shared provenance and all three exports. Explicit
live employee selection also remains pending.

## Step 6D — Temporary provider failure

Run `74ca1782-affc-4a0c-9e92-5fed437c07c7` stopped before planning
completed. Gemini returned HTTP 503. One Gemini attempt, no Tavily calls.
Structured generation and the script each limited requests to one.

## Step 6E — Integrated acceptance passed

Using the same public objective in `scripts/check_phase4.py`, automatic
routing selected the Executive Assistant. Gemini generated five tasks.
Run `c10be340-61fa-45d2-bb42-242f5bb0abe6` completed all five with passed
verification. T1 retained five snippets and matched four positive answer
spans for Canberra, including the contrast with Sydney and Melbourne.
T2 calculated 12,500 + 18,750 = 31,250. Excel, Word and PDF each depended
on T1 and T2 and consumed those same outputs. S1, S2, S4 and S5 correspond
to the four sources linked in Step 2. Their quotations matched the retrieved
snippets. Agreement does not prove factual accuracy or editorial independence.

| Ignored local file | Bytes | Readback |
| --- | ---: | --- |
| `outputs/d57fde74a9d64b5c8af90e4426d770bb/australia_capital_check.xlsx` | 6,737 | Calculation and Sources sheets, numeric sum, four hyperlinks and quotations, no formulas |
| `outputs/4436350ff8d24afaa8f413ea14044cf2/australia_capital_check.docx` | 38,393 | Title, calculation, limitations, quotations and links |
| `outputs/7cb7572ace0e46a3ae23176c2e2231b9/australia_capital_check.pdf` | 3,344 | One readable page, matching title, result, caveat, quotations and links |

The workbook uses the filename for identification and has no embedded title
property. Layout was not visually inspected. Explicit Data Analyst run
`cfda8c9a-9223-4601-8baa-08b4100ca6df` planned one calculator task and
verified 37 × 12 = 444. Combined usage was 3/4 Gemini and 1/2 Tavily.
No retry was needed live. Offline fault injection verified 503 recovery,
persistent failure, budget exhaustion, permanent failures and single-attempt
scopes. The full suite passed 438 tests, up from 426, and pip check passed.
Failure propagation and approval gates were tested offline.
