"""Write the same deterministic local test dataset to DOCX and PDF."""

from ghost.core.models import ExecutionPlan, OutputRef, Task
from ghost.core.workflow import GhostWorkflow
from ghost.tools.builtin import build_registry
from ghost.tools.documents import Content
from scripts.demo_executor import calculator_plan


def sample_plan() -> ExecutionPlan:
    calculation = calculator_plan().tasks[0]
    content = Content(
        title="Operating review",
        subtitle="TEST DATA   /   Illustrative allocation",
        executive_summary="Two illustrative allocations are combined using the local "
                          "calculator. All figures are test values in INR.",
        sections=[
            dict(heading="Allocation detail", tables=[dict(
                headers=["Test allocation", "Amount (INR)"],
                rows=[["A", calculation.arguments["left"]], ["B", calculation.arguments["right"]]],
            )], bullets=["Amounts are supplied as numbers.", "No external records are used."]),
            dict(heading="Review procedure", page_break=True,
                 paragraphs=["The calculation below uses the two amounts from the first page."],
                 numbered=["Check both input amounts.", "Compare their sum with the calculator result."]),
        ],
        conclusions="This example demonstrates the flow of a calculated value into both formats.",
        recommendations=["Replace the test inputs with approved figures before business use."],
    )
    tasks = [calculation]
    for tool, extension in (("word", "docx"), ("pdf", "pdf")):
        tasks.append(Task(
            description=f"Export test data as {extension}", capability=tool,
            arguments={"filename": f"GHOST_test_data.{extension}",
                       "content": content.model_dump_json(),
                       "value": OutputRef(task_id=calculation.id, field="value")},
            dependencies=(calculation.id,), requires_approval=False,
            expected_output="Local document", completion_criteria="Reopen and check content",
        ))
    return ExecutionPlan(tasks=tuple(tasks))


def main() -> int:
    result = GhostWorkflow(build_registry(documents=True)).run(
        "Export labelled test data in two formats", plan=sample_plan(),
    )
    print(result.status, result.api_requests)
    for artifact in result.state.artifacts:
        print(artifact.model_dump_json())
    return 0 if result.status == "completed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
