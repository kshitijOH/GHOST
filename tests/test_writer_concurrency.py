"""Offline coordination checks only. No PostgreSQL or provider access."""

from threading import Event
from unittest.mock import Mock

import pytest

from scripts import check_writer_concurrency as probe
from tests.auth_support import OfflineAuth


class Connection:
    autocommit = False

    def __init__(self, pid, waiting, released):
        self.pid, self.waiting, self.released = pid, waiting, released
        self.committed = False

    def __enter__(self):
        return self

    def __exit__(self, exc, *_):
        self.committed = exc is None
        if self.pid == 1:
            self.released.set()

    def cursor(self):
        return self

    def execute(self, sql, args=None):
        if sql.startswith("SELECT pg_backend_pid"):
            self.row = (self.pid, "ghost_finalizer")
        elif sql == probe._CALL:
            self.args = args
            if self.pid == 2:
                self.waiting.set()
                assert self.released.wait(2)
            self.row = ("recorded" if self.pid == 1 else "already_recorded",)
        elif sql == probe._WAIT:
            assert args == (2, self.args[1], self.args[1])
            self.row = (self.waiting.wait(1),)

    def fetchone(self):
        return self.row


def test_offline_race(monkeypatch):
    service = OfflineAuth(monkeypatch)
    auth = service.login()
    events = Event(), Event()
    a, b = Connection(1, *events), Connection(2, *events)
    connect = Mock(side_effect=[b, a])
    assert probe.check_dedicated_account(auth, connect) == "disabled"
    assert not service.claims and not connect.called
    assert probe.check_dedicated_account(auth, connect, approve_test_write=True) == (
        "contention observed and replay confirmed")
    assert a.committed and b.committed and a.args == b.args
    assert len(service.claims) == 1 and service.claims[0]["execution_id"] == a.args[1]


def test_reject_shared_backend():
    events = Event(), Event()
    a, b = Connection(1, *events), Connection(1, *events)
    with pytest.raises(ValueError, match="Independent"):
        probe._race(Mock(side_effect=[b, a]), ())
    assert not a.committed and not b.committed
