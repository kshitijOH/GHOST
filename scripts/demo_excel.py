"""Generate a real workbook from explicitly labelled, deterministic test data."""

from ghost.core.models import ExecutionPlan, OutputRef, Task
from ghost.core.workflow import GhostWorkflow
from ghost.tools.builtin import build_registry
from ghost.tools.excel import Sheet
from scripts.demo_executor import calculator_plan


def sample_plan() -> ExecutionPlan:
    calculation = calculator_plan().tasks[0]
    summary = Sheet(name="Overview", headers=["Workbook", "Scope"], rows=[
        ["TEST DATA", "Illustrative amounts only. No business records."],
        ["Calculation", "The calculator adds the two example amounts."],
    ])
    data = Sheet(name="Test amounts", headers=["Example", "Amount"], rows=[
        ["Test A", calculation.arguments["left"]], ["Test B", calculation.arguments["right"]],
        ["Total", {"function": "SUM", "column": 2, "start": 2, "end": 3}],
    ])
    export = Task(
        description="Export test amounts and computed sum", capability="excel",
        arguments={"filename": "GHOST_test_data.xlsx", "summary": summary.model_dump_json(),
                   "sheets": "[" + data.model_dump_json() + "]",
                   "value": OutputRef(task_id=calculation.id, field="value")},
        dependencies=(calculation.id,), requires_approval=False,
        expected_output="Test workbook", completion_criteria="Reopen and verify",
    )
    return ExecutionPlan(tasks=(calculation, export))


def main() -> int:
    registry = build_registry(excel=True, authorised_formulas=frozenset({
        ("Test amounts", "B4", "=SUM(B2:B3)"),
    }))
    result = GhostWorkflow(registry).run("Export labelled test data", plan=sample_plan())
    print(result.status, result.api_requests)
    if result.summary:
        for outcome in result.summary.results.values():
            print(outcome.invocation.tool, outcome.result.error, outcome.output)
    return 0 if result.status == "completed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
