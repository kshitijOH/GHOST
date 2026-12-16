"""Validated content and trusted data flow shared by Word and PDF."""

import re
from typing import Self
from uuid import UUID

from pydantic import Field, StrictBool, StrictFloat, StrictInt, field_validator, model_validator

from ghost.config import OUTPUT_DIR
from ghost.core.models import DocumentArtifact, Record, Text
from ghost.tools.artifacts import save
from ghost.tools.registry import ToolRegistry, ToolSpec
from ghost.tools.research import ResearchReport

Number = StrictInt | StrictFloat


class Table(Record):
    headers: list[Text] = Field(min_length=1, max_length=6)
    rows: list[list[Text | Number]] = Field(min_length=1, max_length=500)

    @model_validator(mode="after")
    def check_rows(self) -> Self:
        if (any(len(row) != len(self.headers) for row in self.rows)
                or any(len(h) > 60 for h in self.headers)
                or any(len(str(v)) > 300 for row in self.rows for v in row)):
            raise ValueError("Invalid document table.")
        return self

    def grid(self) -> list[list[str]]:
        return [self.headers, *[[str(v) for v in row] for row in self.rows]]


class Section(Record):
    heading: Text
    paragraphs: list[Text] = Field(default_factory=list, max_length=50)
    bullets: list[Text] = Field(default_factory=list, max_length=50)
    numbered: list[Text] = Field(default_factory=list, max_length=50)
    tables: list[Table] = Field(default_factory=list, max_length=5)
    page_break: StrictBool = False


class Content(Record):
    title: Text
    subtitle: Text | None = None
    executive_summary: Text | None = None
    sections: list[Section] = Field(default_factory=list, max_length=30)
    conclusions: Text | None = None
    recommendations: list[Text] = Field(default_factory=list, max_length=50)

    @model_validator(mode="after")
    def bounds(self) -> Self:
        encoded = self.model_dump_json()
        if (len(encoded) > 100_000 or len(self.title) > 150
                or any(len(s.heading) > 120 or not (
                    s.paragraphs or s.bullets or s.numbered or s.tables
                ) for s in self.sections)
                or sum(len(t.rows) for s in self.sections for t in s.tables) > 1000
                or re.search(r"\[S\d+\]|https?://", encoded, re.I)):
            raise ValueError("Invalid content. Source references require research.")
        return self


class DocumentRequest(Record):
    filename: Text = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]{0,119}\.(docx|pdf)$")
    content: Content = Field(repr=False)
    research: ResearchReport | None = Field(default=None, repr=False)
    value: Number | None = None

    @field_validator("content", mode="before")
    @classmethod
    def decode(cls, value):
        if isinstance(value, str):
            if len(value) > 100_000:
                raise ValueError("Document too large.")
            return Content.model_validate_json(value, strict=True)
        return value

    @field_validator("research", mode="before")
    @classmethod
    def require_report(cls, value):
        if value is not None and not isinstance(value, ResearchReport):
            raise ValueError("Expected research dependency.")
        return value

    @model_validator(mode="after")
    def check(self) -> Self:
        c = self.content
        if self.research and self.research.status != "corroborated":
            raise ValueError("Unverified dependency.")
        if not (c.sections or c.executive_summary or c.conclusions or c.recommendations
                or self.research or self.value is not None):
            raise ValueError("Empty document.")
        return self

    def blocks(self):
        c = self.content
        yield "Title", c.title
        if c.subtitle:
            yield "Subtitle", c.subtitle
        if c.executive_summary:
            yield "Heading 1", "Executive summary"
            yield "Normal", c.executive_summary
        for section in c.sections:
            if section.page_break:
                yield "Break", ""
            yield "Heading 1", section.heading
            for text in section.paragraphs:
                yield "Normal", text
            for text in section.bullets:
                yield "List Bullet", text
            for i, text in enumerate(section.numbered, 1):
                yield "Number", f"{i}. {text}"
            for table in section.tables:
                yield "Table", table.grid()
        if self.value is not None:
            yield "Heading 1", "Calculation"
            yield "Normal", str(self.value)
        if self.research:
            report = self.research
            yield "Heading 1", "Research findings"
            yield "Heading 2", report.query
            yield "Normal", f"Assessment: {report.status}. {report.limitations}"
            for finding in report.findings:
                yield "Normal", f"[{finding.source_id}] {finding.answer} — {finding.quote}"
        if c.conclusions:
            yield "Heading 1", "Conclusions"
            yield "Normal", c.conclusions
        if c.recommendations:
            yield "Heading 1", "Recommendations"
            for item in c.recommendations:
                yield "List Bullet", item
        if self.research:
            yield "Heading 1", "Sources"
            cited = {f.source_id for f in self.research.findings}
            for source in self.research.sources:
                if source.id in cited:
                    yield "Link", (f"[{source.id}] {source.title}", source.url)


def register_documents(registry: ToolRegistry) -> None:
    from ghost.tools import pdf, word

    def writer(module, extension):
        def generate(data: DocumentRequest, task_id: UUID) -> DocumentArtifact:
            if not data.filename.endswith("." + extension):
                raise ValueError("Wrong extension.")
            payload = module.render(data)
            pages = None

            def inspect(raw: bytes) -> None:
                nonlocal pages
                pages = module.verify(data, raw)

            digest = save(OUTPUT_DIR, task_id, data.filename, payload, inspect)
            return DocumentArtifact(
                task_id=task_id, filename=data.filename, file_type=extension,
                relative_path=f"outputs/{task_id.hex}/{data.filename}",
                size_bytes=len(payload), page_count=pages, sha256=digest,
            )
        return generate

    for name, module, extension in (("word", word, "docx"), ("pdf", pdf, "pdf")):
        registry.register(ToolSpec(
            name=name, category="documents", available=True, requires_approval=False,
            description=f"Write and reopen a local .{extension} report from supplied "
                        "content, verified research or a calculator value.",
            input_schema=DocumentRequest, output_schema=DocumentArtifact,
            side_effect="local", pass_task_id=True,
        ), writer(module, extension))
