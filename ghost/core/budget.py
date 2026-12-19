"""Shared, in-memory request accounting for synchronous calls."""

import time
from collections.abc import Callable
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from threading import Lock


class LimitReached(Exception):
    """Stop before starting another request or handler."""


class RequestBudget:
    def __init__(self, limit: int, *, reserve: Callable[[], None] | None = None) -> None:
        if type(limit) is not int or limit < 0:
            raise ValueError("Expected a non-negative request limit.")
        self._reserve = reserve
        self._limit = limit
        self._used = 0
        self._lock = Lock()

    @property
    def used(self) -> int:
        return self._used

    @property
    def remaining(self) -> int:
        with self._lock:
            return self._limit - self._used

    def charge(self) -> None:
        with self._lock:
            if self._used >= self._limit:
                raise LimitReached("Request limit reached.")
            if self._reserve:
                self._reserve()
            self._used += 1

    @contextmanager
    def scope(
        self, *, deadline: float | None = None, single: bool = False,
        allowance: int | None = None,
    ):
        """Share a budget with planning or with a registry dispatch."""
        context = RequestScope(self, deadline, single, allowance)
        token = active_scope.set(context)
        try:
            yield context
        finally:
            active_scope.reset(token)


@dataclass
class RequestScope:
    budget: RequestBudget
    deadline: float | None
    single: bool
    allowance: int | None
    requests: int = 0
    prepaid: bool = False

    def check_time(self) -> None:
        if self.deadline is not None and time.monotonic() >= self.deadline:
            raise LimitReached("Execution deadline reached.")

    def _charge(self) -> None:
        if self.allowance is not None and self.requests >= self.allowance:
            raise LimitReached("Per-execution limit reached.")
        self.budget.charge()

    def before_handler(self, provider: bool) -> None:
        self.check_time()
        if provider:
            self._charge()
            self.prepaid = True

    def before_request(self) -> None:
        self.check_time()
        if self.single and self.requests:
            raise LimitReached("No repeated consequential request.")
        if not self.prepaid:
            self._charge()
        self.prepaid = False
        self.requests += 1


active_scope: ContextVar[RequestScope | None] = ContextVar("request_scope", default=None)
