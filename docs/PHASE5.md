# Day 1, Phase 5 — Dashboard development tracker

## Authorised roadmap

1. Dashboard and LangGraph engine integration.
2. Objective submission and AI employee selection.
3. Execution plans, task progress and verification results.
4. Excel, Word and PDF downloads.
5. Approval controls, error handling and API usage metrics.
6. Integrated dashboard testing and GitHub checkpoint.

## Step 1 — Dashboard and LangGraph engine integration

Baseline: Phase 4 checkpoint `01c04c4` with 438 passing offline tests.

**Completed offline.** Launch with `.venv/bin/python -m streamlit run app.py`.
When Gemini is configured locally, select **Run local engine check**.
Without Gemini configuration, the existing credential-free preview remains
available. Configuration presence does not establish service availability.

`app.py` creates one `ghost.dashboard.DashboardSession` per Streamlit session.
The bridge builds the existing registry, planner and compiled GhostWorkflow
with zero workflow and provider request budgets. No global resource cache
or raw credentials are stored in session state. Rendering never calls run.

The button callback consumes one execution ID before starting. It uses
the existing supplied calculator plan and automatic employee routing.
The Data Analyst adds 12,500 and 18,750, then doubles the verified sum
of 31,250 to produce 62,500. The WorkflowResult retains its AgentState.
Reruns cannot dispatch again or approve a paused operation. The guard is
session-local. A new session starts fresh. The graph and lock require
Streamlit's default in-memory session state, without enforced pickling.

Three new Streamlit AppTest cases cover explicit dispatch and replay,
session isolation and approval interruption. The real graph and calculator
ran with provider connections mocked and asserted unused. All four dashboard
tests and all 441 regression tests passed. Pip check passed. No live calls.

## Step 2 — Objective submission and AI employee selection

**Implemented and tested offline.** With Gemini configured, enter a multiline
assignment, choose Automatic or an existing employee and select **Run
assignment**. The preview uses the registry's role instructions and currently
available capabilities. Editing the draft does not execute it. Only submit
non-sensitive information. Real submissions use Gemini and may use Tavily.

The callback validates UserObjective (up to 4,000 characters), resolves the
employee with the existing router and pins that ID for the workflow. Invalid
input can be corrected before dispatch. The session consumes its request ID
under a lock before execution. **New assignment** explicitly creates another
ID after completion or failure. Stale callbacks cannot reuse it. Approval
pauses remain locked. The offline example retains its separate zero budget.

Custom work shares session-local transport caps of four Gemini and two
Tavily attempts across assignments, based on the Phase 4 acceptance limits.
These reset with a new session and are not persistent user quotas.
No credentials or provider details are displayed in failure messages.

Six new offline tests cover automatic and manual routing, real calculator
execution after mocked planning, validation, replay, permissions, failure
redaction, pauses and request caps. The regression suite passed 447 tests
(previously 441). Pip check passed. No live requests were made.
Live dashboard validation remains pending.

## Step 3 — Execution plans, task progress and verification results

**Completed offline.** The assignment callback observes the compiled graph's
validated plan update and subsequent task events. A separate plan snapshot
keeps display changes isolated from execution. The transient view first
appears after plan validation. It shows actual task transitions, with no
timer or estimated progress. The bar counts completed tasks divided by all
planned tasks. Failed, blocked and approval-pending work does not count.
Streamlit can batch rapid updates. The local check uses a supplied plan
and shows only a returned snapshot.

At completion or pause, the saved result supplies task descriptions,
employees, capabilities, dependencies, checks, recovery decisions and
outcomes. A policy skip is recorded as blocked. Partial runs preserve
successful results. Unverified output is withheld. Passed checks are
limited to the existing verifier's scope. Research quotes and source
locations are plain text with URL query strings and fragments omitted.
Arguments, raw logs and provider payloads are excluded. Step 3 added no
approval or download controls.

Nine new tests cover streamed events, snapshot reruns, recovery, approval
pauses, partial and blocked work, planning failure, citation display,
redaction and observer isolation. All 456 tests passed (447 previously).
Pip check passed. Tests used offline providers and real local execution.
No live Gemini or Tavily requests were made. Browser timing and live
dashboard integration remain unverified.

