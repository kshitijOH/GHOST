# GHOST architecture

The static UI and environment reader are implemented. The standalone
`ghost.core.llm_client.GeminiClient` has completed one live text generation
through the Gemini Developer API. The workflow supports an injected Gemini
planner. The [Step 8 live validation](PHASE3.md) exercised Gemini
planning, six verified calculations and a Gemini summary through LangGraph. The [Phase 5 session bridge](PHASE5.md) connects Streamlit to the same workflow for user assignments and a separate offline calculator check.

## Gemini client

Each caller owns a synchronous client. The first valid `generate_text`
call loads settings and opens the SDK client. Later calls reuse it until
`close()`. A new settings load requires a new connection. Optional system
instructions are separate from the prompt. Only completed, non-empty text
is returned. Treat this text as untrusted data.

The SDK gets one attempt per call and a 20-second HTTP timeout. Plain text
has a 256-token output cap. GHOST allows up to three plain-text attempts with one- and two-second
delays for transient failures. Authentication, permissions, daily or
unclear quota errors and unusable responses stop immediately. The standalone connection check sets the attempt budget to one.

Logs record model, attempt, status and cumulative elapsed milliseconds.
`last_stats` holds timing and available token counts for the latest
successful call and resets before each request. Project billing status and
quota availability are external to the client.

## Standalone planner implemented in Step 3

`TaskPlanner` receives a Gemini client and accepts a trusted, caller-approved
catalogue on each call. Planned capabilities are omitted. The objective is
encoded as user data separately from system instructions and policy. The
model can report an unsupported objective, which raises `UnsupportedObjective`.
The live check validated a single Gemini text task. No tool was executed.

`GeminiClient.generate_json` sends `application/json` and a Pydantic-derived
`response_json_schema` with an allowed-name enum and task limit. It makes
one attempt by default with up to 4,096 output tokens. Pydantic checks the returned
JSON including local string constraints. Only invalid proposals can trigger
one fresh generation with validation feedback. Only an explicitly opted-in initial proposal uses the
client's transient retry loop (at most three attempts, one- and two-second
backoff). A single-attempt scope overrides this choice. The repair itself
gets one attempt. Permanent provider errors never trigger schema repair. Logs record status, count, duration and validation category.

The planner maps positive integer IDs to UUIDs. Each dependency must refer
to a distinct earlier task, so forward references and cycles are rejected.
The domain plan rechecks UUID links. Planner output requires capability,
expected output and completion criteria even though older standalone task
records can omit them. `attach_plan` validates pending records and returns
a replacement state. Call it only with a plan from the same objective.

Catalogue entries default to consequential. A consequential capability or
a model approval flag forces approval. Only trusted application code should
classify a capability as safe. Textual instructions grant no permissions.
The registry validates resolved arguments and enforces approval. Callers
remain responsible for authentication and ownership. The planner cannot establish feasibility or
completion from a well-formed response alone.

## Execution state implemented in Step 2

`ghost.core.models` defines Pydantic v2 domain records. The domain
state schema is the Pydantic `AgentState` in `ghost.core.state`. Its
`RetryCounters` TypedDict groups non-negative integer counts for planning,
execution and verification. The executor and graph enforce limits.

- `initialize_state` accepts text or a `UserObjective` with an optional user
  UUID. Each pending execution gets a UUID, UTC timestamps and fresh collections.
  A future authenticated boundary must bind and check ownership.
- The plan owns ordered tasks. Current and completed IDs reference that plan.
  Tool calls reference inputs by UUID. Results link to calls. Artifacts contain
  filenames and sizes, never filesystem paths. Evidence references identify
  records for future verification.
- One approval request and decision can be recorded at a time. Matching
  invocation, input and request IDs are checked. This does not authorise an
  action or establish that referenced content is immutable.
- Use `updated()` for atomic replacements. It refreshes the update time and
  preserves execution identity. Avoid in-place collection edits because they
  bypass assignment checks. `snapshot()` revalidates before JSON export.
  Restore with `AgentState.model_validate_json()`. No checkpointer is connected.
