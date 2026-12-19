"""Dashboard views with allowlisted approval details and provider diagnostics."""

import json
import re
from functools import partial
from urllib.parse import urlsplit

import streamlit as st

from ghost.integrations.google_gmail import MailReceipt
from ghost.integrations.google_sheets import SheetReceipt, a1_extent

from ghost.agents.employees import EMPLOYEES
from ghost.core.models import (
    ExecutionEvent, ExecutionPlan, RecoveryDecision, TaskStatus,
)
from ghost.core.workflow import WorkflowResult
from ghost.dashboard import DashboardSession
from ghost.workspace_ui import usage_meter
from ghost.integrations.google_approval import Preview
from ghost.hosting import hosted
from ghost.memory.storage import MIME_TYPES, PRIVATE_MAX_BYTES
from ghost.tools.builtin import CalculationResult, TextResult
from ghost.tools.research import ResearchReport

STATUS = {
    TaskStatus.PENDING: "Pending",
    TaskStatus.RUNNING: "Executing",
    TaskStatus.COMPLETED: "Completed",
    TaskStatus.FAILED: "Failed",
    TaskStatus.BLOCKED: "Blocked",
    TaskStatus.AWAITING_APPROVAL: "Approval required",
}
OUTCOMES = {
    "completed": "Completed", "partial": "Partially completed", "failed": "Failed",
    "blocked": "Blocked", "inconclusive": "Inconclusive",
    "awaiting_approval": "Approval required",
}
REASONS = {
    "planning_provider_error": "Planning failed. Check the provider status below.",
    "invalid_objective": "The objective failed validation.",
    "invalid_plan": "The proposed plan failed validation. Simplify the objective or choose another employee.",
    "unsupported_objective": "Available tools cannot fulfil this objective.",
    "planner_unavailable": "Planning is unavailable.",
    "dependency": "A required task did not pass verification.",
    "policy": "Skipped because the execution policy stopped further work.",
    "semantic_review": "Available checks could not establish completion.",
    "task_failed": "A task failed. See the task checks below.",
    "api_budget": "Provider request blocked. See usage and limits below.",
    "limit": "Execution stopped at a limit. See usage and limits below.",
    "iteration_limit": "The workflow reached its iteration limit.",
    "task_limit": "The plan exceeded the task limit.",
    "inconclusive": "The evidence was inconclusive.",
    "blocked": "Execution was blocked.",
}


def _text(value: str) -> str:
    # Defence in depth for free text already validated by the domain models.
    if re.search(r"(?i)system (?:prompt|instruction)|developer message|chain.of.thought|"
                 r"<think|hidden reasoning|authorization|password|api[ _-]?key|access.token|"
                 r"bearer\s|://\S*[?#]|[\w-]{40,}", value):
        return "[Sensitive text withheld]"
    return value


def _progress(statuses):
    total = len(statuses)
    done = sum(status == TaskStatus.COMPLETED for status in statuses.values())
    st.progress(done / total, text=f"{done} of {total} tasks completed")


class LivePlan:
    """Transient callback display, updated exclusively by LangGraph emissions."""

    def __init__(self):
        self.slot = st.empty()
        self.statuses = {}
        self.descriptions = {}

    def plan(self, plan: ExecutionPlan) -> None:
        self.descriptions = {task.id: _text(task.description) for task in plan.tasks}
        self.statuses = {task.id: task.status for task in plan.tasks}
        self.render()

    def event(self, event: ExecutionEvent) -> None:
        if event.task_id in self.statuses:
            self.statuses[event.task_id] = event.status
            self.render()

    def render(self):
        with self.slot.container():
            _progress(self.statuses)
            for i, (task_id, status) in enumerate(self.statuses.items(), 1):
                st.text(f"T{i} · {STATUS[status]} · {self.descriptions[task_id]}")