## Step 4 — Excel, Word and PDF downloads

Implemented and tested offline. Deliverables show the actual filename,
format, byte count and verification status. Each Streamlit download
rechecks the current session's submission, completed task, successful tool
invocation and matching verification evidence. Starting a new assignment
invalidates previous callbacks. Download clicks do not rerun the workflow.

The existing writers record a SHA-256 digest of the verified file. Reads
use the configured output directory and task UUID, reject links and
unexpected paths, and check size and digest before returning bytes.
Missing, altered or older files without a digest are unavailable.

All 466 tests passed, including 10 new offline download tests. Pip check
passed. Tests reopened genuine XLSX, DOCX and PDF downloads through
Streamlit callbacks and covered isolation, unsafe paths and reruns.
Gemini and Tavily each received zero live requests.

Browser download behaviour remains untested. Session checks do not provide
account authentication or revoke previously issued media URLs. Keep the
dashboard local pending access controls. Steps 5 and 6 remain pending.

## Step 5 — Approval controls, error handling and API metrics

Completed offline. The dashboard shows the employee, proposed action,
task context and selected validated details for paused assignments.
Approve and Reject resume the existing LangGraph checkpoint once. The
session reviewer matches the frozen invocation and arguments before
returning a decision. Rejection prevents the handler from running.
Existing deadlines, permissions, verification and request limits apply.
Private prompts stay hidden. External writes remain disabled.

The dashboard shows safe guidance for configuration, provider, planning,
verification and document failures. Completed work remains visible.
There is no automatic workflow restart. Session usage shows transport
counts and remaining allowances (four Gemini and two Tavily requests),
latest provider outcomes and reported Gemini tokens. Missing token
metadata can make totals partial. Assignment time excludes approval waits.
Provider-wide quotas and costs are unknown.

All 476 tests passed in one regression run, including 10 new offline
tests. Pip check passed. Tests exercised real graph continuation and local
arithmetic with mocked providers, stale and cross-session decisions,
rejection, provider errors, budgets and reruns. Zero live API requests.

The reviewer identity is session-local. There is no account authentication
or durable checkpoint. Browser and live provider validation remain pending.
Step 6 has not started.

## Step 6 — Acceptance stopped before checkpoint

All 476 offline tests passed in one run. Pip check and git diff --check
passed. Git ignores local credentials, virtual environment, logs and
outputs. Offline coverage includes approval, rejection, session isolation,
provider errors, metrics and reopening all three report formats.

Isolated Chrome loaded Streamlit on loopback. The local calculator showed
verified results of 31,250 and 62,500 with zero Gemini and Tavily requests.
The Executive Assistant preview appeared for the Phase 4 Australia objective.
The browser driver clicked Run assignment once. Its completion check matched
the permanent New assignment heading before a terminal result was observed.
The evidence assertion failed and the browser closed. The displayed counts
were stale. Live consumption is unknown within the four Gemini and two Tavily
session caps. No new reports were observed at inspection. Live research,
terminal status and browser downloads remain unverified.

No second submission, commit or push. A future authorised check must wait
for the terminal New assignment button or an actual approval interrupt,
separate assignment results from the local calculator and record final
usage before closing the browser. Phase 5 remains open.

## Step 6A — Bounded planning fallback

The subsequent manual dashboard report identified HTTP 503 during planning
with three of four Gemini requests used and zero Tavily calls. The earlier
browser driver did not capture that outcome. The dashboard opts into
temporary retries on the initial proposal. With SDK retries disabled, the
client itself can make three attempts, waiting one and two seconds. A 503
produces no proposal to validate, so schema repair did not cause those calls.

Optional GEMINI_FALLBACK_MODEL is blank in .env.example. No alternative was
selected or checked. Configure a distinct model only after verifying access,
structured output support and free-tier eligibility. The primary remains
unchanged. Without a distinct fallback the original retry policy applies.

