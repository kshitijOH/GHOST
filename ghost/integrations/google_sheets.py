"""Session-bound Sheets adapter. Each reviewed execution can dispatch once."""

from contextlib import contextmanager
from hashlib import sha256
from secrets import randbelow
from threading import Lock
from time import monotonic
from uuid import UUID

from httpx import Client
from pydantic import Field

from ghost.core.budget import RequestBudget, active_scope
from ghost.core.models import Record, utc_now
from ghost.integrations.google_actions import DRIVE_FILE, GoogleConnection, SheetExport
from ghost.integrations.google_oauth import GoogleSession
from ghost.tools.registry import ApprovalChallenge, ToolSpec

_BASE = "https://sheets.googleapis.com/v4/spreadsheets"
_META = "spreadsheetId,properties(title),sheets(properties(sheetId,title))"
_GRID = _META[:-1] + ",data(startRow,startColumn,rowData(values(userEnteredValue))))"


class SheetReceipt(Record):
    spreadsheet_id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,200}$", repr=False)
    tab_id: int = Field(strict=True, gt=0, lt=2**31)
    digest: str = Field(pattern=r"^[a-f0-9]{64}$", repr=False)

    def matches(self, action: SheetExport) -> bool:
        return ((not action.spreadsheet_id or self.spreadsheet_id == action.spreadsheet_id)
                and self.digest == sha256(action.model_dump_json().encode()).hexdigest())


SHEETS = ToolSpec(
    name="sheets_export", category="spreadsheet", available=True,
    description="Google Sheets: create a spreadsheet with new_title, tab and rows "
                "(rectangular JSON array encoded as one string). Requires approval.",
    input_schema=SheetExport, output_schema=SheetReceipt, side_effect="external_write",
    requires_approval=True, pass_task_id=True, request_timeout_ms=10000,
)


def _cell(value):
    key = {bool: "boolValue", str: "stringValue", int: "numberValue", float: "numberValue"}
    return {"userEnteredValue": {key[type(value)]: value}}


def _check(condition):
    if not condition:
        raise ValueError("Sheets response unconfirmed.")


def a1_extent(rows) -> str:
    column, last = len(rows[0]), ""
    while column:
        column, digit = divmod(column - 1, 26)
        last = chr(65 + digit) + last
    return f"A1:{last}{len(rows)}"


def _read_grid(data, file_id, title, props):
    _check(data["spreadsheetId"] == file_id and data["properties"]["title"] == title)
    sheet, = data["sheets"]
    _check(sheet["properties"] == props)
    grid, = sheet["data"]
    _check(not grid.get("startRow", 0) and not grid.get("startColumn", 0))
    result = []
    for row in grid["rowData"]:
        values = []
        for cell in row["values"]:
            (key, value), = cell["userEnteredValue"].items()
            _check(type(value) in (bool, int, float, str) and
                   _cell(value)["userEnteredValue"] == {key: value})
            values.append(value)
        result.append(values)
    return result


