"""Run real local arithmetic and an expected rejection. No provider calls."""

from ghost.core.executor import TaskExecutor
from ghost.core.models import ExecutionPlan, OutputRef, Task
from ghost.core.state import initialize_state
from ghost.tools.builtin import build_registry
from scripts.demo_executor import calculator_plan


def main() -> int:
    add, _ = calculator_plan().tasks
    divide = Task(
        description="Divide the sum by zero", capability="calculator",
        dependencies=(add.id,), requires_approval=False,
        arguments={
            "operation": "divide",
            "left": OutputRef(task_id=add.id, field="value"), "right": 0,
        },
    )
    dependent = Task(
        description="Double the quotient", capability="calculator",
        dependencies=(divide.id,), requires_approval=False,
        arguments={
            "operation": "multiply",
            "left": OutputRef(task_id=divide.id, field="value"), "right": 2,
        },
    )
    plan = ExecutionPlan(tasks=(add, divide, dependent))
    summary = TaskExecutor(build_registry()).execute(
        initialize_state("Add the amounts, divide by zero, then double the quotient."),
        plan,
    )
    for event in summary.events:
        print(event.model_dump_json())
    for task in summary.state.plan.tasks:
        outcome = summary.results.get(task.id)
        print(task.id, task.status.value, outcome.output if outcome else None)
    print(
        f"overall={summary.status} verified={len(summary.verified)} "
        f"failed={len(summary.failed)} blocked={len(summary.blocked)} "
        f"recovered={len(summary.recovered)} api_requests={summary.api_requests}"
    )
    # Script success means the expected rejection and dependency block were observed.
    correct = (
        summary.verified == (add.id,)
        and summary.results[add.id].output.value == 31250
        and summary.failed == (divide.id,)
        and summary.results[divide.id].result.error == "invalid_input"
        and summary.blocked == (dependent.id,)
        and dependent.id not in summary.results
    )
    return 0 if correct else 1


if __name__ == "__main__":
    raise SystemExit(main())
