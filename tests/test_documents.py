"""Offline generation and verification. Only research and planner providers are mocked."""

import json
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock
from uuid import uuid4

import pytest
from docx import Document
from pydantic import ValidationError
from pypdf import PdfReader

from ghost.core.executor import ExecutionPolicy
from ghost.core.models import ExecutionPlan, OutputRef, Task
from ghost.core.planner import TaskPlanner
from ghost.core.workflow import GhostWorkflow
from ghost.tools import documents, pdf, word
from ghost.tools.builtin import build_registry
from ghost.tools.registry import ToolSpec
from ghost.tools.research import ResearchQuery, ResearchReport
from scripts.demo_documents import sample_plan


@pytest.fixture
def folder(monkeypatch):
    documents.OUTPUT_DIR.mkdir(exist_ok=True)
    with TemporaryDirectory(dir=documents.OUTPUT_DIR) as path:
        monkeypatch.setattr(documents, "OUTPUT_DIR", Path(path))
        yield Path(path)


def request(**kwargs):
    content = {"title": "TEST", "executive_summary": "Literal <img src='file:bad'/> & <b>text</b>"}
    return documents.DocumentRequest(filename="test.pdf", content=content | kwargs)


def test_real_files(folder):
    graph = GhostWorkflow(build_registry(documents=True))
    result = graph.run("Export", plan=sample_plan())
    assert result.status == "completed" and result.api_requests == 0
    assert len(result.state.final_result.artifact_ids) == 2
    for artifact in result.state.artifacts:
        path = folder / artifact.task_id.hex / artifact.filename
        assert path.stat().st_size == artifact.size_bytes
        if artifact.file_type == "pdf":
            assert artifact.page_count == len(PdfReader(path).pages) == 2
        else:
            doc = Document(path)
            assert doc.tables[0].cell(2, 1).text == "18750"
            assert "List Bullet" in {p.style.name for p in doc.paragraphs}
            assert "31250" in [p.text for p in doc.paragraphs]


def test_multipage_table():
    data = request(sections=[dict(heading="Details", tables=[dict(
        headers=["Label", "Number"], rows=[[f"Record {i}", i] for i in range(100)]
    )])])
    payload = pdf.render(data)
    assert pdf.verify(data, payload) >= 3
    pages = [p.extract_text() for p in PdfReader(BytesIO(payload)).pages]
    tables = [text for text in pages if "Record" in text]
    assert len(tables) >= 3 and all("Label Number" in text for text in tables)


def test_paragraph_across_page_break():
    data = request(sections=[dict(heading="Detail", paragraphs=["Test text " * 390] * 2)])
    assert pdf.verify(data, pdf.render(data)) >= 2


@pytest.mark.parametrize("module", [word, pdf])
def test_markup_and_mismatch(module):
    data = request()
    raw = module.render(data)
    module.verify(data, raw)
    with pytest.raises(ValueError):
        module.verify(request(title="Wrong document"), raw)


@pytest.mark.parametrize("change", [
    {"title": ""}, {"title": "A"*151}, {"subtitle": "[S99]"},
    {"conclusions": "https://invented.example"}, {"sections": [{"heading": "Empty"}]},
    {"sections": [dict(heading="A", tables=[dict(headers=["A"], rows=[[1, 2]])])]},
    {"sections": [dict(heading="A", tables=[dict(headers=["A"], rows=[[1]]*501)])]},
    {"sections": [dict(heading="A", paragraphs=["A"*3000]*40)]},
])
def test_invalid_content(change):
    with pytest.raises(ValidationError):
        request(**change)


@pytest.mark.parametrize("filename", ["../x.pdf", "/x.pdf", "x\\y.pdf", "x.docx", "x.exe"])
def test_path(folder, filename):
    registry = build_registry(documents=True)
    outcome = registry.invoke("pdf", {"filename": filename, "content": request().content},
                              execution_id=uuid4(), task_id=uuid4())
    assert not outcome.result.success and not list(folder.iterdir())


def test_no_overwrite(folder):
    registry = build_registry(documents=True)
    args = {"filename": "safe.pdf", "content": request().content}
    task_id = uuid4()
    for expected in (True, False):
        result = registry.invoke("pdf", args, execution_id=uuid4(), task_id=task_id)
        assert result.result.success == expected


def report(url="https://site0.example/path?a=1&b=2"):
    sources, findings = [], []
    for i, quote in enumerate(["Example population is 300.", "300 is the Example population."]):
        sources.append(dict(id=f"S{i+1}", title="Test <b> & data", score=None, evidence=quote,
                            url=url if i == 0 else "https://site1.example/report"))
        findings.append(dict(source_id=f"S{i+1}", quote=quote, answer="300"))
    return ResearchReport(query="Example population", sources=sources,
                          findings=findings, status="corroborated")


@pytest.mark.parametrize("url", ["javascript:alert(1)", "file:///x", "https://user@a.example"])
def test_invalid_link(url):
    with pytest.raises(ValidationError):
        report(url)


def test_research_flow(folder):
    registry = build_registry(documents=True)
    registry.register(ToolSpec(
        name="web_research", category="research", description="Offline fixture",
        available=True, input_schema=ResearchQuery, output_schema=ResearchReport,
        requires_approval=False, side_effect="local",
    ), Mock(return_value=report()))
    source = Task(description="Research", capability="web_research", requires_approval=False,
                  arguments={"query": "Example population"}, expected_output="Evidence",
                  completion_criteria="Compare")
    tasks = [source]
    for task in sample_plan().tasks[1:]:
        tasks.append(task.model_copy(update={"dependencies": (source.id,), "arguments": {
            "filename": task.arguments["filename"], "content": '{"title":"Research"}',
            "research": OutputRef(task_id=source.id, field="report"),
        }}))
    result = GhostWorkflow(registry).run("Research", plan=ExecutionPlan(tasks=tuple(tasks)))
    assert result.status == "completed"
    for artifact in result.state.artifacts:
        path = folder / artifact.task_id.hex / artifact.filename
        if artifact.file_type == "pdf":
            page = PdfReader(path).pages[-1]
            assert "corroborated" in page.extract_text()
            assert page["/Annots"][0].get_object()["/A"]["/URI"] == report().sources[0].url
        else:
            doc = Document(path)
            assert [h.url for p in doc.paragraphs for h in p.hyperlinks] == [
                s.url for s in report().sources]


@pytest.mark.parametrize("tool,ext", [("word", "docx"), ("pdf", "pdf")])
def test_planner(folder, tool, ext):
    client = Mock()
    args = {"filename": f"test.{ext}", "content": request().content.model_dump_json()}
    client.generate_json.return_value = json.dumps({"status": "ready", "tasks": [{
        "id": 1, "description": "Export", "capability": tool,
        "arguments": [{"name": k, "value": v} for k, v in args.items()],
        "dependencies": [], "expected_output": "File", "completion_criteria": "Readback",
        "requires_approval": False,
    }]})
    graph = GhostWorkflow(build_registry(documents=True), planner=TaskPlanner(client),
                          policy=ExecutionPolicy(max_api_requests=1))
    assert graph.run("Export supplied data").status == "completed"
