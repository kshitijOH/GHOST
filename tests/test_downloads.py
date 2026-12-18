"""Streamlit downloads from real files with only the providers mocked."""

import json
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

import pytest
from docx import Document
from google.genai import types
from openpyxl import load_workbook
from pypdf import PdfReader
from streamlit.runtime.media_file_manager import MediaFileManager

from ghost import config
from ghost.tools import documents, excel
from ghost.tools.artifacts import read_verified
from tests.test_app import configured_preview


def proposal():
    tasks = []
    for i, (tool, ext) in enumerate([("excel", "xlsx"), ("word", "docx"), ("pdf", "pdf")], 1):
        args = {"filename": f"example.{ext}"}
        if tool == "excel":
            args["sheets"] = json.dumps([{"name": "Example", "headers": ["Total"], "rows": [[42]]}])
        else:
            args["content"] = json.dumps({"title": "Example", "executive_summary": "Total 42"})
        tasks.append(dict(id=i, capability=tool, description="Create example",
                          expected_output="Example", completion_criteria="Verify",
                          dependencies=[], requires_approval=False,
                          arguments=[dict(name=k, value=v) for k, v in args.items()]))
    raw = json.dumps({"status": "ready", "tasks": tasks})
    return types.GenerateContentResponse(candidates=[
        dict(content=dict(parts=[dict(text=raw)]), finish_reason="STOP")
    ])


@pytest.fixture
def exports(monkeypatch):
    config.OUTPUT_DIR.mkdir(exist_ok=True)
    with TemporaryDirectory(dir=config.OUTPUT_DIR) as tmp:
        root = Path(tmp)
        for module in (config, excel, documents):
            monkeypatch.setattr(module, "OUTPUT_DIR", root)
        app, client, http = configured_preview(monkeypatch, root)
        client.side_effect = None
        generate = client.return_value.models.generate_content
        generate.return_value = proposal()
        controls = {}
        register = MediaFileManager.add_deferred

        def observe(self, data_callable, mimetype, coordinates, file_name=None, **options):
            controls[file_name] = (data_callable, mimetype)
            return register(self, data_callable, mimetype, coordinates, file_name, **options)

        monkeypatch.setattr(MediaFileManager, "add_deferred", observe)
        app.text_area[0].input("Create Excel, Word and PDF examples").run()
        app.button(key="run_assignment").click().run()
        assert not app.exception
        session = app.session_state["ghost_session"]
        assert session.assignment.status == "completed"
        assert len(controls) == len(app.get("download_button")) == 3
        yield app, session, controls, root
        generate.assert_called_once()
        http.assert_not_called()


def test_real_downloads_and_rerun(exports):
    app, session, controls, root = exports
    original = session.assignment
    for item in original.state.artifacts:
        fetch, mime = controls[item.filename]
        path = root / item.task_id.hex / item.filename
        before = path.stat().st_mtime_ns
        data = fetch()
        assert data == path.read_bytes() == fetch()
        assert len(data) == item.size_bytes and item.verification == "passed"
        assert any(item.filename == t.value for t in app.text)
        assert any(f"{item.size_bytes:,} bytes" in t.value for t in app.caption)
        if item.file_type == "xlsx":
            assert mime == "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
            assert load_workbook(BytesIO(data)).active["A2"].value == 42
        elif item.file_type == "docx":
            assert mime == "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
            assert Document(BytesIO(data)).paragraphs[0].text == "Example"
        else:
            assert mime == "application/pdf"
            assert "Total 42" in PdfReader(BytesIO(data)).pages[0].extract_text()
        app.run()
        assert session.assignment is original and path.stat().st_mtime_ns == before
    assert not app.exception


def test_other_session_and_expired_callback(exports, monkeypatch):
    app, session, controls, root = exports
    other, _, _ = configured_preview(monkeypatch, root)
    foreign = other.session_state["ghost_session"]
    foreign.assignment = session.assignment
    foreign.submitted = True
    item = session.assignment.state.artifacts[0]
    for key in (session.submission_id, foreign.submission_id):
        with pytest.raises(ValueError):
            foreign.download(key, item.id)
    with pytest.raises(ValueError):
        session.download(session.submission_id, uuid4())
    fetch, _ = controls[item.filename]
    app.button[-1].click().run()
    assert not app.get("download_button")
    with pytest.raises(ValueError):
        fetch()


@pytest.mark.parametrize("damage", ["missing", "tampered", "symlink", "folder", "hardlink",
                                     "no_proof", "failed"])
def test_fail_closed_after_render(exports, damage):
    app, session, controls, root = exports
    result = session.assignment
    item = result.state.artifacts[0]
    fetch, _ = controls[item.filename]
    path = root / item.task_id.hex / item.filename
    if damage == "missing":
        path.unlink()
    elif damage == "tampered":
        path.write_bytes(b"x" * item.size_bytes)
    elif damage == "symlink":
        path.symlink_to(path.rename(root / "other"))  # identical bytes, unsafe location
    elif damage == "folder":
        renamed = path.parent.rename(root / "other")
        path.parent.symlink_to(renamed, target_is_directory=True)
    elif damage == "hardlink":
        (root / "other").hardlink_to(path)
    elif damage == "no_proof":
        result.state.verifications[:] = [
            proof for proof in result.state.verifications if proof.task_id != item.task_id
        ]
    else:
        result.summary.results.pop(item.task_id)
    with pytest.raises(ValueError, match="Download unavailable"):
        fetch()
    app.run()
    assert not app.exception and len(app.get("download_button")) == 2
    assert any("unavailable" in warning.value for warning in app.warning)
    assert str(root) not in str(app)


def test_unsafe_paths_and_legacy_records(exports):
    _, session, _, _ = exports
    item = session.assignment.state.artifacts[0]
    for change in ({"filename": "../example.xlsx"}, {"relative_path": "/etc/passwd"},
                   {"relative_path": "outputs/../other.xlsx"}, {"sha256": None}):
        with pytest.raises(ValueError):
            read_verified(item.model_copy(update=change))


def test_logout_revokes_deferred_download(exports):
    app, session, controls, _ = exports
    fetch, _ = next(iter(controls.values()))
    assert fetch()
    app.button(key="logout").click().run()
    assert not app.exception and not app.get("download_button")
    with pytest.raises(ValueError, match="Download unavailable"):
        fetch()
