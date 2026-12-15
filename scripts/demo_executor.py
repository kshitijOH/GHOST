"""Run the local calculator pipeline with python -m scripts.demo_executor."""

from ghost.core.executor import ExecutionEvent, TaskExecutor
from ghost.core.models import ExecutionPlan, OutputRef, Task
from ghost.core.state import initialize_state
from ghost.tools.builtin import build_registry


def calculator_plan() -> ExecutionPlan:
    add = Task(
        description="Add the two amounts", capability="calculator",
        arguments={"operation": "add", "left": 12500, "right": 18750},
        expected_output="Sum", completion_criteria="Return a finite number",
        requires_approval=False,
    )
    double = Task(
        description="Double the sum", capability="calculator",
        dependencies=(add.id,), requires_approval=False,
        arguments={
            "operation": "multiply",
            "left": OutputRef(task_id=add.id, field="value"),
            "right": 2,
        },
        expected_output="Double the sum", completion_criteria="Return a finite number",
    )
    return ExecutionPlan(tasks=(add, double))


def show_event(event: ExecutionEvent) -> None:
    print(
        event.timestamp.isoformat(), event.execution_id, event.task_id,
        event.tool, event.status.value, event.duration_ms, event.error,
    )


def main() -> int:
    state = initialize_state("Add 12500 and 18750, then double the sum.")
    executor = TaskExecutor(build_registry(), on_event=show_event)
    summary = executor.execute(state, calculator_plan())
    for task in summary.state.plan.tasks:
        outcome = summary.results.get(task.id)
        print(task.id, task.status, outcome.output if outcome else None)
    print(
        f"status={summary.status} completed={len(summary.completed)} "
        f"failed={len(summary.failed)} blocked={len(summary.blocked)} "
        f"pending_approvals={len(summary.pending_approvals)} "
        f"invocations={len(summary.results)} api_requests={summary.api_requests}"
    )
    return 0 if summary.status == "completed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
