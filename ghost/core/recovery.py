"""Explicit, bounded recovery rules. No inference, approval or dispatch here."""

from dataclasses import dataclass

from pydantic import Field

from ghost.core.models import (
    FailureCategory as Category,
    FailureReason,
    Record,
    RecoveryDecision as Decision,
)
from ghost.tools.builtin import Calculation
from ghost.tools.registry import ToolSpec


@dataclass(frozen=True)
class Recovery:
    decision: Decision
    arguments: dict | None = None


class RecoveryPolicy(Record):
    max_per_task: int = Field(default=2, ge=0, le=10, strict=True)
    max_total: int = Field(default=4, ge=0, strict=True)

    @staticmethod
    def classify(reason: FailureReason) -> Category:
        match reason:
            case "timeout" | "temporary":
                return Category.TEMPORARY
            case "invalid_input" | "invalid_reference":
                return Category.INVALID_ARGUMENTS
            case ("invalid_extraction" | "invalid_evidence" | "invalid_output" | "empty_output" | "missing_field"
                  | "incomplete" | "wrong_value"):
                return Category.OUTPUT
            case "unavailable" | "unknown_tool":
                return Category.UNSUPPORTED
            case "authentication" | "permission_denied":
                return Category.AUTHENTICATION
            case "quota":
                return Category.QUOTA
            case "approval_required":
                return Category.APPROVAL
            case "semantic_review" | "unsupported_check":
                return Category.SEMANTIC
            case "limit":
                return Category.LIMIT
            case "dependency":
                return Category.DEPENDENCY
            case _:
                return Category.PERMANENT

    def decide(
        self, reason: FailureReason, spec: ToolSpec, arguments: dict, *,
        reviewed: bool, attempts: int, total: int, client_limit: int | None,
    ) -> Recovery:
        category = self.classify(reason)
        if category in (Category.SEMANTIC, Category.OUTPUT):
            return Recovery(Decision.REQUIRED)
        if reviewed or spec.requires_approval or spec.side_effect == "external_write":
            return Recovery(Decision.STOP)
        if category == Category.INVALID_ARGUMENTS:
            repaired = self._repair(spec, arguments)
            if repaired is None:
                return Recovery(Decision.REQUIRED)
            action = Recovery(Decision.CORRECT, repaired)
        elif category == Category.TEMPORARY:
            action = Recovery(Decision.RETRY, arguments)
        else:
            return Recovery(Decision.STOP)
        if (
            attempts >= self.max_per_task or total >= self.max_total
            or (client_limit is not None and attempts + 1 >= client_limit)
        ):
            return Recovery(Decision.EXHAUSTED)
        return action

    @staticmethod
    def _repair(spec: ToolSpec, arguments: dict) -> dict | None:
        """Only canonicalise case of a recognised calculator operation."""
        operation = arguments.get("operation")
        if (
            spec.name != "calculator" or spec.input_schema is not Calculation
            or spec.side_effect != "local" or not isinstance(operation, str)
            or not operation.isascii() or operation.lower() == operation
        ):
            return None
        try:
            return Calculation.model_validate(
                {**arguments, "operation": operation.lower()}, strict=True
            ).model_dump()
        except (ValueError, TypeError, ArithmeticError):
            return None
