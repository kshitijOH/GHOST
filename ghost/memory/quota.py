"""Reserve a hosted provider attempt before transport. Never refund uncertain calls."""

from ghost.core.budget import LimitReached
from ghost.memory.backend import BackendUnavailable, connect_writer
from ghost.memory.history import Claim


def reserve(claim: Claim, provider: str) -> None:
    try:
        with connect_writer() as connection:
            with connection.transaction(), connection.cursor() as cursor:
                cursor.execute("SET LOCAL statement_timeout = '5s'")
                cursor.execute("SET LOCAL ROLE ghost_finalizer")
                cursor.execute(
                    "SELECT ghost_private.reserve_provider_request(%s, %s, %s)",
                    (claim.owner, claim.execution, provider),
                )
                if cursor.fetchone() != (True,):
                    raise BackendUnavailable
        # Connection and transaction must have exited successfully before dispatch.
    except BackendUnavailable:
        raise LimitReached("Hosted quota exhausted or unavailable.") from None
