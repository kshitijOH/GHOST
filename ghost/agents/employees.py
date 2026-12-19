"""Trusted employee policy. No provider calls, mutable session or delegation."""

import re
from types import MappingProxyType
from typing import Literal, get_args

from pydantic import Field

from ghost.core.models import EmployeeId, ExecutionPlan, Record, Text

ToolName = Literal["web_research", "calculator", "excel", "word", "pdf", "gemini_text", "sheets_export", "gmail_send"]


class EmployeeProfile(Record):
    id: EmployeeId
    name: Text
    instructions: Text
    allowed_tools: frozenset[ToolName] = Field(min_length=1)
    quality_criteria: tuple[Text, ...] = Field(min_length=1)


def _registry(*profiles: EmployeeProfile):
    indexed = {profile.id: profile for profile in profiles}
    if len(indexed) != len(profiles) or set(indexed) != set(get_args(EmployeeId)):
        raise ValueError("Expected exactly one profile per employee.")
    return MappingProxyType(indexed)


EMPLOYEES = _registry(
    EmployeeProfile(
        id="research_analyst", name="Research Analyst",
        instructions="Investigate public facts using web evidence. Preserve citations.",
        allowed_tools={"web_research"},
        quality_criteria=("Cite retrieved sources.", "Identify conflicts and uncertainty."),
    ),
    EmployeeProfile(
        id="data_analyst", name="Data Analyst",
        instructions="Analyse supplied figures, compare values and prepare spreadsheets.",
        allowed_tools={"calculator", "excel", "gemini_text", "sheets_export"},
        quality_criteria=("Use calculator results for arithmetic.", "Preserve units and precision."),
    ),
    EmployeeProfile(
        id="document_specialist", name="Document Specialist",
        instructions="Organise supplied content into readable reports and documents.",
        allowed_tools={"word", "pdf", "gemini_text"},
        quality_criteria=("Preserve supplied facts.", "Check requested formats and structure."),
    ),
    EmployeeProfile(
        id="executive_assistant", name="Executive Assistant",
        instructions="Coordinate general and cross-functional work in one dependency-aware plan.",
        allowed_tools=frozenset(get_args(ToolName)),
        quality_criteria=("Reuse verified outputs.", "Track every requested deliverable."),
    ),
)


def employee(employee_id: str) -> EmployeeProfile:
    if not isinstance(employee_id, str) or employee_id not in EMPLOYEES:
        raise ValueError("Unknown employee ID.")
    return EMPLOYEES[employee_id]


_SIGNALS = {
    "research_analyst": r"research|investigate|sources?|citations?|cite|evidence|web|internet",
    "data_analyst": (
        r"calculat\w*|compare|comparisons?|excel|xlsx|spreadsheets?|arithmetic|statistics|"
        r"data analysis|analy[sz]e (?:the )?data|sum|multiply|divide|subtract|addition"
    ),
    "document_specialist": r"word|docx|pdfs?|documents?|reports?|briefings?|memos?",
}


def select_employee(objective: str, requested: str = "auto") -> EmployeeProfile:
    if requested != "auto":
        return employee(requested)
    matches = [key for key, pattern in _SIGNALS.items()
               if re.search(rf"\b(?:{pattern})\b", objective, re.I)]
    return employee(matches[0] if len(matches) == 1 else "executive_assistant")


def bind_plan(plan: ExecutionPlan, employee_id: EmployeeId | None) -> ExecutionPlan:
    """Validate both supplied and generated tasks against the trusted selection."""
    profile = employee(employee_id) if employee_id is not None else None
    tasks = []
    for task in plan.tasks:
        if task.employee_id is not None and task.employee_id != employee_id:
            raise ValueError("Task employee mismatch.")
        if profile and task.capability not in profile.allowed_tools:
            raise ValueError("Tool outside employee permissions.")
        tasks.append(task if task.employee_id == employee_id else
                     task.model_copy(update={"employee_id": employee_id}))
    return plan.model_copy(update={"tasks": tuple(tasks)})
