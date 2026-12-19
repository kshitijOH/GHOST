"""Reserve a hosted provider attempt before transport. Never refund uncertain calls."""

from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from uuid import UUID

from psycopg.errors import RaiseException

from ghost.core.budget import LimitReached
from ghost.memory.backend import BackendUnavailable, connect_writer
from ghost.memory.history import Claim


class DailyLimitReached(LimitReached):
    """The database explicitly rejected a quota increment."""


@dataclass(frozen=True)
class DailyUsage:
    day: date
    gemini_user: int
    gemini_project: int
    tavily_user: int
    tavily_project: int

    def counts(self, provider: str) -> tuple[int, int, int, int]:
        if provider == "gemini":
            return self.gemini_user, 4, self.gemini_project, 12
        if provider == "tavily":
            return self.tavily_user, 2, self.tavily_project, 6
        raise ValueError("Unknown provider.")

    def exhausted(self, provider: str) -> str | None:
        user, cap, project, total = self.counts(provider)
        # Match the reservation function's project-first lock order.
        if project >= total:
            return "project"
        if user >= cap:
            return "user"
        return None

    @property
    def reset(self) -> date:
        return self.day + timedelta(days=1)


def daily_usage(owner: UUID) -> DailyUsage | None:
    """Server-only read. The dashboard supplies its verified actor, never a widget value."""
    try:
        with connect_writer() as connection:
            with connection.transaction(), connection.cursor() as cursor:
                cursor.execute("SET TRANSACTION READ ONLY")
                cursor.execute("SET LOCAL statement_timeout = '5s'")
                cursor.execute("SET LOCAL ROLE ghost_finalizer")
                cursor.execute("SELECT * FROM ghost_private.daily_provider_usage(%s)", (owner,))
                row, = cursor.fetchall()
                snapshot = DailyUsage(*row)
                if snapshot.day != datetime.now(UTC).date():
                    return None
                for provider in ("gemini", "tavily"):
                    user, cap, project, total = snapshot.counts(provider)
                    if (type(user) is not int or type(project) is not int
                            or not 0 <= user <= min(cap, project) or project > total):
                        return None
                return snapshot
    except BackendUnavailable:
        return None


def reserve(claim: Claim, provider: str) -> None:
    denied = False
    try:
        with connect_writer() as connection:
            with connection.transaction(), connection.cursor() as cursor:
                cursor.execute("SET LOCAL statement_timeout = '5s'")
                cursor.execute("SET LOCAL ROLE ghost_finalizer")
                try:
                    cursor.execute(
                        "SELECT ghost_private.reserve_provider_request(%s, %s, %s)",
                        (claim.owner, claim.execution, provider),
                    )
                except RaiseException as exc:
                    denied = exc.diag.message_primary == "Quota exhausted"
                    raise  # Keep the original transaction rollback.

                if cursor.fetchone() != (True,):
                    raise BackendUnavailable
        # Connection and transaction must have exited successfully before dispatch.
    except BackendUnavailable:
        if denied:
            raise DailyLimitReached("Daily allowance exhausted.") from None
        raise LimitReached("Hosted reservation failed.") from None
