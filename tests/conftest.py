"""Shared fixtures: exact 9-table Supabase schema (SQLite) & realistic gspread mocks."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import Engine, create_engine, text

from tally_sheets_sync.db import create_readonly_engine

SCHEMA_DDL = """
CREATE TABLE companies (
    id INTEGER PRIMARY KEY,
    guid TEXT,
    name TEXT NOT NULL,
    formal_name TEXT,
    books_from DATE,
    currency_symbol TEXT DEFAULT '₹',
    gstin TEXT,
    state TEXT,
    last_mst_alter_id INTEGER DEFAULT 0,
    last_vch_alter_id INTEGER DEFAULT 0,
    last_sync_at TIMESTAMP,
    is_active BOOLEAN DEFAULT TRUE
);

CREATE TABLE account_groups (
    id INTEGER PRIMARY KEY,
    company_id INTEGER NOT NULL,
    name TEXT NOT NULL,
    parent_name TEXT,
    primary_group TEXT,
    top_group TEXT,
    nature TEXT,
    is_revenue BOOLEAN DEFAULT FALSE,
    affects_gross_profit BOOLEAN DEFAULT FALSE,
    hierarchy_path TEXT
);

CREATE TABLE ledgers (
    id INTEGER PRIMARY KEY,
    company_id INTEGER NOT NULL,
    name TEXT NOT NULL,
    parent_group_name TEXT,
    primary_group TEXT,
    top_group TEXT,
    nature TEXT,
    is_revenue BOOLEAN DEFAULT FALSE,
    affects_gross_profit BOOLEAN DEFAULT FALSE,
    is_cash_or_bank BOOLEAN DEFAULT FALSE,
    is_debtor BOOLEAN DEFAULT FALSE,
    is_creditor BOOLEAN DEFAULT FALSE,
    is_gst_ledger BOOLEAN DEFAULT FALSE,
    opening_balance NUMERIC DEFAULT 0,
    credit_period_days INTEGER DEFAULT 0,
    gstin TEXT,
    phone TEXT,
    state TEXT
);

CREATE TABLE vouchers (
    id INTEGER PRIMARY KEY,
    company_id INTEGER NOT NULL,
    guid TEXT,
    alter_id INTEGER DEFAULT 0,
    voucher_date DATE NOT NULL,
    voucher_type TEXT,
    base_voucher_type TEXT,
    voucher_number TEXT,
    reference TEXT,
    party_ledger_name TEXT,
    narration TEXT,
    total_amount NUMERIC DEFAULT 0,
    is_cancelled BOOLEAN DEFAULT FALSE,
    is_optional BOOLEAN DEFAULT FALSE,
    is_postdated BOOLEAN DEFAULT FALSE,
    is_deleted BOOLEAN DEFAULT FALSE
);

CREATE TABLE voucher_ledger_entries (
    id INTEGER PRIMARY KEY,
    company_id INTEGER NOT NULL,
    voucher_id INTEGER NOT NULL,
    voucher_date DATE NOT NULL,
    ledger_id INTEGER,
    ledger_name TEXT NOT NULL,
    amount NUMERIC NOT NULL,
    debit_amount NUMERIC DEFAULT 0,
    credit_amount NUMERIC DEFAULT 0,
    is_party_ledger BOOLEAN DEFAULT FALSE,
    cost_centre TEXT
);

CREATE TABLE bill_allocations (
    id INTEGER PRIMARY KEY,
    company_id INTEGER NOT NULL,
    voucher_id INTEGER NOT NULL,
    ledger_entry_id INTEGER,
    ledger_id INTEGER,
    voucher_date DATE NOT NULL,
    bill_name TEXT,
    bill_type TEXT,
    amount NUMERIC NOT NULL,
    credit_period_days INTEGER DEFAULT 0,
    due_date DATE
);

CREATE TABLE stock_items (
    id INTEGER PRIMARY KEY,
    company_id INTEGER NOT NULL,
    name TEXT NOT NULL,
    parent_name TEXT,
    base_unit TEXT,
    opening_qty NUMERIC DEFAULT 0,
    opening_value NUMERIC DEFAULT 0,
    closing_qty NUMERIC DEFAULT 0,
    closing_rate NUMERIC DEFAULT 0,
    closing_value NUMERIC DEFAULT 0,
    hsn_code TEXT,
    gst_rate NUMERIC DEFAULT 0
);