- Dashboard logs accept fixed events, timestamps and optional task IDs.
  Errors use categories. Keep raw exceptions, credentials and provider payloads
  outside state. Pattern checks catch some credential formats only. Treat
  snapshots and validation errors as private and never display them wholesale.

## Sequential execution

Step 5 adds `TaskExecutor` in `ghost.core.executor`. It accepts a fresh
validated AgentState and an attached or separately supplied ExecutionPlan.
ExecutionPlan requires distinct UUIDs and earlier dependencies. A single
ordered pass therefore suffices. A dependency must have succeeded in this
run. Failed and blocked tasks block descendants. Independent work continues
only under the opt-in policy. The executor permits bounded recovery and never replans.

### Inputs and outputs

The planner wire format adds an array of `{name, value}` pairs under
`arguments`. Values can be literal scalars or references such as
`{"task_id": 1, "field": "value"}`. The planner converts integer IDs to
UUIDs and stores a typed dictionary on each task. Older proposals default
to empty arguments. Missing required inputs fail validation. The Step 8 live run exercised the argument and
reference schema. The application enforces the 32-argument limit locally
to keep the nested provider schema smaller.

References can read a named field of a verified direct dependency only.
Registry specifications opt in to sharing specific fields. The calculator
shares `value` and the text adapter shares `text`. The executor preserves
native values and passes resolved arguments to the registry for strict
validation. No nested traversal, interpolation or code evaluation is used.
Only trusted code may register tools. Avoid sensitive literals in plans.
Snapshots include task arguments and must be private. Resolved payloads
and outputs remain in memory outside the state log.

### Approval and continuation

A task flag or registry policy can require approval. The executor prepares
a typed challenge and returns an awaiting-approval summary before dispatch.
The executor retains a private copy of the run. Call
`resume(execution_id, request_id)` on the same instance to request review.
These identifiers locate a single-use proposal. The registry consumes it,
checks execution, task, tool and revalidated arguments, and asks its trusted
reviewer for a matching decision. The reviewer must display the exact call
and authenticate the authorised human. There is no default reviewer.
Missing, denied, stale or mismatched approval prevents the handler from
running. Renewed work needs a new execution after a failed review.
The run deadline includes approval wait time. No durable approval or
cross-process duplicate protection exists.

### Limits and observation

The default policy permits ten tasks, ten invocations and a 120-second
window for starting work. The executor checks deadlines between tasks and
before registry handlers and Gemini attempts. It cannot interrupt synchronous
handlers, callbacks or reviewers. An already started call can finish late.
No automatic retry is permitted for reviewed calls.

Executor API allowance defaults to zero. Supply a per-run
`ExecutionPolicy(max_api_requests=...)`, a shared `RequestBudget` from
`ghost.core.budget`, or both. Both limits apply when supplied together.
To share quota with planning, wrap the planner call in `with budget.scope():`
and pass the same object to `TaskExecutor(registry, budget=budget)`.
The Step 8 script also installs a separate HTTP request hook that charges
an outbound budget before transmission, including unsuccessful attempts.
The synchronous transport has redirects disabled. The two counters must
agree for the live check to pass. Each process gets a fresh budget.
One workflow unit is reserved before a provider handler starts. The first Gemini
attempt uses that reservation and retries consume additional units. Counts
are conservative if a handler fails before sending. Other integrations
must participate in accounting before adding requests.

The optional callback receives immutable task events with IDs, tool, UTC
timestamp, status, elapsed milliseconds and fixed error codes. Durations
are rounded registry times. Non-invocation events report zero. Callback
errors cannot trigger tool retries. The summary includes metadata, actual
outputs, events and task groups. A task completes only after verification.
Persistent recovery remains planned. Retire executor instances after use
to release in-memory execution IDs and outstanding review state.

## LangGraph orchestration

Step 7 uses LangGraph 1.3.3. `GhostWorkflow` compiles a real `StateGraph`
with `InMemorySaver`. The following topology is exported by
`python -m scripts.demo_workflow --mermaid` using `get_graph().draw_mermaid()`.

