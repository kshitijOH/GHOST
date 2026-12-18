"""Real local files and offline HTTP responses. No hosted Storage or RLS execution."""

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import httpx
import pytest

from ghost.memory.recent import FileInfo
from ghost.memory.storage import MIME_TYPES, object_path, transfer
from tests.test_downloads import exports  # noqa: F401


@pytest.fixture
def store(exports, monkeypatch):
    app, session, _, _ = exports
    service = monkeypatch.offline_auth
    original = service.handle
    run = session.assignment
    state = SimpleNamespace(app=app, session=session, requests=[], files={}, objects={},
                            override=None, error=None)
    for item in run.state.artifacts:
        row = FileInfo(owner_id=session._actor, execution_id=run.execution_id,
                       artifact_id=item.id, task_id=item.task_id, file_type=item.file_type,
                       sha256=item.sha256, size_bytes=item.size_bytes, verification="passed")
        state.files[item.id] = row
    state.row = next(iter(state.files.values()))

    def handle(request):
        path = request.url.path
        if path.startswith("/auth/"):
            return original(request)
        assert request.headers["authorization"].removeprefix("Bearer ") in service.users
        state.requests.append(request.method)
        if path == "/rest/v1/ghost_artifacts":
            row = next(r for r in state.files.values()
                       if request.url.params["artifact_id"] == f"eq.{r.artifact_id}")
            assert request.url.params["owner_id"] == f"eq.{row.owner_id}"
            assert request.url.params["execution_id"] == f"eq.{row.execution_id}"
            return httpx.Response(200, json=state.override if state.override is not None
                                  else [row.model_dump(mode="json")])
        row = next(r for r in state.files.values()
                   if path == "/storage/v1/object/" + object_path(r))
        if request.method == "POST":
            assert request.headers["x-upsert"] == "false"
            if path in state.objects:
                return httpx.Response(409)
            if state.error == "denied":
                return httpx.Response(403)
            data = session.download(row.execution_id, row.artifact_id)
            assert data in request.content
            state.objects[path] = data
            if state.error == "timeout":
                raise httpx.ReadTimeout("offline")
            return httpx.Response(200)
        if path not in state.objects:
            return httpx.Response(404)
        return httpx.Response(200, content=state.objects[path],
                              headers={"Content-Type": MIME_TYPES[row.file_type]})

    monkeypatch.setattr(service, "handle", handle)
    session.storage_enabled = True
    session._writer = Mock()
    return state


def test_save_after_commit_all_formats_and_logout(store):
    session = store.session
    session._writer.record.return_value = False
    session._record_terminal()
    session.save_copy(store.row.execution_id, store.row.artifact_id)
    assert not store.requests
    session._writer.record.return_value = True
    session._record_terminal()
    store.app.run()
    for row in store.files.values():
        key = row.artifact_id
        assert session.retrieve(row) is None
        store.app.button(key=f"save_{key}").click().run()
        assert not store.app.exception and key in session.saved
        session.save_copy(row.execution_id, key)
        session.history = (SimpleNamespace(assignment=row, files=(row,)),)
        assert session.retrieve(row) == session.download(row.execution_id, key)
        session.history = None
    assert store.requests.count("POST") == 3
    session.clear()
    assert not session.saved and session.retrieve(store.row) is None


@pytest.mark.parametrize("fault", ["empty", "wrong_owner", "wrong_hash", "bad_path", "bad_bytes"])
def test_fail_closed_before_object_access(store, fault):
    row = store.row
    data = store.session.download(row.execution_id, row.artifact_id)
    if fault == "empty":
        store.override = []
    elif fault == "wrong_owner":
        row = row.model_copy(update={"owner_id": uuid4()})
    elif fault == "wrong_hash":
        store.override = [dict(row.model_dump(mode="json"), sha256="0" * 64)]
    elif fault == "bad_path":
        row = row.model_copy(update={"file_type": "../xlsx"})
    else:
        data = b"bad"
    assert transfer(store.session._auth, row, upload=data) is None
    assert len(store.requests) <= 1 and not store.objects


def test_timeout_duplicate_and_tampering(store):
    row = store.row
    auth = store.session._auth
    data = store.session.download(row.execution_id, row.artifact_id)
    store.error = "timeout"
    assert transfer(auth, row, upload=data) == data
    assert transfer(auth, row, upload=data, retry=True) == data
    assert store.requests.count("POST") == 1
    assert transfer(auth, row, upload=data) == data  # duplicate conflict, exact readback
    path = next(iter(store.objects))
    for bad in (data + b"!", data[:-1], bytes(len(data))):
        store.objects[path] = bad
        assert transfer(auth, row) is None
        assert transfer(auth, row, upload=data, retry=True) is None
    assert store.requests.count("POST") == 2


