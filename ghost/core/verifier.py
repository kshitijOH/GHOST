"""Deterministic verification of live registry outcomes, without provider calls."""

import json
import re
from collections import Counter
from collections.abc import Mapping
from decimal import Decimal
from fractions import Fraction
from typing import Protocol
from uuid import UUID

from ghost.core.models import (
    DocumentArtifact,
    ExcelArtifact,
    FailureReason, OutputRef, Record, Task, VerificationResult, VerificationStatus,
)
from ghost.integrations.google_gmail import GmailSend, MailReceipt
from ghost.integrations.google_sheets import SheetReceipt, SheetExport
from ghost.tools.builtin import Calculation, CalculationResult, TextRequest, TextResult
from ghost.tools.registry import Outcome, ToolRegistry, resolve_reference
from ghost.tools.research import ResearchReport


class SemanticReviewer(Protocol):
    """Future advisory interface. No implementation is called by this verifier."""

    def assess(self, task: Task, output: Record) -> VerificationResult: ...


def _arithmetic(inputs: Calculation) -> int | float:
    """Recompute with exact rationals and round once for float operations."""
    left, right = inputs.left, inputs.right
    integral = type(left) is int and type(right) is int
    a, b = (Fraction(left), Fraction(right)) if integral else (
        Fraction(float(left)), Fraction(float(right))
    )
    match inputs.operation:
        case "add":
            value = a + b
        case "subtract":
            value = a - b
        case "multiply":
            value = a * b
        case "divide":
            return float(a / b)
        case _:
            raise ValueError("Invalid arithmetic operation.")
    return int(value) if integral else float(value)


def _reject_constant(_: str) -> None:
    raise ValueError("Non-finite JSON number.")


def _check_fields(task: Task, data: dict) -> FailureReason | None:
    checks = task.checks
    for key in (*checks.required_fields, *checks.expected_values):
        if key not in data or data[key] is None:
            return "missing_field"
        if isinstance(data[key], (str, list, dict, tuple)) and not data[key]:
            return "empty_output"
    for name, expected in checks.expected_values.items():
        actual = data[name]
        if actual != expected or isinstance(actual, bool) != isinstance(expected, bool):
            return "wrong_value"
    if checks.min_text_length is not None or checks.required_json_fields:
        text = data.get("text")
        minimum = checks.min_text_length or 1
        if not isinstance(text, str) or len(text.strip()) < minimum:
            return "incomplete"
        if checks.required_json_fields:
            try:
                payload = json.loads(
                    text, parse_constant=_reject_constant, parse_float=Decimal
                )
            except (ValueError, RecursionError):
                return "invalid_output"
            if not isinstance(payload, dict):
                return "invalid_output"
            for key in checks.required_json_fields:
                value = payload.get(key)
                if value is None or (isinstance(value, str) and not value.strip()):
                    return "missing_field"
                if isinstance(value, (dict, list)) and not value:
                    return "incomplete"
    return None


def _includes_figures(text: str, figures: dict) -> bool:
    """Numeric coverage only. This cannot verify labels or semantic claims."""
    tokens = re.findall(r"(?<![\w.])[-+]?\d[\d,]*(?:\.\d+)?", text.replace("−", "-"))
    actual = Counter(Decimal(t.replace(",", "")) for t in tokens)
    required = Counter(
        Decimal(str(round(value, 2))) for value in figures.values()
    )
    return required <= actual