```mermaid
---
config:
  flowchart:
    curve: linear
---
graph TD;
	__start__([<p>__start__</p>]):::first
	validate_objective(validate_objective)
	plan(plan)
	validate_plan(validate_plan)
	execute_task(execute_task)
	coordinate(coordinate)
	approval(approval)
	resume_task(resume_task)
	failure(failure)
	finalise(finalise)
	__end__([<p>__end__</p>]):::last
	__start__ --> validate_objective;
	approval --> resume_task;
	coordinate -.-> approval;
	coordinate -.-> execute_task;
	coordinate -.-> failure;
	coordinate -.-> finalise;
	execute_task --> coordinate;
	failure --> finalise;
	plan -.-> failure;
	plan -.-> validate_plan;
	resume_task --> coordinate;
	validate_objective -.-> failure;
	validate_objective -.-> plan;
	validate_objective -.-> validate_plan;
	validate_plan -.-> execute_task;
	validate_plan -.-> failure;
	finalise --> __end__;
	classDef default fill:#f2f0ff,line-height:1.2
	classDef first fill-opacity:0
	classDef last fill:#bfb6fc
```

| Node | Responsibility and route |
| --- | --- |
| `validate_objective` | Validate and initialise the objective. Choose planning, supplied-plan validation or failure. |
| `plan` | Send the objective and available catalogue to the injected planner under the shared budget. Stop on errors. |
| `validate_plan` | Validate ordering, task cap, pending status, availability, argument names and permitted direct references before any tool runs. |
| `execute_task` | Start or advance the executor by one task. The registry validates resolved values. |
| `coordinate` | Inspect verified progress. Continue, request approval, stop on limits or failures, or finalise a fully verified plan. |
| `approval` | Call LangGraph `interrupt` with identifiers only. This node contains no tool dispatch. |
| `resume_task` | Ask the same executor to consume a single-use challenge and obtain trusted review. Return to coordination. |
| `failure` | Preserve earlier evidence, categorise incomplete outcomes and record safe pre-execution errors. |
| `finalise` | Return terminal state and a structured result without repeating any work. |

### State and streaming

The graph's typed frame stores a validated AgentState JSON snapshot, route,
source, IDs, iteration count and outcome metadata. Private runtime context
holds the executor, actual tool outputs and shared request counter. Clients,
reviewers and callbacks are excluded from checkpoints. Snapshots can contain
private objectives and plan literals. Outbound LangSmith tracing is disabled
for these runs. The existing installed LangSmith package supplies that
context manager.

`GhostWorkflow.run(objective, plan=..., on_event=...)` accepts an optional
supplied plan. Otherwise inject `TaskPlanner(client)` into the workflow and
set a positive `ExecutionPolicy.max_api_requests`. A supplied plan skips
the planner. Callers must ensure it belongs to the objective and user.
The wrapper consumes genuine `updates` and `custom` streams. Update keys
record the graph path, including `__interrupt__` on pause. The optional
observer receives sanitised task events. Observer errors disable that
observer for the current stream and cannot cause tool replay.

`WorkflowResult.status` is the aggregate outcome. `completed` requires all
tasks to pass their configured checks. `partial` preserves verified tasks
when other work failed or was blocked. Without verified progress the
outcome is `failed`, `inconclusive` or `blocked`. An unresolved approval
takes precedence and returns `awaiting_approval`. Inspect `result.summary`
for individual task outcomes, verification and recovery. Its status remains
the executor's narrower lifecycle status. A validation failure before
execution has no execution summary. An invalid objective has no AgentState.
Text checks never establish factual accuracy.

### Limits, review and checkpoint lifetime

The defaults are ten tasks, ten graph task iterations, ten registry attempts,
two recoveries per task, four per execution and zero provider requests.
Inject `ExecutionPolicy`, `RecoveryPolicy` and `max_iterations` to configure
them. One iteration visits one task, including an executor decision to block
it. Resuming that task spends no additional graph iteration. The recursion
limit is six times the smaller task or iteration cap plus ten, allowing for
interrupt, resume and terminal routing. The graph never retries a task node.
A single `RequestBudget` covers planning, planner repair and provider tools
across all iterations and pauses. The executor deadline starts with its
first task and includes approval waiting. It does not cancel running calls.