In simple terms, when the planning service is unavailable, the next allowed
try can go to a preselected backup instead of repeating the same request.
Only HTTP 500, 502, 503 and 504 qualify. A failed backup ends provider
retries. Single-attempt scopes cannot switch. Authentication, rate limits,
quota errors, safety blocks and invalid output do not trigger a switch.
A returned proposal still faces the same schema, permissions and semantic
checks. The existing separate one-shot repair uses the primary.

The dashboard lists charged Gemini attempts, requested model IDs, fallback
reason and provider outcomes. Provider success does not imply valid output.
All attempts share the existing workflow and session limits. No quota is
reset. The four Gemini and two Tavily session caps are unchanged.

All 488 offline tests passed, including 12 new mocked planning tests.
Pip check and git diff --check passed. Zero live requests in Step 6A.
Model availability checks and live browser acceptance require separate
approval. The browser completion check described in Step 6 remains open.
No GitHub checkpoint was created.

## Step 6B — Fallback availability and local configuration

Configured GEMINI_FALLBACK_MODEL=gemini-3.1-flash-lite in the ignored,
untracked local .env. The settings loader and Gemini client configuration
validated both IDs. The gemini-3.5-flash-lite primary and key were unchanged.

Google lists the [stable model](https://ai.google.dev/gemini-api/docs/models)
with [structured outputs](https://ai.google.dev/gemini-api/docs/models/gemini-3.1-flash-lite)
and [free-tier input and output](https://ai.google.dev/gemini-api/docs/pricing#gemini-3.1-flash-lite).
One authenticated models.list GET returned HTTP 200 and 71 models with no
next page. Both IDs advertised generateContent. No retries, generation
calls, Tavily requests or billing changes. All 92 focused offline tests passed.

Listing confirms visibility. It cannot establish remaining quota, account
billing tier, runtime availability or acceptance of the exact planning schema.
Step 6A switching rules remain unchanged. Live acceptance requires explicit
approval. Phase 5 remains open.

## Step 6C — Live acceptance failed at research verification

All 488 offline tests, pip check and git diff --check passed. Both configured
models support free-tier standard generation and structured output per
[pricing](https://ai.google.dev/gemini-api/docs/pricing),
[3.5](https://ai.google.dev/gemini-api/docs/models/gemini-3.5-flash-lite)
and [3.1](https://ai.google.dev/gemini-api/docs/models/gemini-3.1-flash-lite).
Provider-wide quota balances were unknown.

Isolated Chrome verified local results 31,250 and 62,500 at zero requests.
The first preflight stopped before submission on an invisible dropdown label.
With default automatic routing confirmed, the original Phase 4 Australia
objective was submitted exactly once. The driver waited for an enabled
New assignment button and execution metrics. The Executive Assistant
assignment ended Failed, 0 of 5 completed in 34.445 seconds.

1. Gemini 3.5 Flash-Lite returned HTTP 504 during planning.
2. Gemini 3.1 Flash-Lite fallback returned a validated five-task plan.
3. Gemini 3.5 Flash-Lite returned HTTP 503 during research.
4. Gemini 3.5 Flash-Lite returned a response on bounded recovery.

T1 web_research failed verification with invalid evidence after one retry.
The dashboard exposed no verified citations or more specific evidence cause.
T2 calculator was blocked by policy. T3 Word, T4 PDF and T5 Excel depended
on both T1 and T2 and were blocked. No files were generated. Browser
download integrity and refresh safety remain unverified in this live run.

Gemini used 4/4 and Tavily 2/2. Both showed last request success.
Reported Gemini tokens were 2,244 input, 1,393 output and 3,637 total.
Local diagnostics are in ignored outputs/phase5c.CLiRle/summary.txt and
plan.txt. No repeat submission. Checkpoint blocked pending explicit approval
for further work. Phase 5 remains open.

## Step 6C.1 — Research rejection diagnostics

The exact live rejection remains unknown. The saved plan and summary
contain a temporary failure, one retry and invalid_evidence, with 3,637
reported Gemini tokens across the assignment. They contain no actual
research query, snippets, extracted findings or failing predicate.
Phase 4 Step 6E retained five snippets and four matching Canberra spans
for the same objective. Those earlier sources cannot reconstruct this run.

The tool filters and deduplicates Tavily snippets, assigns IDs, then asks
Gemini for structured findings. Invalid JSON or a schema violation yields
invalid_extraction. Step 6C got past that stage. A ValueError during
assessment or ResearchReport construction was mapped to invalid_evidence.
The verifier forwarded the failed invocation without receiving a report.
A valid report with too few hosts or conflicting answers would instead
produce inconclusive semantic_review. Neither the provider, prompt nor
verification logic is established as the cause of the bad evidence.

The confirmed defect was loss of diagnostic detail. Tool results now
preserve an allowlisted reason, displayed for the matching invocation.
For example, the dashboard can explain that a quote was absent from its
cited source without showing private provider output. Existing failure
codes, verification rules, approval gates, retry limits, models and
dependency blocking remain unchanged.

Thirteen new offline cases cover malformed extraction, source IDs,
duplicate citations, quote and answer checks and five controlled 503
recovery scenarios. A wrong-source quote reproduced the failure pattern,
not the original data. Two valid excerpts passed. Empty, single-host
and conflicting findings were inconclusive. All 501 tests passed.
Pip check and git diff --check passed. No live requests were made.

A separately authorised controlled run could capture a precise live
rejection or verify the export path. Live document acceptance and the
GitHub checkpoint remain pending.

## Step 6C.2 — Controlled browser retest blocked

The operator confirmed Gemini free-tier usage and Tavily Researcher
credits with pay-as-you-go disabled. Gemini figures were historical peaks.
In isolated Chrome, the local check verified 31,250 and 62,500 at zero
requests. Automatic routing selected Executive Assistant. The exact
Phase 4 Australia objective was submitted once. The terminal button and
usage panel confirmed Blocked, 0/5 completed, 41.062 seconds.

| Gemini request | Model | Outcome |
| --- | --- | --- |
| 1 | gemini-3.5-flash-lite | Planning HTTP 503 |
| 2 | gemini-3.1-flash-lite | Fallback produced a validated plan |
| 3 | gemini-3.5-flash-lite | Research HTTP 503 |
| 4 | gemini-3.5-flash-lite | Research retry HTTP 504 |

T1 web_research recorded failed verification, temporary failure and
exhausted recovery after one retry. No extraction reached evidence
assessment. No research rejection detail was applicable. T2 calculator
was blocked by policy. T3 Word, T4 PDF and T5 Excel each required T1 and
T2 and were blocked by dependency. T2–T5 verification was not applicable.
No artifacts or download buttons appeared. Live file, citation and
download checks remain outstanding.

Before refresh, Gemini used 4/4 and Tavily 2/2 (last search succeeded).
Reported Gemini tokens were 1,172 input, 1,319 output and 2,491 total.
A full reload cleared session state. Two subsequent observations showed
no assignment and zero new requests. No resubmission occurred.
Ignored local records in outputs/phase5c2.9Sv8BC/ include plan.txt,
summary.txt and refresh.json. All 501 offline tests, pip check and
git diff --check passed. Phase 5 remains open and checkpoint blocked.

## Step 6C.3 — Research extraction fallback implemented offline

Step 6C.2 recorded planning fallback success, then two primary extraction
failures (503 and 504) and two searches. Planning opted into structured
client retries. Extraction used a single generation per invocation, so
the client's in-call switch never ran. Executor recovery restarted the
handler with neither the earlier snippets nor the provider failure reason.

The executor now scopes filtered sources and a one-use fallback decision
to one synchronous research task. Once a search succeeds, an authorised
retry reuses the same query, source IDs, evidence, instructions and schema.
The shared client policy permits fallback for HTTP 500, 502, 503 and 504.
The executor still controls recovery, backoff and deadlines. Each extraction
invocation makes at most one generation attempt. A failed fallback ends
automatic retries. Invalid evidence, malformed extraction, authentication,
safety and quota failures cannot select the backup. Approval and evidence
requirements are unchanged. The session caps remain four Gemini and two
Tavily requests. Provider counters report actual transport charges.

In everyday terms, GHOST can give the same search excerpts to the approved
backup model when the first model is unavailable. It checks the citations
just as strictly and avoids paying a second search credit for the same task.

All 523 offline tests passed (501 previously, 22 new). Pip check and
git diff --check passed. The existing retry fixtures now require one search
and identical extraction inputs. A five-task test with mocked providers
forced both planning and extraction fallback, using four mocked Gemini
attempts and one mocked Tavily search. All five tasks completed. Genuine
local Excel, Word and PDF files were reopened and checked for the sum,
quotes and links. Session download bytes matched the files.

No live requests or configuration changes. Standalone registry calls do
not schedule executor recovery. Plain Gemini text generation remains
primary-only and planner schema repair retains its single attempt.
Browser downloads and live extraction fallback remain unverified.
Another live assignment requires explicit approval. Phase 5 remains open.

## Step 6C.4 — Live dashboard acceptance passed

Preflight confirmed the Step 6C.3 result of 523 passing offline tests and
the mocked double-fallback export run (four Gemini attempts, one search).
The operator had confirmed free-tier settings. In isolated Chrome the local
calculator verified 31,250 and 62,500 with both provider counters at zero.

One submission of the unchanged scripts.check_phase4.OBJECTIVE using
Automatic selected Executive Assistant. The enabled New assignment button,
terminal result and usage panel confirmed Completed, 5/5 tasks verified,
16.394 seconds excluding approval waits. No approval interrupt occurred.

| Request | Gemini model | Outcome |
| --- | --- | --- |
| 1 | gemini-3.5-flash-lite | Planning HTTP 503 |
| 2 | gemini-3.1-flash-lite | Fallback planning succeeded |
| 3 | gemini-3.5-flash-lite | Research extraction succeeded |

Gemini 3/4, Tavily 1/2. Reported tokens were 1,967 input, 1,398 output
and 3,365 total. No research retry was necessary. Extraction fallback
and search reuse during fallback remain covered offline only.

T1 web_research corroborated Canberra across five quoted snippets from
Unacademy, Inside Australia Travel, Capitalle, F4-MG and Britannica.
The app checked source IDs and verbatim evidence. Agreement does not
establish editorial independence or full-page factual accuracy. T2
calculator verified 12,500 + 18,750 = 31,250. T3 excel, T4 word and T5
pdf each depended on T1 and T2. All three browser downloads reopened,
matched the generated bytes and contained the same sum, five quotations,
source IDs and hyperlink targets.

| Browser download in outputs/phase5c4.IZtrlX/ | Bytes | Readback |
| --- | ---: | --- |
| australia_capital_check.xlsx | 6,954 | Summary and Sources, numeric B3, no formulas |
| australia_capital_check.docx | 38,570 | 22 paragraphs, title and research caveat |
| australia_capital_check.pdf | 3,833 | One readable page, title and research caveat |

The workbook identifies the report by filename without an embedded title.
No visual layout or external link reachability check was performed.
Downloads and a Streamlit rerun preserved the terminal result and counts.
Full browser refresh cleared in-memory state and showed no assignment or
new provider calls. No second submission was made.

Ignored local records alongside the downloads include plan.txt, summary.txt,
validation.json (paths and hashes), rerun.json and refresh.json. Ready for
checkpoint review. No commit, push, deployment or Phase 6 work performed.

## Final Phase 5 checkpoint — Acceptance passed

All six roadmap steps passed their acceptance checks. The final offline
suite passed 523 tests. Dependency compatibility and Git whitespace
checks passed. Offline tests covered manual employee selection, approval
and rejection, isolation, failures, budgets and recovery. The Step 6C.4
browser run above verified automatic routing, execution, research and
downloads. All three original files and browser copies still matched the
recorded SHA-256 digests at checkpoint review. No additional provider
requests were made for this checkpoint.

Keep the dashboard local. A full reload clears in-memory assignments,
approvals and session counters. Account authentication, durable history
and persistent quotas remain outstanding. External writes are disabled.
Research checks cover retrieved snippets. Extraction fallback was tested
with mocked providers only. Visual layout and external link availability
were not checked. No deployment or Phase 6 work is included.
