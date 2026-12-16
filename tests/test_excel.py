"""Offline workbook tests. All temporary workbooks stay under outputs/."""

import json
from tempfile import TemporaryDirectory
from unittest.mock import Mock
from uuid import uuid4

import pytest
from openpyxl import load_workbook
from pydantic import ValidationError

from ghost.core.executor import ExecutionPolicy
from ghost.core.models import ExecutionPlan, OutputRef, Task
from ghost.core.planner import TaskPlanner
from ghost.core.workflow import GhostWorkflow
from ghost.tools import excel
from ghost.tools.builtin import build_registry
from ghost.tools.research import ResearchReport
from ghost.tools.registry import ToolSpec
from scripts.demo_excel import sample_plan


@pytest.fixture
def folder(monkeypatch):
    excel.OUTPUT_DIR.mkdir(exist_ok=True)
    with TemporaryDirectory(dir=excel.OUTPUT_DIR) as root:
        path = excel.OUTPUT_DIR / root
        monkeypatch.setattr(excel, "OUTPUT_DIR", path)
        yield path


def table():
    return dict(name="Data", headers=["Label", "Value"], rows=[["A", 125.25]])


def invoke(registry, task_id=None, **changes):
    return registry.invoke("excel", dict(filename="Test.xlsx", sheets=[table()]) | changes,
                           execution_id=uuid4(), task_id=task_id or uuid4())


def test_real_graph(folder):
    registry = build_registry(excel=True, authorised_formulas=frozenset({
        ("Test amounts", "B4", "=SUM(B2:B3)"),
    }))
    result = GhostWorkflow(registry).run("Export data", plan=sample_plan())
    assert result.status == "completed" and result.api_requests == 0
    artifact = result.state.artifacts[0]
    assert artifact.id in result.state.final_result.artifact_ids
    path = folder / artifact.task_id.hex / artifact.filename
    assert path.stat().st_size == artifact.size_bytes
    book = load_workbook(path)
    assert book.sheetnames == ["Overview", "Test amounts", "Calculation"]
    assert book["Calculation"]["A2"].value == 31250
    assert book["Test amounts"]["B4"].value == "=SUM(B2:B3)"
    assert book["Overview"].auto_filter.ref == "A1:B3"
    assert book["Overview"].freeze_panes == "A2"


@pytest.mark.parametrize("name", ["../bad.xlsx", "/a.xlsx", "a.xlsm", "x\\y.xlsx", ".xlsx"])
def test_path(folder, name):
    assert not invoke(build_registry(excel=True), filename=name).result.success
    assert not list(folder.iterdir())


@pytest.mark.parametrize("change", [
    {"name": "x/y"}, {"name": "a"*32}, {"headers": ["A", "a"]},
    {"rows": [[1]]}, {"rows": [[None, None]]}, {"rows": [[1, float("inf")]]},
    {"rows": [[1, 2]] * 2001}, {"rows": [["a"*3000, 1]] * 400},
])
def test_limits(change):
    with pytest.raises(ValidationError):
        excel.ExcelRequest(filename="a.xlsx", sheets=[table() | change])


def test_literal_text_and_overwrite(folder):
    registry = build_registry(excel=True)
    task_id = uuid4()
    strings = ['=HYPERLINK("bad")', '+SUM(1)', '-1', '@cmd', '#N/A']
    sheet = table() | {"rows": [[s, 125.25] for s in strings]}
    assert invoke(registry, task_id, sheets=[sheet]).result.success
    assert not invoke(registry, task_id).result.success
    ws = load_workbook(folder / task_id.hex / "Test.xlsx").active
    for i, value in enumerate(strings, 2):
        cell = ws.cell(i, 1)
        assert cell.value == value and cell.data_type == "s" and not cell.hyperlink
        assert ws.cell(i, 2).value == 125.25


def test_symlink_root(folder, monkeypatch):
    link = folder / "link"
    link.symlink_to(folder, target_is_directory=True)
    monkeypatch.setattr(excel, "OUTPUT_DIR", link)
    assert not invoke(build_registry(excel=True)).result.success


def test_unapproved_formula(folder):
    result = GhostWorkflow(build_registry(excel=True)).run("Export", plan=sample_plan())
    assert result.status != "completed" and not list(folder.iterdir())


def test_tamper():
    data = excel.ExcelRequest(filename="a.xlsx", sheets=[table()])
    payload = excel.render(data, frozenset())
    data.sheets[0].rows[0][1] = 999
    with pytest.raises(ValueError):
        excel.verify(data, payload)


def test_planner(folder):
    client = Mock()
    args = {"filename": "test.xlsx", "sheets": json.dumps([table()])}
    client.generate_json.return_value = json.dumps({"status": "ready", "tasks": [{
        "id": 1, "description": "Export", "capability": "excel",
        "arguments": [{"name": k, "value": v} for k, v in args.items()],
        "dependencies": [], "expected_output": "Workbook",
        "completion_criteria": "Reopen", "requires_approval": False,
    }]})
    graph = GhostWorkflow(build_registry(excel=True), planner=TaskPlanner(client),
                          policy=ExecutionPolicy(max_api_requests=1))
    assert graph.run("Export supplied data").status == "completed"


def test_research_to_excel(folder):
    from ghost.tools.research import ResearchQuery
    query = "Example population"
    sources, findings = [], []
    for i, text in enumerate(["Example population is 300.", "300 is the Example population."]):
        sources.append(dict(id=f"S{i+1}", evidence=text, title="=1+2", score=None,
                            url=f"https://site{i}.example/data?x=1&y=2"))
        findings.append(dict(source_id=f"S{i+1}", quote=text, answer="300"))
    report = ResearchReport(query=query, sources=sources, findings=findings, status="corroborated")
    registry = build_registry(excel=True)
    registry.register(ToolSpec(
        name="web_research", category="research", description="Offline fixture",
        available=True, input_schema=ResearchQuery, output_schema=ResearchReport,
        requires_approval=False, side_effect="local",
    ), Mock(return_value=report))
    task = Task(description="Research", capability="web_research", arguments={"query": query},
                expected_output="Sources", completion_criteria="Compare", requires_approval=False)
    export = sample_plan().tasks[1].model_copy(update={
        "dependencies": (task.id,), "arguments": {"filename": "cited.xlsx",
        "research": OutputRef(task_id=task.id, field="report")}})
    result = GhostWorkflow(registry).run("Export research", plan=ExecutionPlan(tasks=(task, export)))
    assert result.status == "completed"
    ws = load_workbook(folder / export.id.hex / "cited.xlsx")["Sources"]
    assert ws["B2"].data_type == "s"
    for i, source in enumerate(report.sources, 2):
        assert ws.cell(i, 3).hyperlink.target == source.url
        assert ws.cell(i, 5).value == source.evidence


def test_fractional_number_round_trip(folder):
    amount = 25200 / 102000 * 100
    result = invoke(build_registry(excel=True), sheets=[table() | {"rows": [["Margin", amount]]}])
    assert result.result.success
    path = folder / result.output.task_id.hex / result.output.filename
    cell = load_workbook(path).active["B2"]
    assert cell.data_type == "n" and cell.value == pytest.approx(amount, rel=1e-15)


def test_no_literal_dependency(folder):
    task = sample_plan().tasks[1].model_copy(update={
        "dependencies": (), "arguments": {"filename": "example.xlsx", "value": 42},
    })
    graph = GhostWorkflow(build_registry(excel=True))
    result = graph.run("Export", plan=ExecutionPlan(tasks=(task,)))
    assert result.status == "failed" and not list(folder.iterdir())
