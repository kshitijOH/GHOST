# GHOST v1.1 Premium UI/UX Edition

GHOST is an autonomous digital employee. This release brings a redesigned
assignment composer, employee profiles, execution views, private downloads
and quota meters into one dark workspace.

Manual desktop visual review passed. Mobile and hosted visual acceptance
remain pending.

[Invite-only deployment guide](docs/DEPLOYMENT.md) · Use `cloud.py` for Community Cloud and `app.py` locally.

GHOST can propose a plan and sequentially run validated tasks through
registered tools. It verifies calculator results, checks explicit output
requirements and limits recovery to safe, bounded actions.

[GHOST v1.2 availability monitoring](docs/MAINTENANCE.md) is prepared for owner review. Hosted activation is pending.

## Problem and objectives

Preparing a research brief can involve searching several sources, checking
claims, compiling a spreadsheet and drafting a report. Each handoff gives
errors a chance to spread. GHOST aims to keep evidence attached to each
step, recover from routine failures and let the user control external actions.

## Development status

Day 1, Phase 3 is complete. In Step 8, the compiled LangGraph workflow
ran a live Gemini-generated plan with six calculator operations and one
Gemini summary. The Phase 3 suite passed 283 tests. The [Phase 5 dashboard](docs/PHASE5.md)
supports multiline assignments and automatic or manual employee selection
when Gemini configuration is present. **Run assignment** may use provider
quota. **Run local engine check** remains offline.
The dashboard shows the validated plan, completed-task count, verification
outcomes and cited findings when available. Verified Excel, Word and PDF files can be downloaded
from the current assignment. Saved private copies are available through
owner-scoped assignment history.

Day 1, Phase 4, Step 1B is complete. The standalone Tavily client returned
five results from one live basic search. All 314 offline tests passed.
See the [development tracker](docs/PHASE4.md).

## Phase 4, Step 6E — Integrated acceptance passed