class ResultVerifier:
    def __init__(self, registry: ToolRegistry) -> None:
        self._registry = registry

    def _matches_plan(
        self, task: Task, args: dict, prior: Mapping[UUID, Outcome],
    ) -> bool:
        if args.keys() != task.arguments.keys():
            return False
        for key, value in task.arguments.items():
            if isinstance(value, OutputRef):
                if value.task_id not in task.dependencies:
                    return False
                source = prior[value.task_id]
                spec = self._registry.lookup(source.invocation.tool)
                value = resolve_reference(spec, source.output, task.capability, key, value.field)
            # The sole allowed correction preserves the operation and both operands.
            if (
                task.capability == "calculator" and key == "operation"
                and isinstance(value, str) and value.isascii()
            ):
                value = value.lower()
            if type(args[key]) is not type(value) or args[key] != value:
                return False
        return True

    def verify(
        self, task: Task, arguments: dict, outcome: Outcome, *,
        dependencies: Mapping[UUID, VerificationResult] | None = None,
        execution_id: UUID | None = None,
        prior: Mapping[UUID, Outcome] | None = None,
    ) -> VerificationResult:
        """Verify the actual invocation, its resolved inputs and output evidence."""
        call, result = outcome.invocation, outcome.result

        def report(
            reason: FailureReason | None = None, *, uncertain: bool = False
        ) -> VerificationResult:
            status = VerificationStatus.PASSED
            if reason:
                status = (
                    VerificationStatus.INCONCLUSIVE if uncertain
                    else VerificationStatus.FAILED
                )
            return VerificationResult(
                task_id=task.id, invocation_id=call.id, status=status,
                passed=reason is None, reason=reason,
                evidence_refs=(result.output_ref,) if result.output_ref else (),
            )

        if (
            call.task_id != task.id or call.tool != task.capability
            or call.id != result.invocation_id
            or (execution_id is not None and execution_id != call.execution_id)
        ):
            return report("mismatched_result")
        for dep in task.dependencies:
            proof = (dependencies or {}).get(dep)
            source = (prior or {}).get(dep)
            if (
                not proof or proof.task_id != dep or not proof.passed
                or not source or source.invocation.execution_id != call.execution_id
                or source.invocation.task_id != dep or not source.result.success
                or source.output is None or proof.invocation_id != source.invocation.id
                or source.result.output_ref not in proof.evidence_refs
            ):
                return report("dependency")
        if not result.success:
            return report(result.error or "execution_failed")
        if outcome.output is None or result.output_ref is None:
            return report("empty_output")
        try:
            if not self._matches_plan(task, arguments, prior or {}):
                return report("mismatched_result")
            spec = self._registry.lookup(call.tool)
            inputs = spec.input_schema.model_validate(arguments, strict=True)
        except LookupError:
            return report("unknown_tool")
        except (ValueError, TypeError, ArithmeticError):
            return report("invalid_input")
        try:
            output = spec.output_schema.model_validate(outcome.output, strict=True)
            data = output.model_dump(mode="python")
            if not data:
                return report("empty_output")
            problem = _check_fields(task, data)
            if problem:
                return report(problem)
            if call.tool == "calculator":
                if not isinstance(inputs, Calculation) or not isinstance(
                    output, CalculationResult
                ):
                    return report("invalid_output")
                expected = _arithmetic(inputs)
                if type(output.value) is not type(expected) or output.value != expected:
                    return report("wrong_value")
            elif call.tool in {"word", "pdf"}:
                kind = "docx" if call.tool == "word" else "pdf"
                if (not isinstance(output, DocumentArtifact) or output.task_id != task.id
                        or output.filename != inputs.filename or not output.size_bytes
                        or output.file_type != kind or (kind == "pdf" and not output.page_count)
                        or output.relative_path != f"outputs/{task.id.hex}/{inputs.filename}"):
                    return report("mismatched_result")
            elif call.tool == "gmail_send":
                if (not isinstance(inputs, GmailSend) or not isinstance(output, MailReceipt)
                        or not output.matches(inputs)):
                    return report("mismatched_result")
            elif call.tool == "sheets_export":
                if (not isinstance(inputs, SheetExport) or not isinstance(output, SheetReceipt)
                        or not output.matches(inputs)):
                    return report("mismatched_result")
            elif call.tool == "excel":
                if (not isinstance(output, ExcelArtifact) or output.task_id != task.id
                        or output.filename != inputs.filename or not output.size_bytes
                        or output.worksheet_count != len(inputs.tables())
                        or output.relative_path != f"outputs/{task.id.hex}/{inputs.filename}"):
                    return report("mismatched_result")
            elif call.tool == "web_research":
                if not isinstance(output, ResearchReport) or output.query != inputs.query:
                    return report("mismatched_result")
                if output.status != "corroborated":
                    return report("semantic_review", uncertain=True)
            elif call.tool == "gemini_text":
                if not isinstance(output, TextResult) or not output.text.strip():
                    return report("empty_output")
                figures = inputs.figures if isinstance(inputs, TextRequest) else {}
                if figures and not _includes_figures(output.text, figures):
                    return report("incomplete")
                if not figures and not (
                    task.checks.expected_values or task.checks.required_json_fields
                    or task.checks.min_text_length or task.checks.required_fields
                ):
                    return report("semantic_review", uncertain=True)
            elif not task.checks.expected_values:
                return report("unsupported_check", uncertain=True)
            if task.checks.semantic_review:
                return report("semantic_review", uncertain=True)
        except (ValueError, TypeError, ArithmeticError):
            return report("invalid_output")
        return report()