def _output(output) -> None:
    if isinstance(output, MailReceipt):
        st.success("Gmail accepted the message and returned an ID. Delivery is unconfirmed.")
        return
    if isinstance(output, SheetReceipt):
        st.link_button("Open verified spreadsheet",
                       f"https://docs.google.com/spreadsheets/d/{output.spreadsheet_id}/edit#gid={output.tab_id}")
        return
    if isinstance(output, CalculationResult):
        st.text(f"Result: {output.value}")
    elif isinstance(output, TextResult):
        st.text(_text(output.text))
        st.caption("Text checks do not establish factual accuracy.")
    elif isinstance(output, ResearchReport):
        st.text(f"Evidence: {output.status}")
        st.text(output.limitations)
        sources = {source.id: source for source in output.sources}
        for finding in output.findings:
            source = sources[finding.source_id]
            url = urlsplit(source.url)._replace(query="", fragment="").geturl()
            location = _text(url)
            if location != url:
                location = _text(urlsplit(url).hostname or "")
            st.text(f"[{source.id}] {_text(source.title)}\n{location}\n"
                    f"{_text(finding.answer)} — {_text(finding.quote)}")


def render_execution(result: WorkflowResult) -> None:
    """Render a completed or interrupted snapshot without invoking the workflow."""
    google = result.state and result.state.plan and any(
        task.capability in {"gmail_send", "sheets_export"} for task in result.state.plan.tasks)
    label = "Local check" if result.plan_source == "supplied" and not google else "Assignment"
    st.subheader(f"{label} · {OUTCOMES[result.status]}")
    if result.error:
        st.caption(REASONS.get(result.error, "Execution stopped before completion."))
    state = result.state
    if not state or not state.plan:
        st.caption("No validated plan is available.")
        return
    numbers = {task.id: i for i, task in enumerate(state.plan.tasks, 1)}
    _progress({task.id: task.status for task in state.plan.tasks})
    st.caption(("Supplied Google action" if google else "Supplied local plan") if result.plan_source == "supplied" else "Validated planner output")
    proofs = {proof.task_id: proof for proof in state.verifications}
    for task in state.plan.tasks:
        proof = proofs.get(task.id)
        role = EMPLOYEES.get(task.employee_id or state.employee_id)
        deps = ", ".join(f"T{numbers[dep]}" for dep in task.dependencies) or "None"
        with st.container(border=True):
            st.markdown(f":violet[:material/account_tree:] **T{numbers[task.id]} · {STATUS[task.status]}**")
            st.text(_text(task.description))
            st.text(f"{role.name if role else 'Unassigned'}  ·  {task.capability}  ·  Depends on: {deps}")
            check = proof.status.value.replace("_", " ") if proof else "not run"
            st.text(f"Verification: {check}")
            if task.status == TaskStatus.FAILED and task.capability in {"excel", "word", "pdf"}:
                st.caption("Document task failed. Check source data, file limits and output permissions.")
            if check in {"failed", "inconclusive"}:
                st.warning("Verification could confirm this output. Review the inputs and evidence.")
            if proof and proof.reason:
                st.text(REASONS.get(proof.reason, proof.reason.replace("_", " ")))
            for event in state.execution_events:
                if event.task_id == task.id and event.recovery_decision != RecoveryDecision.NONE:
                    action = event.recovery_decision.value.replace("_", " ")
                    count = f" · attempt {event.recovery_attempt}" if event.recovery_attempt else ""
                    reason = f" · {event.error.replace('_', ' ')}" if event.error else ""
                    st.text(f"Recovery: {action}{count}{reason}")
            outcome = result.summary.results.get(task.id) if result.summary else None
            if (outcome and proof and proof.invocation_id == outcome.result.invocation_id
                    and outcome.result.research_rejection):
                detail = outcome.result.research_rejection.replace("_", " ")
                st.text(f"Research rejection: {detail}")
            if (outcome and outcome.output is not None and proof and proof.passed
                    and proof.invocation_id == outcome.invocation.id
                    and outcome.result.output_ref in proof.evidence_refs):
                _output(outcome.output)
            elif (outcome and isinstance(outcome.output, TextResult) and proof
                  and check == "inconclusive" and proof.reason == "semantic_review"
                  and task.capability == outcome.invocation.tool == "gemini_text"
                  and outcome.invocation.execution_id == state.execution_id
                  and outcome.invocation.task_id == task.id and outcome.result.success
                  and proof.invocation_id == outcome.invocation.id == outcome.result.invocation_id
                  and outcome.result.output_ref in proof.evidence_refs):
                st.warning("Generated — factual accuracy unverified")
                st.text(_text(outcome.output.text))
            elif outcome and isinstance(outcome.output, ResearchReport):
                st.text(f"Evidence: {outcome.output.status} · unverified")