The automatically selected Executive Assistant reused one cited research
report and one calculator result across local XLSX, DOCX and PDF exports.
All three files passed readback. A separate live Data Analyst calculation
passed. The cycle used three Gemini and one Tavily request. The offline
suite passed 438 tests. See the [acceptance record](docs/PHASE4.md#step-6e--integrated-acceptance-passed).

Run `.venv/bin/python -m pytest -q` offline. A new invocation of
`.venv/bin/python -m scripts.check_phase4` contacts both providers and
uses fresh limits of four Gemini and two Tavily attempts. Check account
eligibility and quota before starting. Local artifacts are ignored by Git.

## Phase 4, Step 5 — Specialised employees

Pass an employee ID to `GhostWorkflow.run` or use `employee_id="auto"`.
The available tools are the intersection of the profile below and the
configured registry. Workflow calls without this option retain the existing
caller-selected catalogue.

| Employee | ID | Permitted tools |
| --- | --- | --- |
| Research Analyst | `research_analyst` | web_research |
| Data Analyst | `data_analyst` | calculator, excel, gemini_text |
| Document Specialist | `document_specialist` | word, pdf, gemini_text |
| Executive Assistant | `executive_assistant` | All six listed tools |

This example exercises automatic routing with a supplied offline plan.

```python
from ghost.core.workflow import GhostWorkflow
from ghost.tools.builtin import build_registry
from scripts.demo_executor import calculator_plan

workflow = GhostWorkflow(build_registry())
result = workflow.run("Calculate and double the sum", employee_id="auto",
                      plan=calculator_plan())
assert result.state.employee_id == "data_analyst"
assert result.status == "completed"
```

One matching role selects that specialist. Ambiguous or cross-functional
requests go to the Executive Assistant. Selection uses local rules and
consumes no provider requests. Use an explicit ID to pin permissions.
The complete offline suite passed 400 tests. Step 6E subsequently verified both selection modes live.

## Phase 4, Step 4 — Word and PDF reports

Use `build_registry(documents=True)` for the local `word` and `pdf` tools.
The same validated content can drive both. A report may include a calculator
result or citations from verified research when those dependencies are available.
See the [document architecture](docs/ARCHITECTURE.md#word-and-pdf-reports).

```sh
.venv/bin/python -m scripts.demo_documents
.venv/bin/python -m pytest -q tests/test_documents.py
```

The demo uses labelled test data, a supplied plan and the real calculator.
It prints private task-relative paths under `outputs/`. Both artifacts are
reopened and checked. The offline suite passed 381 tests. Step 6E verified live exports.

## Phase 4, Step 3 — Excel workbooks

Enable local XLSX creation with `build_registry(excel=True)`. To include
research, use `build_registry(client, search=search, excel=True)`.
The planner can select `excel` for supplied tables and verified direct
dependencies. Each workbook is reopened and checked before reporting success.

Run the offline demonstration and tests from the project root.

```sh
.venv/bin/python -m scripts.demo_excel
.venv/bin/python -m pytest -q tests/test_excel.py
```

The demo uses a supplied plan and labelled test data. It writes a new
`outputs/<task-id>/GHOST_test_data.xlsx` and prints its relative path.
Only the demo's exact total formula is authorised. Excel must recalculate
it when opened. The Calculation sheet contains the independently computed
number. The complete offline suite passed 356 tests.

## Phase 4, Step 2 — Cited web research

Pass `build_registry(client, search=search)` to `GhostWorkflow` with
`TaskPlanner(client)`, where `client` is a configured GeminiClient and
`search` a TavilySearchClient. The planner can choose `web_research` for
a public factual question. Read the report in the workflow summary's
task output. Match each finding's source ID to its title and original URL.
Use only public inputs. Snippets are sent to Gemini for extraction.

- Offline checks run with `.venv/bin/python -m pytest -q tests/test_research.py`.
- `.venv/bin/python -m scripts.test_research_workflow` starts a **new live**
  run with up to two Tavily and four Gemini attempts.
- The first run retrieved four cited answers but ended inconclusive.
  The corrected assessment passed offline. All 334 tests passed.
  See the [validation record](docs/PHASE4.md) for limitations.

## Standalone Tavily search

Set `TAVILY_API_KEY` in the ignored project `.env` or process environment.
Only search needs this credential. Use public, non-sensitive queries.

```python
from ghost.core.tavily_client import TavilySearchClient

client = TavilySearchClient()
results = client.search("Python pathlib documentation", max_results=3)
```

Each result has a title, original URL, snippet and optional score. Treat all
fields as untrusted. A search hit alone cannot establish factual accuracy.
Run `.venv/bin/python -m pytest -q tests/test_tavily_client.py` offline.
Running `.venv/bin/python -m scripts.test_tavily_connection` separately
uses one live search attempt and may consume free-tier credit.

## Live business workflow

The [Phase 3 validation record](docs/PHASE3.md) includes the actual plan,
execution events, independent calculations and generated summary. The live
run had no supplied plan or expected answers. It reported INR 102,000 revenue,
INR 76,800 expenses, INR 25,200 net profit and a 24.71% margin.

After [local setup](#local-setup), check the free-tier configuration below.
The following optional command sends a public example to Google and uses
quota. The command limits this invocation to two outbound attempts, enough
for one plan and one summary if no repair is needed.

```sh
source .venv/bin/activate
python -m scripts.test_business_workflow --max-requests 2
```

Plans, responses, quota and service availability can change. Each launch
starts a new counter. Count failed requests and reduce the remaining allowance
before any repeat. The script prints the plan, outputs, events, elapsed time
and outbound attempts. Check results independently before relying on them.

## Offline LangGraph demonstration

From the GHOST repository root, run the following commands. They use local
arithmetic and supplied plans. No Gemini credentials or network access are
needed.

```sh
source .venv/bin/activate
python -m scripts.demo_workflow
python -m scripts.demo_workflow --approval
python -m scripts.demo_workflow --mermaid
python -m pytest -q
python -m pip check
```

The main demo prints streamed task events and structured summaries. It
verifies 31,250 and 62,500 in order, then rejects division by zero in a
separate execution and blocks the dependent task. The controlled approval
demo pauses a local calculator task and confirms that resuming without a
trusted reviewer leaves it blocked. The Mermaid option prints the compiled
topology locally. No external rendering service is used.

For local application code, construct `GhostWorkflow(build_registry())` from
`ghost.core.workflow` and pass `run(objective, plan=plan, on_event=callback)`.
For planning from text, omit the plan and inject a configured `TaskPlanner`
and an explicit positive API allowance. A supplied plan bypasses generation
and is labelled `supplied`. The offline suite uses controlled provider responses.
Step 8 exercised the full live path separately.

Use the same workflow instance to resume a pending request. Resume IDs
identify a checkpoint and cannot authorise an action. All checkpoints are
in memory. See [LangGraph orchestration](docs/ARCHITECTURE.md#langgraph-orchestration)
for routing, limits and the difference between workflow and task status.

## Local task execution

Run the two-task demonstration from the repository root with the virtual
environment active. It needs no credentials and makes no API requests.

```sh
python -m scripts.demo_executor
```

The first calculator task adds 12,500 and 18,750. The second takes the first
task's numeric `value` via `OutputRef` and doubles it. The verified outputs
were 31,250 and 62,500. The script prints task events and the run summary.

For application code, inject a registry into `TaskExecutor` from
`ghost.core.executor`. Call `execute(state, plan)` or `execute(state)` with
a plan already attached. Only fresh pending executions can start. Keep the
same executor instance for duplicate protection and approval continuation.
Use `on_event` for progress and keep task payloads out of dashboard logs.

Defaults allow ten tasks, ten registry calls and 120 seconds to start work.
No provider calls are allowed by the executor without an explicit request
budget. A running handler may finish after the deadline. Failures stop new
work by default. Set `ExecutionPolicy(continue_independent=True)` to continue
unrelated tasks. Approval pauses the entire run. No human review service
is installed. See the [execution rules](docs/ARCHITECTURE.md#sequential-execution)
for the review boundary, reference format and budget accounting.

## Verification and bounded recovery

Run the rejection demonstration locally with the same environment.

```sh
python -m scripts.demo_verification
```

The verified sum is 31,250. The registry rejects division by zero, and the
dependent multiplication stays blocked. The execution reports `failed`.
The demonstration exits successfully only when those safeguards work.
Neither calculator demonstration calls a provider.

`ExecutionSummary.executed` lists successful tool returns. Only
`verified` tasks can feed later tasks. Inspect `unverified`, `inconclusive`,
`recovered`, `recovery_required`, `failed`, `blocked` and `pending_approvals`
to understand what happened. The state retains verification records,
recovery counts, tool metadata and sanitised events.

Use `Task.checks` for explicit requirements such as
`OutputChecks(required_json_fields=("title", "sections"))`. Checking text
structure cannot establish factual accuracy. Summaries based on verified
calculator references are checked for the presence of the supplied figures
at display precision. Plain generated text without
machine-checkable requirements is inconclusive and blocks dependent work.
Calculator verification recomputes the operation from the validated inputs.

Recovery defaults to two additional attempts per task and four across a run.
Temporary failures can retry within existing budgets. The only input repair
normalises calculator operation case, for example `ADD` to `add`. Reviewed
calls and external writes are never automatically retried.

Run the explicitly controlled offline recovery test using the following command.

```sh
python -m pytest -q tests/test_verification.py::test_offline_transient_fault_injection
```

The test injects one connection error and then uses the local calculator.
It does not contact a service.

## Tool registry

The local calculator runs without credentials or a network connection.

```python
from uuid import uuid4
from ghost.tools.builtin import build_registry

registry = build_registry()
outcome = registry.invoke(
    "calculator", {"operation": "add", "left": 12500, "right": 18750},
    execution_id=uuid4(), task_id=uuid4(),
)
assert outcome.result.success and outcome.output.value == 31250
```

Use `build_registry(client)` with a caller-owned Gemini client to include
text generation. Local configuration determines availability at construction.
Discovery makes no network calls and cannot check remote quotas or access.
Invoking `gemini_text` sends the prompt to Google and uses API quota.
Only send approved, non-sensitive text. Close the client when finished.

Use `registry.discover()` for metadata and `registry.catalogue()` for the
planner. The registry runs individual calls synchronously. External writes
remain disabled. The dashboard supports one-time approval or rejection of paused assignments.

## Task planning

Pass a configured `GeminiClient` to `TaskPlanner` in `ghost.core.planner`.
Call `create_plan(objective, registry.catalogue())` with a trusted registry.
Only implemented capabilities are offered. The default
limit is ten tasks. Use `attach_plan(state, plan)` to return a new pending
state containing the validated plan. These calls never execute tasks.
Planning uses Gemini quota and can make one additional request to repair
invalid output. Set `repair=False` to disable schema repair.
Provider retries default to off for structured requests. Opt in with
`TaskPlanner(client, retry_temporary=True)` for the initial proposal only.

After checking the free-tier settings below, run the optional live check
with `python -m scripts.test_planner`. It uses only Gemini text generation
and disables retries and repair. On 16 December 2026 the business use case
objective produced one pending text task with no dependencies or approval
requirement. The single request used 390 tokens. Multi-task dependencies
were also tested in the Step 8 live workflow.

## Execution state

Create and restore an in-memory snapshot offline with Python 3.12.

```python
from ghost.core.state import AgentState, initialize_state

state = initialize_state("Prepare a research brief")
assert state.status == "pending"
restored = AgentState.model_validate_json(state.snapshot())
assert restored == state
```

Use `state.updated(...)` to validate related changes together. Keep objectives
and snapshots private and exclude secrets from all inputs. The helper creates
a record only. It never runs the objective, calls Gemini or writes to storage.

## Gemini connection check

After local setup, set `GEMINI_MODEL` and `GEMINI_API_KEY` in the ignored
`.env` or process environment. Use a free-tier project and verify the
[model's free input and output eligibility](https://ai.google.dev/gemini-api/docs/pricing)
before running. Project access and quotas can vary. Never enable billing.

From the repository root, `python -m scripts.test_gemini_connection` sends
one fixed public introduction prompt without retries and prints the reply,
elapsed time and available token counts. This consumes quota. The offline
pytest suite uses mocks for Gemini and never requires a key.

On 16 December 2026, `gemini-3.5-flash-lite` returned a two-sentence
introduction in 2,433 ms using 26 input and 40 output tokens. This records
one observation. Planning and research extraction can use an optional configured
`GEMINI_FALLBACK_MODEL` after eligible temporary failures. See the
[Phase 5 tracker](docs/PHASE5.md) for limits and acceptance results.

## Planned features and roadmap

- **Phase 8 closed — deployed MVP.** [GHOST v1.0](https://ghost-ai-employee.streamlit.app)
  runs on Streamlit Community Cloud with invite-only access, persistent
  history, private downloads and account-specific quota controls.
- **Deferred acceptance.** The Gemini daily user limit prevented hosted
  generated-text display verification. See the [Phase 8 record](docs/DEPLOYMENT.md#phase-8--deployed-mvp).
- **Local integrations.** Approval-gated Google Sheets and Gmail remain
  local only. Scheduled runs and deeper source verification remain planned.
- **P2** — Explore MCP, Playwright, multi-agent collaboration, advanced
  retrieval and further enterprise integrations.

## Technology stack and architecture

Python 3.12 is the target runtime. Streamlit passes objectives to a
LangGraph workflow. Pydantic validates structured Gemini plans.
Research uses Tavily. Excel uses openpyxl. Word and PDF generation use python-docx and ReportLab. Supabase stores user-scoped history and private artifacts. Streamlit Community Cloud hosts the UI.

See the [architecture documentation](docs/ARCHITECTURE.md) for boundaries and
failure handling.

## Local setup

From the repository root, use Python 3.12. Create a virtual environment
with `python3.12 -m venv .venv` only if one does not already exist.

```sh
source .venv/bin/activate
python --version
python -B -m unittest tests.test_smoke
```

The smoke test needs no third-party packages or credentials. For a
full setup, install the dependencies, run Pytest and launch the preview.

```sh
python -m pip install -r requirements.lock.txt
python -m pytest
python -m streamlit run app.py
```

The lock file records the local Python 3.12 ARM64 installation.
`requirements.txt` lists direct dependencies. Verify cloud compatibility
separately. The preview needs no credentials. If absent, create a local
`.env` from `.env.example`. Calling `ghost.config.load_settings()` reads the
project file without interpolation or changes to the process environment.
Process variables win, even when empty. Empty settings become `None`.
Only unwrap masked values with `get_secret_value()` at a provider boundary.

## Security considerations

Keep secrets out of Git, logs and UI messages. Use environment variables or
deployment secret managers. Never enable paid billing. Treat retrieved
content as untrusted. Keep consequential actions disabled until a human can
review and approve the exact action. Restrict generated files to authorised
task directories under `outputs/` and exclude sensitive data from `logs/`.
Neither directory belongs in Git. Follow [AGENTS.md](AGENTS.md) for the
development and release rules.