Each execution ID names a private checkpoint thread. Pass a stable UUID to
`run` for duplicate protection on that workflow instance. Fresh IDs identify
distinct executions. `resume(execution_id, request_id)` consumes a pending
continuation under a lock and passes `Command(resume=...)` to the graph.
Only the registry's trusted reviewer may approve the exact validated action.
No production reviewer is installed. Pending checkpoints and executor state
must stay in the same process. Terminal checkpoints are deleted. Used IDs
remain in memory on this instance. Restarting loses all protection against
cross-process replay. There is no durable memory or authenticated UI.

### Offline reproduction

```sh
source .venv/bin/activate
python -m scripts.demo_workflow
python -m scripts.demo_workflow --approval
python -m scripts.demo_workflow --mermaid
```

The first command after activation exercises success and expected failure
with supplied calculator plans. The controlled approval demo checks that a
local action remains blocked without a reviewer. Positive review and model
responses are mocked only in offline tests.

## Module boundaries

| Module | Responsibility |
| --- | --- |
| `app.py` | Present objectives, progress, approval requests and downloads. Keep permission checks in the backend. |
| `ghost.config` | Read optional settings. Future adapters should check required values only when used. |
| `ghost.core` | Own LangGraph state, routing, authorisation, execution budgets and termination. |
| `ghost.agents` | Define specialised roles, permitted capabilities and structured decisions. |
| `ghost.tools` | Register operations, validate inputs and results, and generate documents. |
| `ghost.integrations` | Translate provider SDK calls, responses and errors into application data. |
| `ghost.memory` | Persist and retrieve authorised task history, evidence and checkpoints. |
| `ghost.utils` | Share small helpers such as path validation and log redaction. |

Keeping SDK calls behind adapters lets the workflow use stable tool contracts
even when a provider changes. Agents propose actions. Core code decides
whether they may run.

## State and specialised agents

The immutable registry in `ghost/agents/employees.py` validates four unique
profiles with role instructions, permitted tool names and quality criteria.
The workflow selects a profile during objective validation. Explicit IDs
override routing. In automatic mode, local patterns identify research,
analytical and document requests. Zero or multiple matching categories
select the Executive Assistant. No provider call or delegation is involved.

The caller still controls the configured tool registry. The planner receives
only available tools permitted by the selected employee. Role instructions
and quality criteria persist through the existing bounded proposal repair.
Criteria guide planning. The existing verifier determines which results
have sufficient evidence. There is no autonomous replanning loop.

AgentState binds pending tasks to the chosen employee and rejects conflicting
IDs and disallowed capabilities on plan attachment or replacement. The
executor passes the same ID to registry dispatch on each invocation,
including retries and approval continuation. Checkpoints, logs and streamed
events retain the ID. No profile changes approval requirements, dependency
checks, recovery limits or request budgets.

Omitting the employee option preserves legacy execution. Automatic routing
is a convenience for trusted callers, not user authentication. Applications
requiring a particular permission boundary must pin a trusted profile and
restrict the registered tools. Newly registered tool names do not enter
existing employee permissions automatically.

## Registry and human approval

Step 4 adds `ghost.tools.registry.ToolRegistry`. Trusted startup code pairs
each frozen `ToolSpec` with a callable. Discovery filters by category and
availability. Only available entries produce planner capabilities. The
planner smoke script selects the text category. Local configuration checks
do not establish provider access. Rebuild the registry after settings change.

`invoke` validates a dictionary against the registered Pydantic input model,
checks policy, calls the handler synchronously and validates its output.
`invoke_task` also resolves a selected planned capability, checks task status
and dependencies, and preserves additional approval requirements. Neither
method schedules tasks. Callers must authenticate users and own the execution
context. Only trusted application code should have direct registry access.