def test_missing_and_bounded_failure(store):
    row = store.row
    s = store.session
    s._record_terminal()
    store.error = "denied"
    for _ in range(3):
        s.save_copy(row.execution_id, row.artifact_id)
    assert not s.saved and store.requests.count("POST") == 2
    assert transfer(s._auth, row) is None
    assert s.download(row.execution_id, row.artifact_id)
    s._transfers_left = 0
    s.history = (SimpleNamespace(assignment=row, files=(row,)),)
    assert s.retrieve(row) is None


def test_policy_contract_offline_only():
    sql = Path("supabase/migrations/20261218000100_private_artifacts.sql").read_text()
    assert "public is false" in sql and "between 1 and 5000000" in sql
    assert all(mime in sql for mime in MIME_TYPES.values())
    assert sql.count("create policy") == sql.count("to authenticated") == 2
    for part in ("bucket_id = 'ghost-artifacts'", "a.owner_id = (select auth.uid())",
                 "is_anonymous') = 'false'", "a.verification = 'passed'",
                 "a.execution_id::text", "a.artifact_id::text", "a.file_type"):
        assert sql.count(part) >= 2
    for op in ("upload", "get_authenticated"):
        assert f"storage.allow_only_operation('storage.object.{op}')" in sql
    assert not any(x in sql for x in ("for update", "for delete", "grant ", "security definer"))


def test_operator_excel_fixture_offline(monkeypatch, tmp_path):
    from ghost import config
    from ghost.tools import excel
    from scripts import check_history_acceptance as history
    from scripts import check_storage_acceptance as check
    from tests.auth_support import OfflineAuth

    config.OUTPUT_DIR.mkdir(exist_ok=True)
    from tempfile import TemporaryDirectory
    with TemporaryDirectory(dir=config.OUTPUT_DIR) as folder:
        for module in (config, excel):
            monkeypatch.setattr(module, "OUTPUT_DIR", Path(folder))
        auth = OfflineAuth(monkeypatch).login()
        monkeypatch.setattr(check, "MARKER", tmp_path / "fixture.id")
        monkeypatch.setattr(history.HistoryWriter, "record", lambda *args: True)
        monkeypatch.setattr(check, "transfer", lambda auth, row, *, upload: upload)
        check._fixture(auth, auth.verify())
        assert not list(Path(folder).iterdir())
        assert check.MARKER.exists()
        with pytest.raises(FileExistsError):
            check._fixture(auth, auth.verify())
        for code in (401, 403, 404):
            check._denied(httpx.Response(code))
        for code in (200, 500):
            with pytest.raises(ValueError):
                check._denied(httpx.Response(code))


def test_hosted_limit_before_network_without_rejecting_local_metadata():
    from hashlib import sha256

    auth = Mock()
    for size in (4194305, 4194304):
        data = bytes(size)
        row = FileInfo(owner_id=uuid4(), execution_id=uuid4(), task_id=uuid4(),
                       artifact_id=uuid4(), file_type="xlsx", verification="passed",
                       size_bytes=size, sha256=sha256(data).hexdigest())
        for payload in (data, None):
            assert transfer(auth, row, upload=payload) is None
        assert auth.verify.call_count == (0 if size > 4194304 else 2)


@pytest.mark.parametrize("status,mime,body,reason", [
    (403, "application/pdf", b"marker", "Storage GET HTTP 403"),
    (200, "text/plain", b"marker", "MIME missing or unexpected"),
    (200, "application/pdf", b"short", "Size mismatch"),
    (200, "application/pdf", b"marker", "SHA-256 mismatch"),
])
def test_read_diagnostics_are_sanitized(status, mime, body, reason):
    from ghost.memory.storage import _read

    row = FileInfo(owner_id=uuid4(), execution_id=uuid4(), task_id=uuid4(),
                   artifact_id=uuid4(), file_type="pdf", verification="passed",
                   size_bytes=6, sha256="0" * 64)
    messages = []
    transport = httpx.MockTransport(lambda request: httpx.Response(
        status, content=body, headers={"content-type": mime}))
    with httpx.Client(transport=transport) as client, pytest.raises(ValueError):
        _read(client, "https://offline.invalid/marker", row, report=messages.append)
    assert messages[-1] == reason and "marker" not in str(messages)
