"""Generate bounded, local workbooks. Only trusted code authorises formulas."""

from io import BytesIO
from math import isclose
from typing import Literal, Self
from uuid import UUID

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from pydantic import (
    Field, StrictBool, StrictFloat, StrictInt, TypeAdapter, field_validator, model_validator,
)

from ghost.config import OUTPUT_DIR
from ghost.core.models import ExcelArtifact, Record, Text
from ghost.tools.artifacts import MAX_BYTES, save
from ghost.tools.registry import ToolRegistry, ToolSpec
from ghost.tools.research import ResearchReport

Number = StrictInt | StrictFloat
Permissions = frozenset[tuple[str, str, str]]


class Formula(Record):
    function: Literal["SUM", "AVERAGE", "MIN", "MAX"]
    column: StrictInt = Field(ge=1, le=40)
    start: StrictInt = Field(ge=2)
    end: StrictInt = Field(ge=2)

    def expression(self) -> str:
        col = get_column_letter(self.column)
        return f"={self.function}({col}{self.start}:{col}{self.end})"


class Sheet(Record):
    name: Text = Field(max_length=31, pattern=r"^[^\\/:?*\[\]']+$")
    headers: list[Text] = Field(min_length=1, max_length=40)
    rows: list[list[Number | StrictBool | Text | Formula | None]] = Field(
        min_length=1, max_length=2000, repr=False
    )

    @model_validator(mode="after")
    def rectangular(self) -> Self:
        width = len(self.headers)
        if (len(self.name) > 31 or len(set(h.casefold() for h in self.headers)) != width
                or any(len(h) > 120 for h in self.headers)
                or any(len(row) != width for row in self.rows)):
            raise ValueError("Expected distinct short headers and rectangular rows.")
        for i, row in enumerate(self.rows, 2):
            if all(value is None for value in row):
                raise ValueError("Empty row.")
            for value in row:
                if type(value) in (int, float) and not abs(value) < 10**15:
                    raise ValueError("Unsafe spreadsheet number.")
                if isinstance(value, Formula):
                    if (not value.start <= value.end < i or value.column > width
                            or any(type(r[value.column-1]) not in (int, float)
                                   for r in self.rows[value.start-2:value.end-1])):
                        raise ValueError("Expected preceding numeric cells.")
        return self


class ExcelRequest(Record):
    filename: Text = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]{0,119}\.xlsx$")
    sheets: list[Sheet] = Field(default_factory=list, max_length=8, repr=False)
    summary: Sheet | None = None
    research: ResearchReport | None = Field(default=None, repr=False)
    value: Number | None = None

    @field_validator("sheets", "summary", mode="before")
    @classmethod
    def decode(cls, value, info):
        # Plans carry scalar literals. Direct callers can use native structures.
        if isinstance(value, str):
            if len(value) > 1_000_000:
                raise ValueError("Table input too large.")
            schema = list[Sheet] if info.field_name == "sheets" else Sheet
            return TypeAdapter(schema).validate_json(value, strict=True)
        return value

    @field_validator("research", mode="before")
    @classmethod
    def trusted_report(cls, value):
        if value is not None and not isinstance(value, ResearchReport):
            raise ValueError("Expected a verified research result.")
        return value

    def tables(self) -> list[Sheet]:
        tables = ([self.summary] if self.summary else []) + self.sheets
        if self.value is not None:
            tables.append(Sheet(name="Calculation", headers=["Value"], rows=[[self.value]]))
        if self.research:
            if self.research.status != "corroborated":
                raise ValueError("Unverified report.")
            index = {s.id: s for s in self.research.sources}
            tables.append(Sheet(
                name="Sources", headers=["Source", "Title", "URL", "Answer", "Evidence"],
                rows=[[f.source_id, index[f.source_id].title, index[f.source_id].url,
                       f.answer, f.quote] for f in self.research.findings],
            ))
        return tables

    @model_validator(mode="after")
    def bounds(self) -> Self:
        tables = self.tables()
        if (not 1 <= len(tables) <= 10
                or len({s.name.casefold() for s in tables}) != len(tables)
                or sum(len(s.headers) * len(s.rows) for s in tables) > 20_000
                or sum(len(s.model_dump_json()) for s in tables) > 1_000_000):
            raise ValueError("Invalid workbook size or duplicate sheets.")
        return self


def _link(data: ExcelRequest, sheet: Sheet, row: int, col: int) -> bool:
    return bool(data.research and sheet.name == "Sources" and row > 1 and col == 3)