`calculator` uses four explicit arithmetic operators and rejects invalid or
non-finite operands and results. It has no timer. `gemini_text` accepts
a prompt and optional named numeric inputs. In workflow plans, each
`metric_*` argument must reference a shareable `value` from a verified
direct dependency. The text adapter groups these values into a JSON object
separate from the writing request. Neither string interpolation nor model
arithmetic is required. The injected client uses a
20-second HTTP timeout per attempt. The registry adds no retries, background
workers, overall deadline or cancellation. Provider requests can consume quota.

`Outcome` keeps validated output separate from invocation and result metadata.
`record(state)` appends the linked records to a matching execution. Input and
output references are correlation IDs only. No payload store is connected.
The invocation request timestamp starts the duration, including validation
and review. Result status derives from success and a fixed error code.
Logs contain invocation ID, status, duration and sanitised error category.

External writes must require approval. A trusted synchronous reviewer, if
injected, receives the execution ID, task ID, tool, fresh invocation ID and
exact validated arguments. The invocation ID doubles as a single-use review
request ID. Only a matching, timely affirmative decision returned through
that private callback can pass. The reviewer must authenticate the human
and verify their authority. No production reviewer is installed. Missing or
failed review blocks dispatch. Plans and tool arguments cannot supply consent.

For an email or external edit, show the recipient or record and the exact
proposed changes. Bind approval to the user, task and payload. Resume a
paused run only after rechecking identity, permissions and payload. Require
fresh approval for changes. Scheduled jobs cannot approve themselves.
Keep writes disabled until this path is implemented.

## Verification and recovery

### Evidence and completion

Step 6 adds `ghost.core.verifier.ResultVerifier`. The executor passes the
registry outcome, resolved arguments and earlier outcomes to the verifier.
It checks execution, task and invocation IDs, direct dependencies, shared
fields and the registered schemas. Each passing check points to an actual
output reference. AgentState validates those links for invocation-bound
records. The output itself remains in the in-memory execution summary.

- `passed` allows the task to complete and release its output.
- `failed` records rejected input, invocation failure or invalid evidence.
- `inconclusive` blocks the task when the necessary check is unavailable.
- `not_applicable` marks stages where no output can be assessed, including
  tasks skipped due to a failed dependency.

The calculator handler uses ordinary Python operators. The verifier
independently recomputes with rational arithmetic, matching integer results
exactly and rounding once for floating-point operations. It checks the
original operands and rejects substituted inputs and wrong result types.
The free-form expected output and completion descriptions are guidance.
Trusted code can supply `Task.checks` with required fields, exact expected
values, minimum text length and required top-level JSON fields. A text
pass covers those structural checks only. For metric summaries the verifier
also checks the multiset of supplied numeric values rounded to two decimals.
This checks coverage, not label associations, units or narrative accuracy.
Without explicit checks or referenced metrics, or when semantic review is
required, generated text stays inconclusive.
The `SemanticReviewer` protocol is reserved for future use. There are no
model-based verification calls or factual accuracy guarantees.

### Recovery policy

`ghost.core.recovery.RecoveryPolicy` defaults to two additional attempts
per task and four across one execution. Set `max_per_task` and `max_total`
when injecting the policy via `TaskExecutor(..., recovery=policy)`.
The executor counts all dispatches against the invocation budget, including
input rejections. It checks the deadline and API allowances before retrying.
Each executor dispatch allows one Gemini attempt. Standalone client retries
remain available outside the executor. The configured client attempt ceiling
also bounds the executor's provider attempts. SDK retries stay disabled.

| Failure | Decision |
| --- | --- |
| Connection failure, timeout, temporary service or explicit short rate limit | Retry safe operations with exponential backoff starting at one second, capped at four seconds |
| Invalid calculator operation case | Lowercase only known ASCII operation names and revalidate the entire input |
| Other invalid arguments, incorrect output, missing evidence or unresolved semantics | Record `recovery_required` for future orchestration where appropriate |
| Unknown capability, unavailable service configuration, authentication, permission, exhausted quota or permanent failure | Stop without retry |
| Missing or rejected review, reviewed invocation or external write with uncertain outcome | Block or stop without automatic retry or argument changes |
| Exhausted recovery, invocation, time or API allowance | Stop additional attempts |