class Sheets:
    def __init__(self, google: GoogleSession):
        self.google = google
        self._lock = Lock()
        self._files = {}
        self._latest = None
        self._permit = None
        self._used = set()
        self._next = 0.0
        self.reads, self.writes = RequestBudget(2), RequestBudget(1)

    def available(self) -> bool:
        account = self.google.connection
        return bool(account and DRIVE_FILE in account.capabilities)

    def destinations(self) -> dict[str, str]:
        account = self.google.connection
        return {key: title for key, (owner, title) in self._files.copy().items()
                if owner == account}

    def title(self, key: str) -> str:
        return self.destinations()[key]

    def arm(self, account: GoogleConnection, proposal: ApprovalChallenge) -> None:
        """Only called by the trusted reviewer after consuming the human decision."""
        with self._lock:
            self._permit = (account, proposal)

    def disarm(self) -> None:
        with self._lock:
            self._permit = None

    def export(self, action: SheetExport, task_id: UUID) -> SheetReceipt:
        with self._lock:
            permit, self._permit = self._permit, None
            if not permit:
                raise PermissionError
            account, proposal = permit
            call = proposal.invocation
            if (call.tool != SHEETS.name or call.task_id != task_id
                    or proposal.arguments_json != action.model_dump_json()
                    or call.execution_id in self._used or monotonic() < self._next):
                raise PermissionError
            self._used.add(call.execution_id)
            self._next = monotonic() + 60
            self.reads, self.writes = RequestBudget(2), RequestBudget(1)
            with self._requests(account, call.requested_at) as request:
                return self._dispatch(request, action, account)

    @contextmanager
    def _requests(self, account, requested=None):
        def request(method, suffix="", **kwargs):
            scope = active_scope.get()
            if scope:
                scope.check_time()
            if (self.google.connection != account or
                    (method == "POST" and (requested is None or not self.reads.remaining
                     or (utc_now() - requested).total_seconds() >= 300))):
                raise PermissionError
            (self.reads if method == "GET" else self.writes).charge()
            response = client.request(method, _BASE + suffix, **kwargs)
            _check(response.status_code == 200)
            return response.json()

        with self.google.feature_access(account, DRIVE_FILE) as token:
            with Client(timeout=10, trust_env=False, follow_redirects=False,
                        headers={"Authorization": "Bearer " + token}) as client:
                yield request

    def read(self, receipt: SheetReceipt) -> list:
        """One explicit read of the latest verified range when budget permits."""
        with self._lock:
            if not self._latest or self._latest[0] != receipt:
                raise PermissionError
            _, account, props, extent = self._latest
            if self.google.connection != account:
                raise PermissionError
            title = self.title(receipt.spreadsheet_id)
            with self._requests(account) as request:
                return self._grid(request, receipt.spreadsheet_id, title, props, extent)

    @staticmethod
    def _grid(request, file_id, title, props, extent):
        quoted = props["title"].replace("'", "''")
        data = request("GET", "/" + file_id, params={
            "fields": _GRID, "ranges": f"'{quoted}'!{extent}",
        })
        return _read_grid(data, file_id, title, props)

    def _dispatch(self, request, action, account):
        file_id = action.spreadsheet_id
        title = action.new_title
        rows = [{"values": [_cell(v) for v in row]} for row in action.rows]
        tab_id = randbelow(2**30) + 1
        props = {"title": action.tab, "sheetId": tab_id}
        if file_id:
            title = self.title(file_id)
            meta = request("GET", "/" + file_id, params={"fields": _META})
            _check(meta["spreadsheetId"] == file_id and meta["properties"]["title"] == title)
            _check(all(s["properties"]["title"].casefold() != action.tab.casefold()
                       for s in meta["sheets"]))
            reply = request("POST", f"/{file_id}:batchUpdate", json={"requests": [
                {"addSheet": {"properties": props}},
                {"updateCells": {"start": {"sheetId": tab_id, "rowIndex": 0, "columnIndex": 0},
                                 "rows": rows, "fields": "userEnteredValue"}},
            ]})
            added, updated = reply["replies"]
            created = added["addSheet"]["properties"]
            _check(reply["spreadsheetId"] == file_id and updated == {})
        else:
            reply = request("POST", params={"fields": _META}, json={
                "properties": {"title": title},
                "sheets": [{"properties": props, "data": [{"rowData": rows}]}],
            })
            file_id = reply["spreadsheetId"]
            _check(reply["properties"]["title"] == title)
            created = reply["sheets"][0]["properties"]
        _check(created["sheetId"] == tab_id and created["title"] == action.tab)
        receipt = SheetReceipt(spreadsheet_id=file_id, tab_id=tab_id,
                               digest=sha256(action.model_dump_json().encode()).hexdigest())
        extent = a1_extent(action.rows)
        actual = self._grid(request, file_id, title, props, extent)
        _check([{"values": [_cell(v) for v in row]} for row in actual] == rows)
        self._latest = (receipt, account, props, extent)
        self._files[file_id] = (account, title)
        return receipt
