# GHOST architecture proposal

Only the static UI, environment reader and package structure exist today.
The diagram describes the intended runtime. Each run will use the same
policies whether started interactively or on a schedule.

```mermaid
flowchart TD
    UI[Streamlit] --> Gate[Validate identity, quota and objective]
    Schedule[GitHub Actions] --> Gate
    Gate --> Plan[Plan with Gemini]
    Plan --> Select[Select and validate registered tool]
    Select --> Risk{Consequential action?}
    Risk -->|Yes| Approval{Human decision}
    Approval -->|Approved| Execute[Execute one step]
    Approval -->|Denied or expired| Stop[Stop with reason]
    Approval -->|Pending| Pause[Save and pause]
    Risk -->|No| Execute
    Execute --> Tools[Document tools or provider adapters]
    Tools --> Verify{Evidence meets criteria?}
    Verify -->|More steps| Select
    Verify -->|Objective met| Done[Deliver verified results]
    Verify -->|Failed| Budget{Safe to retry within limits?}
    Budget -->|Yes| Plan
    Budget -->|No| Stop
    Pause --> Store[(Supabase)]
    Verify -.-> Store
    Done --> UI
```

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

Each LangGraph run will carry typed state with user and task IDs, objective,
ordered steps, acceptance criteria, current step, selected tool, approval
reference, remaining attempts, deadline, evidence, artifact references,
errors and status. Keep credentials outside this state.

The planner will break an objective into verifiable steps. A researcher
will collect sources and a document specialist will turn checked material
into artifacts. A separate verifier will evaluate evidence against the
original criteria. Validate structured model outputs before routing.
Treat sources and tool responses as data that cannot change policy.

## Registry and human approval

Each registry entry will declare a name, description, input and output
schemas, required permissions, side effects and a callable. Reject unknown
tools and invalid arguments before dispatch. Never expose unrestricted
shell access. Resolve output paths inside the current user's task directory.

For an email or external edit, show the recipient or record and the exact
proposed changes. Bind approval to the user, task and payload. Resume a
paused run only after rechecking identity, permissions and payload. Require
fresh approval for changes. Scheduled jobs cannot approve themselves.
Keep writes disabled until this path is implemented.

## Verification and recovery

Check citations against source passages, reopen documents and inspect their
contents, and verify external writes using provider confirmations. Record
sanitised outcomes after each step. Retry transient failures with backoff
within finite attempt, step and time limits. Before repeating an uncertain
write, reconcile its status to prevent duplicates. Stop if it cannot be
confirmed. When a service fails, preserve verified work and report missing
results. Continue only independent steps that remain safe.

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