The original task remains unchanged. No missing operand is inferred. Any
changed reviewed action needs a new proposal and fresh approval. A failed
prerequisite cannot release its output. Independent work still follows
the configured execution policy. No autonomous replanning runs.

### Observability and scope

`AgentState.execution_events` retains the same structured records delivered
to the callback. Each includes the task and execution IDs, registered tool,
timestamp, duration, task status, verification status, failure category,
safe reason, recovery number and decision. A retry event records the failed
attempt and the next scheduled recovery number. The terminal event reports
the final outcome. The state also keeps per-task recovery counts, an
aggregate execution retry count and each attempt's verification record.
The summary retains the last outcome per task. Full tool payloads remain
private. No credentials or raw exceptions belong in events.

Run `python -m scripts.demo_verification` to observe genuine local arithmetic,
invalid division and dependency blocking. The transient-failure demonstration
is isolated to `test_offline_transient_fault_injection` in the offline tests.

## Persistence and deployment

Scope Supabase records to authenticated owners and task IDs. Enforce row-level
access policies and check ownership again on reads, resumes and downloads.
Store minimal history and sanitised checkpoints. Treat local outputs and
logs as temporary. Use private durable storage for artifacts that must
survive a restart.

Plan for a public Streamlit Community Cloud entry point with restricted
operations behind authentication. Enforce per-user limits and total free-tier
budgets before provider calls. Keep private integrations inaccessible to
anonymous visitors. GitHub Actions will run Pytest and later scheduled jobs
using managed secrets. Verify Python 3.12 compatibility and free-tier limits
before release. Deployment requires explicit user approval.

## Standalone Tavily client

`ghost/core/tavily_client.py` reads the optional masked key at search time.
The client accepts 1–400 trimmed characters and 1–5 results (default 5).
The official SDK uses basic depth with automatic parameters, generated
answers, raw content and images disabled. A Requests session disables
redirects, charges the request budget at send time and checks for missing
results before the SDK supplies defaults. The 15-second timeout applies
to connection and read inactivity, not total elapsed time.

Each client defaults to ten attempts across searches. Pass an explicit
`outbound_budget=RequestBudget(n)` to share a cap. An active request scope
also applies. Each search defaults to two total attempts (configurable
from one to three). Only timeouts, connection failures and selected
temporary HTTP errors receive exponential backoff. Authentication, access,
quota and rate errors terminate immediately. Budget exhaustion raises
`LimitReached`. Invalid inputs raise Pydantic validation errors. Provider
failures use local `SearchError.code` values, including `empty` for zero
hits and `malformed` for missing or invalid results.

Pydantic validates the entire result list before returning it. HTTP(S)
URLs retain their original spelling. No link is fetched or trusted, and
snippets are never interpreted as instructions. The standalone client is also used by the opt-in research tool below.

## Cited research through the existing graph

The caller injects Tavily alongside Gemini. Both must be configured for the
planner to see the read-only `web_research` capability. Each task accepts
one public query. The executor allows this composite provider two requests
per dispatch within the workflow budget. Other tools retain their single
request default. Tavily defers retries to the executor inside a scope.
Gemini uses one structured generation. Terminal provider errors stop
recovery. A transient retry may repeat the search within the remaining
provider and workflow limits.

The handler removes duplicate host/path pairs and duplicate snippets,
filters obvious instructions and link-bearing lines, and checks query
term overlap. Gemini sees untrusted excerpts and IDs, with no tool access.
It selects answer spans and quotations. Source URLs come only from the
search client. The report validator checks citation membership, exact
spans, relevance and agreement. Two distinct hosts with matching positive
answers are required. Disagreement or insufficient evidence leaves the
task inconclusive and prevents dependent execution. Revalidation also
binds the report to the task query. Only dedicated Excel, Word and PDF research inputs may receive a verified whole report. State records references and checks. The full report stays
in the in-memory execution summary.

These are heuristic snippet checks. Matching sites may copy each other.
The selector may miss dissenting evidence. Synonyms, indirect negation,
short queries and complex claims can defeat lexical checks. Scores describe
search relevance only. No full pages are fetched or independently audited.
Treat even validated quotes, titles and links as untrusted when displaying.