CREATE TABLE stock_snapshots (
    id INTEGER PRIMARY KEY,
    company_id INTEGER NOT NULL,
    as_of_date DATE NOT NULL,
    opening_stock_value NUMERIC DEFAULT 0,
    closing_stock_value NUMERIC DEFAULT 0
);

CREATE TABLE voucher_inventory_entries (
    id INTEGER PRIMARY KEY,
    company_id INTEGER NOT NULL,
    voucher_id INTEGER NOT NULL,
    voucher_date DATE NOT NULL,
    stock_item_id INTEGER,
    stock_item_name TEXT NOT NULL,
    godown_name TEXT,
    is_inward BOOLEAN DEFAULT FALSE,
    quantity NUMERIC DEFAULT 0,
    unit TEXT,
    rate NUMERIC DEFAULT 0,
    amount NUMERIC DEFAULT 0,
    discount_pct NUMERIC DEFAULT 0
);
"""


def init_test_db(db_path: Path) -> tuple[Engine, Engine]:
    """Create a SQLite DB with exact 9-table Supabase schema; return (writer_engine, readonly_engine)."""
    url = f"sqlite:///{db_path.as_posix()}"
    seed_engine = create_engine(url, future=True)
    with seed_engine.begin() as conn:
        for stmt in SCHEMA_DDL.strip().split(";"):
            s = stmt.strip()
            if s:
                conn.execute(text(s))
    ro_engine = create_readonly_engine(url)
    return seed_engine, ro_engine


@pytest.fixture()
def tally_db(tmp_path: Path):
    """Yield (seed_engine, readonly_engine) backed by a temporary SQLite file."""
    seed_engine, ro_engine = init_test_db(tmp_path / "supabase_mock.db")
    try:
        yield seed_engine, ro_engine
    finally:
        ro_engine.dispose()
        seed_engine.dispose()


class FakeSpreadsheet:
    """In-memory mock of `gspread.Spreadsheet` tracking all batch API calls and payloads."""

    def __init__(
        self,
        sheet_id: str,
        title: str = "Tally Company Sheet",
        initial_tabs: list[str] | None = None,
        writable: bool = True,
    ) -> None:
        self.id = sheet_id
        self.title = title
        self.writable = writable
        self._next_sheet_id = 100
        self._next_protected_id = 5000
        self.sheets: dict[str, dict[str, Any]] = {}
        for idx, tab_name in enumerate(initial_tabs or ["Sheet1"]):
            sid = self._next_sheet_id
            self._next_sheet_id += 1
            self.sheets[tab_name] = {
                "properties": {
                    "sheetId": sid,
                    "title": tab_name,
                    "index": idx,
                    "gridProperties": {"rowCount": 1000, "columnCount": 26, "frozenRowCount": 0},
                },
                "conditionalFormats": [],
                "merges": [],
                "protectedRanges": [],
            }
        self.written_ranges: dict[str, list[list[Any]]] = {}
        self.batch_update_calls: list[list[dict[str, Any]]] = []
        self.values_batch_calls: list[dict[str, Any]] = []
        self.values_get_calls: list[str] = []
        self.metadata_calls: int = 0
        self.cell_overrides: dict[str, list[list[Any]]] = {}

    def fetch_sheet_metadata(self, params: dict[str, Any] | None = None) -> dict[str, Any]:
        self.metadata_calls += 1
        return {
            "properties": {"title": self.title},
            "sheets": sorted(
                self.sheets.values(),
                key=lambda s: s["properties"]["index"],
            ),
        }

    def values_get(self, range_name: str) -> dict[str, Any]:
        self.values_get_calls.append(range_name)
        if range_name in self.cell_overrides:
            return {"values": self.cell_overrides[range_name]}
        return {"values": []}

    def values_batch_get(self, ranges: list[str]) -> dict[str, Any]:
        self.values_get_calls.extend(ranges)
        return {
            "valueRanges": [
                {"range": rng, "values": self.cell_overrides.get(rng, [])}
                for rng in ranges
            ]
        }

    def batch_update(self, body: dict[str, Any]) -> dict[str, Any]:
        if not self.writable:
            raise PermissionError("403 PERMISSION_DENIED: The caller does not have permission")
        reqs = list(body.get("requests", []))
        self.batch_update_calls.append(reqs)
        replies: list[dict[str, Any]] = []

        for req in reqs:
            if "addSheet" in req:
                props = dict(req["addSheet"]["properties"])
                sid = self._next_sheet_id
                self._next_sheet_id += 1
                props["sheetId"] = sid
                self.sheets[props["title"]] = {
                    "properties": props,
                    "conditionalFormats": [],
                    "merges": [],
                    "protectedRanges": [],
                }
                replies.append({"addSheet": {"properties": props}})
            elif "addProtectedRange" in req:
                pr = dict(req["addProtectedRange"]["protectedRange"])
                pr_id = self._next_protected_id
                self._next_protected_id += 1
                pr["protectedRangeId"] = pr_id
                sid = pr["range"]["sheetId"]
                for info in self.sheets.values():
                    if info["properties"]["sheetId"] == sid:
                        info.setdefault("protectedRanges", []).append(pr)
                        break
                replies.append({"addProtectedRange": {"protectedRange": pr}})
            elif "deleteProtectedRange" in req:
                del_pr_id = req["deleteProtectedRange"]["protectedRangeId"]
                for info in self.sheets.values():
                    info["protectedRanges"] = [
                        p for p in info.get("protectedRanges", []) if p.get("protectedRangeId") != del_pr_id
                    ]
                replies.append({})
            elif "deleteSheet" in req:
                del_sid = req["deleteSheet"]["sheetId"]
                for name, info in list(self.sheets.items()):
                    if info["properties"]["sheetId"] == del_sid:
                        del self.sheets[name]
                        break
                replies.append({})
            elif "addConditionalFormatRule" in req:
                rule = req["addConditionalFormatRule"]["rule"]
                sid = rule["ranges"][0]["sheetId"]
                for info in self.sheets.values():
                    if info["properties"]["sheetId"] == sid:
                        info["conditionalFormats"].append(rule)
                        break
                replies.append({})
            elif "deleteConditionalFormatRule" in req:
                sid = req["deleteConditionalFormatRule"]["sheetId"]
                idx = req["deleteConditionalFormatRule"]["index"]
                for info in self.sheets.values():
                    if info["properties"]["sheetId"] == sid and idx < len(info["conditionalFormats"]):
                        info["conditionalFormats"].pop(idx)
                        break
                replies.append({})
            elif "mergeCells" in req:
                rng = req["mergeCells"]["range"]
                sid = rng["sheetId"]
                for info in self.sheets.values():
                    if info["properties"]["sheetId"] == sid:
                        info["merges"].append(rng)
                        break
                replies.append({})
            elif "unmergeCells" in req:
                rng = req["unmergeCells"]["range"]
                sid = rng["sheetId"]
                for info in self.sheets.values():
                    if info["properties"]["sheetId"] == sid:
                        info["merges"] = [m for m in info["merges"] if m != rng]
                        break
                replies.append({})
            elif "updateSheetProperties" in req:
                props = req["updateSheetProperties"]["properties"]
                sid = props["sheetId"]
                for info in self.sheets.values():
                    if info["properties"]["sheetId"] == sid:
                        if "index" in props:
                            info["properties"]["index"] = props["index"]
                        if "gridProperties" in props:
                            info["properties"]["gridProperties"].update(props["gridProperties"])
                        break
                replies.append({})
            else:
                replies.append({})

        return {"spreadsheetId": self.id, "replies": replies}

    def values_batch_update(self, body: dict[str, Any]) -> dict[str, Any]:
        if not self.writable:
            raise PermissionError("403 PERMISSION_DENIED: The caller does not have permission")
        self.values_batch_calls.append(body)
        for item in body.get("data", []):
            self.written_ranges[item["range"]] = item["values"]
        return {"spreadsheetId": self.id, "totalUpdatedRanges": len(body.get("data", []))}


class FakeGspreadClient:
    """In-memory mock of `gspread.Client`."""

    def __init__(
        self,
        spreadsheets: dict[str, FakeSpreadsheet],
        service_account_email: str = "tally-bot@test.iam.gserviceaccount.com",
    ) -> None:
        self.spreadsheets = spreadsheets
        self.service_account_email = service_account_email
        self.open_calls: list[str] = []

    def open_by_key(self, key: str) -> FakeSpreadsheet:
        self.open_calls.append(key)
        if key not in self.spreadsheets:
            raise KeyError(f"Spreadsheet not found: {key}")
        return self.spreadsheets[key]
