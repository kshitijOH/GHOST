"""Explicit offline demos using supplied plans and the registered local calculator."""

import argparse
import json

from ghost.core.models import ExecutionEvent, ExecutionPlan
from ghost.core.workflow import GhostWorkflow, WorkflowResult
from ghost.tools.builtin import build_registry
from scripts.demo_executor import calculator_plan


def show_event(event: ExecutionEvent) -> None:
    print(event.model_dump_json())


def show_result(result: WorkflowResult) -> None:
    """Only print payloads from this public arithmetic example."""
    summary = result.summary
    print(json.dumps({
        "execution_id": str(result.execution_id),
        "source": result.plan_source,
        "nodes": result.nodes,
        "status": result.status,
        "error": result.error,
        "iterations": result.iterations,
        "api_requests": result.api_requests,
        "verified": len(summary.verified),
        "failed": len(summary.failed),
        "blocked": len(summary.blocked),
        "awaiting_approval": len(summary.pending_approvals),
        "tasks": [
            {
                "id": str(task.id),
                "status": task.status.value,
                "output": summary.results[task.id].output.model_dump()
                if task.id in summary.results and summary.results[task.id].output
                else None,
            }
            for task in result.state.plan.tasks
        ],
    }, indent=2))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mermaid", action="store_true")
    parser.add_argument("--approval", action="store_true")
    options = parser.parse_args()
    workflow = GhostWorkflow(build_registry())
    if options.mermaid:
        print(workflow.mermaid())
        return 0

    plan = calculator_plan()
    first, second = plan.tasks
    if options.approval:
        print("Controlled local approval check. Supplied plan, no reviewer installed.")
        guarded = first.model_copy(update={"requires_approval": True})
        pause = workflow.run(
            "Review a local addition", plan=ExecutionPlan(tasks=[guarded]),
            on_event=show_event,
        )
        show_result(pause)
        if pause.status != "awaiting_approval":
            return 1
        resumed = workflow.resume(
            pause.execution_id, pause.state.approval_request.id, on_event=show_event
        )
        show_result(resumed)
        return 0 if resumed.status == "blocked" and not resumed.summary.executed else 1

    print("Offline supplied plan. Add two amounts and double the result.")
    success = workflow.run(
        "Add 12500 and 18750, then double the sum.", plan=plan, on_event=show_event
    )
    show_result(success)
    invalid = first.model_copy(update={
        "description": "Divide 12500 by zero",
        "arguments": {"operation": "divide", "left": 12500, "right": 0},
        "expected_output": "Quotient",
    })
    dependent = second.model_copy(update={
        "description": "Double the quotient", "expected_output": "Double the quotient",
    })
    print("Offline supplied plan. Expected rejection and dependency block.")
    failure = workflow.run(
        "Divide 12500 by zero, then double the quotient.",
        plan=ExecutionPlan(tasks=[invalid, dependent]), on_event=show_event,
    )
    show_result(failure)
    ok = (
        success.status == "completed"
        and success.summary.verified == (first.id, second.id)
        and success.summary.results[first.id].output.value == 31250
        and success.summary.results[second.id].output.value == 62500
        and failure.status == "failed"
        and failure.summary.results[first.id].result.error == "invalid_input"
        and failure.summary.blocked == (second.id,)
        and second.id not in failure.summary.results
        and success.api_requests == failure.api_requests == 0
    )
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