def render(data: ExcelRequest, authorised: Permissions) -> bytes:
    book = Workbook()
    book.remove(book.active)
    for table in data.tables():
        ws = book.create_sheet(table.name)
        ws.freeze_panes = "A2"
        ws.sheet_view.showGridLines = False
        widths = [12] * len(table.headers)
        for r, row in enumerate([table.headers, *table.rows], 1):
            height = 1
            for c, value in enumerate(row, 1):
                cell = ws.cell(r, c)
                if isinstance(value, Formula):
                    expression = value.expression()
                    if (table.name, cell.coordinate, expression) not in authorised:
                        raise ValueError("Unapproved formula.")
                    cell.value = expression
                else:
                    cell.value = value
                    if isinstance(value, str):
                        cell.data_type = "s"
                link = _link(data, table, r, c)
                if link:
                    cell.hyperlink = value
                if isinstance(value, Formula) or type(value) in (float, int):
                    cell.number_format = "#,##0" if type(value) is int else "#,##0.00######"
                cell.font = Font(name="Calibri", size=11, bold=r == 1,
                                 color="FFFFFF" if r == 1 else "006BB3" if link else "19344D",
                                 underline="single" if link else None)
                shade = "123B57" if r == 1 else "E9F4F6" if r % 2 == 0 else "FFFFFF"
                cell.fill = PatternFill("solid", fgColor=shade)
                cell.alignment = Alignment(vertical="center", wrap_text=True)
                length = len(str(cell.value))
                widths[c-1] = max(widths[c-1], min(length + 4, 55))
                height = max(height, length // 50 + 1)
            ws.row_dimensions[r].height = min(300, 18 * height + 10)
        for col, width in enumerate(widths, 1):
            ws.column_dimensions[get_column_letter(col)].width = width
        ws.auto_filter.ref = ws.dimensions
    stream = BytesIO()
    book.save(stream)
    if stream.tell() > MAX_BYTES:
        raise ValueError("Workbook too large.")
    return stream.getvalue()


def verify(data: ExcelRequest, payload: bytes) -> None:
    book = load_workbook(BytesIO(payload), data_only=False)
    tables = data.tables()
    if book.sheetnames != [t.name for t in tables]:
        raise ValueError("Unexpected sheets.")
    for ws, table in zip(book, tables):
        if (ws.max_row, ws.max_column) != (len(table.rows)+1, len(table.headers)):
            raise ValueError("Unexpected worksheet dimensions.")
        for r, row in enumerate([table.headers, *table.rows], 1):
            for c, expected in enumerate(row, 1):
                cell = ws.cell(r, c)
                formula = isinstance(expected, Formula)
                if formula:
                    expected = expected.expression()
                matches = cell.value == expected
                if type(expected) is float and type(cell.value) in (int, float):
                    # XLSX decimal encoding can round the final binary float digit.
                    matches = isclose(expected, cell.value, rel_tol=1e-15)
                if (not matches or (cell.data_type == "f") != formula
                        or isinstance(expected, bool) != isinstance(cell.value, bool)
                        or (cell.hyperlink.target if cell.hyperlink else None)
                        != (expected if _link(data, table, r, c) else None)):
                    raise ValueError("Workbook cell mismatch.")
    book.close()


def write(data: ExcelRequest, task_id: UUID, authorised: Permissions) -> ExcelArtifact:
    data = ExcelRequest.model_validate(data, strict=True)
    if not isinstance(task_id, UUID):
        raise ValueError("Invalid task ID.")
    payload = render(data, authorised)
    digest = save(OUTPUT_DIR, task_id, data.filename, payload, lambda raw: verify(data, raw))
    return ExcelArtifact(task_id=task_id, filename=data.filename, sha256=digest,
                         relative_path=f"outputs/{task_id.hex}/{data.filename}",
                         size_bytes=len(payload), worksheet_count=len(data.tables()))


def register_excel(registry: ToolRegistry, authorised: Permissions) -> None:
    registry.register(ToolSpec(
        name="excel", category="documents", available=True,
        description="Create a local XLSX workbook from supplied tables, a calculation "
                    "or a verified research report. No invented values or links.",
        input_schema=ExcelRequest, output_schema=ExcelArtifact, side_effect="local",
        requires_approval=False, pass_task_id=True,
    ), lambda data, task_id: write(data, task_id, authorised))