def render_downloads(session: DashboardSession) -> None:
    result = session.assignment
    if not result or not result.state or not result.state.artifacts:
        return
    st.subheader("Deliverables", anchor="deliverables")
    for item in result.state.artifacts:
        fetch = partial(session.download, result.execution_id, item.id)
        try:
            content = fetch()
        except ValueError:
            st.warning("A deliverable is unavailable or could not be verified.")
            continue
        with st.container(border=True):
            st.markdown(":violet[:material/description:] **Verified file**")
            st.text(item.filename)
            st.caption(f"{item.file_type.upper()} · {item.size_bytes:,} bytes · Verification passed")
            if hosted():
                from ghost.history_views import private_download

                if st.button(f"Prepare private {item.file_type.upper()}", key=f"prepare_{item.id}"):
                    private_download(item.filename, item.file_type, content, f"current_{item.id}")
            else:
                st.download_button(
                    f"Download {item.file_type.upper()}", data=fetch, file_name=item.filename,
                    mime=MIME_TYPES[item.file_type], key=f"download_{item.id}", on_click="ignore",
                )

            if session.storage_enabled and session.recorded_id == result.execution_id:
                if item.size_bytes > PRIVATE_MAX_BYTES:
                    st.caption("Above the 4 MiB private storage limit. Use the local download.")
                    continue
                if item.id in session.saved:
                    st.caption("Private copy verified after upload.")
                    continue
                attempts = session.save_attempts.get(item.id, 0)
                if attempts:
                    st.warning("Private copy unconfirmed. Keep your local download.")
                if not session.transfers_remaining:
                    st.warning("Session transfer limit reached. Keep your local download.")
                elif attempts < 2:
                    st.caption("Save this file to your private Supabase history.")
                    st.button("Retry private save" if attempts else "Save private copy",
                              key=f"save_{item.id}", on_click=session.save_copy,
                              args=(result.execution_id, item.id))


PROVIDER_MESSAGES = {
    "success": "Last request succeeded.",
    "temporary_http_503": "HTTP 503 · Service temporarily unavailable. Wait before trying again.",
    "temporary_http_429": "Rate limit reached. Wait before submitting more work.",
    "rate_limit": "Rate limit reached. Wait before submitting more work.",
    "quota": "Provider quota exhausted. Check the free-tier reset time.",
    "limit": "Execution limit reached. Check request, step and time limits.",
    "authentication": "Authentication failed. Check local credentials.",
    "missing_key": "Missing configuration. Check local credentials.",
    "forbidden": "Access denied. Check provider permissions.",
    "permission_denied": "Access denied. Check provider permissions.",
    "unavailable": "Model unavailable. Check the configured model.",
    "empty": "No results. Try a more specific research question.",
    "malformed": "Invalid response. Review the task before trying again.",
}


def render_usage(session: DashboardSession) -> None:
    st.subheader("Session usage", anchor="usage")
    st.caption("Local request budgets across assignments. Provider-wide quotas are unknown.")
    if session.limit_notice:
        st.warning(session.limit_notice)
    cards = st.columns(2)
    for index, (name, budget, status) in enumerate(session.providers):
        with cards[index % 2].container(gap=None):
            used, left = budget.used, budget.remaining
            st.text(f"{name} · {used} of {used + left} requests used · {left} remaining")
            usage_meter(used, used + left)
            if not left:
                st.caption("Session request budget exhausted. Further calls to this provider are blocked.")
            if status == "limit" and (session.limit_notice or not left):
                continue
            if not status:
                st.caption("No provider outcome recorded.")
            elif status in {"network", "temporary", "service", "timeout", "transport"} or (
                status.startswith("temporary_http_") and status not in PROVIDER_MESSAGES
            ):
                st.caption("Temporary service or network failure. Check connectivity and try later.")
            else:
                st.caption(PROVIDER_MESSAGES.get(status, "Request failed. Check provider configuration."))
    for number, attempt in enumerate(session.gemini_attempts, 1):
        reason = ""
        if attempt.fallback_reason:
            reason = f" · fallback after HTTP {attempt.fallback_reason.rsplit('_', 1)[-1]}"
        outcome = attempt.outcome.replace("temporary_http_", "HTTP ").replace("_", " ")
        st.text(f"Gemini request {number} · {attempt.model}{reason} · {outcome}")
        if reason and attempt.outcome != "success":
            st.caption("Both models failed for this request. No further automatic attempts.")
    tokens = session.tokens
    st.text("Gemini tokens · " + " · ".join(
        f"{label} {tokens.get(label, 'unavailable')}" for label in ("Input", "Output", "Total")
    ))
    st.caption("Only reported token counts are included. Usage may be incomplete.")
    if hosted():
        st.subheader("Hosted daily usage")
        refresh = st.button("Refresh daily usage", key="refresh_daily_usage")
        snapshot = session.daily_snapshot(refresh=refresh)
        if snapshot is None:
            st.warning("Daily usage unavailable. No remaining allowance can be confirmed.")
        else:
            st.caption(f"Reservations across sessions · next reset {snapshot.reset} "
                       "00:00 UTC (05:30 IST). Refresh to include other sessions.")
            for card, provider in zip(st.columns(2), ("gemini", "tavily")):
                user, cap, project, total = snapshot.counts(provider)
                with card.container(gap=None):
                    st.text(f"{provider.title()} · You: {user}/{cap} used · {cap-user} remaining"
                            f" · Project: {project}/{total} used · {total-project} remaining")
                    usage_meter(user, cap)
                    usage_meter(project, total, project=True)
    if session.submitted:
        st.text(f"Assignment execution time · {session.duration:.3f} s excluding approval waits")