## Local Excel writer

The registry opts into `excel` with `excel=True`. The normal planner,
dependency checks, executor and result verifier handle the task. The registry
supplies the task UUID separately from model arguments. `ExcelRequest` accepts
a safe filename ending in .xlsx, a list of sheets and an optional summary
sheet. Each table has a name, headers and rectangular rows. Planner literals
encode tables as JSON strings within the existing 4,000-character argument
limit. Direct trusted callers can pass structured tables.

Only a calculator's `value` can populate the Calculation dependency. Only
a corroborated `web_research` result referenced as `report` can populate
the research dependency. Its cited title, original HTTP(S) link, answer and
quotation become a Sources table. Other text is never made clickable.
Treat all external links as untrusted. No link is opened during verification.

Cells containing strings are explicitly stored as strings. Trusted code can
supply `authorised_formulas`, a frozen set of exact (sheet, cell, expression)
tuples. Structured SUM, AVERAGE, MIN and MAX expressions can only target
preceding numeric rows in one column on the same sheet. Formula expressions
are compared on reopen. No calculation engine runs.

Limits include eight ordinary sheets, ten total, 2,000 data rows per sheet,
40 columns, 20,000 data cells, one million serialised table characters and
5 MB of XLSX bytes. A private task directory and exclusive file creation
under outputs prevent replacement. Directory descriptors reject symlinks.
Reopening checks sheet order, dimensions, headers, all values, formulas and
hyperlinks. Floating-point values allow a relative rounding tolerance of
1e-15. Verified metadata flows into AgentState and final artifact IDs.
Local storage has no durable hosting or authenticated download interface.

## Word and PDF reports

With `documents=True`, the registry exposes `word` (.docx) and `pdf` (.pdf).
Each task takes a filename and content object, encoded as a JSON string
within the existing planner's 4,000-character argument limit. For example,

```json
{"title":"Test report","sections":[{"heading":"Inputs","tables":[{"headers":["Example","Value"],"rows":[["A",12500],["B",18750]]}]}]}
```

Optional subtitle, executive_summary, conclusions and recommendations
surround sections containing paragraphs, bullets, numbered items, tables
and explicit page breaks. Limits include 30 sections, 6 columns, 500 rows
per table, 1,000 total rows, 100,000 serialised content characters and
5 MB per artifact. PDF output is limited to 100 pages. Unsupported glyphs
can fail PDF text verification with the standard fonts.

The optional `value` and `research` arguments accept verified direct
calculator and research dependencies respectively. Cited answers, exact
quotes, source IDs, clickable titles, assessment and limitations come
from the research report. Inconclusive research blocks dependent exports.
The renderer escapes text and builds links only from validated source URLs.
No source is fetched. Treat links as untrusted when opening a report.

The shared writer creates private task directories and exclusive files
under outputs, rejects symlinks and removes files that fail readback.
python-docx checks paragraphs, headings, styles, page breaks, tables,
headers, footers and link targets. pypdf checks readability, page numbering,
ordered whitespace-normalised text and URI annotations. Word pagination
depends on the viewing application. The checks establish structural and
content fidelity, without assessing visual layout or factual accuracy.
Metadata travels in AgentState and the final result references artifact IDs.

## Integrated acceptance boundary

The Step 6 live run reached research verification. A successful invocation
with an inconclusive evidence assessment produces a blocked task. Under
the default stop policy the independent calculator also stops, and exports
cannot consume unverified inputs. This run demonstrated that boundary.
It did not verify successful live export. Only the in-memory summary carries
the detailed research assessment. The acceptance script now prints the
category and counts before checking for completion.


Step 6E retained those checks. The acceptance script permits two initial
planning attempts to leave capacity for extraction and explicit selection.
It checks the generated plan against both remaining outbound budgets before
dispatch, disables schema repair and executor retries, and verifies that
all exports reference the same report and sum. Both workflows share
transport counters capped at four Gemini and two Tavily requests. See
[Step 6E](PHASE4.md#step-6e--integrated-acceptance-passed) for measured usage.