def _render_google_preview(preview: Preview) -> None:
    call = preview.challenge.invocation
    args = json.loads(preview.challenge.arguments_json)
    st.text(f"Google account · {preview.account.email}")
    if call.tool == "gmail_send":
        st.warning("Approve one email to all listed recipients. Sending cannot be undone.")
        details = {"To": args["to"], "Subject": args["subject"], "Plain text": args["body"]}
        file = preview.attachment
        details["Attachment"] = ({
            "filename": f"{file.artifact_id}.{file.file_type}",
            "bytes": file.size_bytes, "SHA-256": file.sha256,
        } if file else None)
    else:
        st.warning("Approve one spreadsheet export into a new tab. No existing cells will be replaced.")
        rows = args["rows"]
        details = {
            "Spreadsheet": args["spreadsheet_id"] or "Create new file",
            "Title": preview.destination_title, "New tab": args["tab"],
            "Range": a1_extent(rows), "Rows in order": rows,
        }
    # Quoted, escaped values preserve types and expose invisible controls.
    st.code(json.dumps(details, ensure_ascii=True, indent=2), language="json", wrap_lines=True)
    st.caption(f"Single use · valid until {preview.expires:%H:%M:%S UTC} or the earlier execution deadline.")


def render_approval(session: DashboardSession) -> None:
    proposal = session.pending()
    if not proposal:
        st.warning("Approval unavailable. No action can be authorised here.")
        return
    call = proposal.invocation
    state = session.assignment.state
    task = next(t for t in state.plan.tasks if t.id == call.task_id)
    employee = EMPLOYEES[task.employee_id or state.employee_id]
    spec = session.registry.lookup(call.tool)
    st.subheader("Approval required")
    st.text(f"{employee.name} · {call.tool} · {spec.side_effect.replace('_', ' ')}")
    st.text(_text(task.description))
    if task.expected_output:
        st.text(_text(task.expected_output))
    if spec.side_effect == "external_write":
        preview = session.google_preview(proposal)
        if preview:
            _render_google_preview(preview)
            st.button("Approve once", key=f"approve_{preview.ticket}", on_click=session.decide,
                      args=(call.execution_id, call.id, True), kwargs={"ticket": preview.ticket})
        else:
            st.warning("No valid, authorized preview. This external action cannot run.")
        for label in ("Reject", "Cancel"):
            st.button(label, key=f"{label}_{call.id}", on_click=session.decide,
                      args=(call.execution_id, call.id, False), kwargs={"cancel": label == "Cancel"})
        return
    args = json.loads(proposal.arguments_json)
    if call.tool == "calculator":
        st.text(f"{args['operation']} · {args['left']} and {args['right']}")
    elif call.tool == "web_research":
        st.text(_text(f"Tavily search · {args.get('query', '')}"))
    elif call.tool == "gemini_text":
        st.caption("Send task input to Gemini for text generation. Private prompts are hidden.")
    elif call.tool in {"excel", "word", "pdf"}:
        st.text(_text(f"Create local file · {args.get('filename', '')}"))
    for label, approve in (("Approve", True), ("Reject", False)):
        st.button(label, key=f"{label}_{call.id}", on_click=session.decide,
                  args=(call.execution_id, call.id, approve))
