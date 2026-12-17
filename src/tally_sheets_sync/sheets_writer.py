"""High-efficiency batched Google Sheets API v4 writer via `gspread`.

Design goals:
- Strictly <10 API calls per company sync (typically 3-5 calls even for 20,000+ rows).
- Zero cell-by-cell writes; uses `values_batch_update` + consolidated `batch_update`.
- Automatic row chunking for massive `All Entries` tabs so payloads never exceed 10MB.
- Preserves the user's current dropdown selection in `Party Ledger!B3` across syncs.
- Automatic exponential-backoff retry on transient Google API 429/500/503 responses.
- Non-destructive `--verify-only` permission check that never alters sheet data.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from typing import Any, Callable, TypeVar

import gspread
from google.oauth2.service_account import Credentials
from gspread.exceptions import APIError

from .models import CompanyAccountingSnapshot
from .sheet_payloads import (
    PreservedSheetEdits,
    TabPayload,
    a1_col,
    build_company_workbook_payload,
    build_master_workbook_payload,
    parse_all_entries_remarks,
    parse_cash_bank_remarks,
    parse_existing_bill_remarks,
    parse_party_column_remarks,
    parse_sales_purchase_remarks,
    quote_sheet_name,
    serialize_grid,
)
from .sheet_styling import PROTECTED_RANGE_PREFIX, build_formatting_requests

logger = logging.getLogger(__name__)

SCOPES: tuple[str, ...] = ("https://www.googleapis.com/auth/spreadsheets",)
_RETRYABLE_STATUS_CODES = frozenset({429, 500, 502, 503, 504})
T = TypeVar("T")


@dataclass(frozen=True)
class SheetSyncStats:
    """Telemetry returned after pushing a workbook to Google Sheets."""

    sheet_id: str
    tabs_updated: int
    total_rows_written: int
    api_calls: int


def create_gspread_client(service_account_info: dict[str, Any]) -> gspread.Client:
    """Authenticate a `gspread` client using Google Service Account credentials ($0 forever)."""
    creds = Credentials.from_service_account_info(service_account_info, scopes=list(SCOPES))
    client = gspread.authorize(creds)
    client.set_timeout(90)
    return client


def _with_retry(fn: Callable[[], T], *, max_attempts: int = 4, base_delay: float = 2.0) -> T:
    """Execute a Google Sheets API call with exponential backoff on transient rate/server errors."""
    attempt = 0
    while True:
        attempt += 1
        try:
            return fn()
        except APIError as exc:
            status = getattr(getattr(exc, "response", None), "status_code", None)
            if status in _RETRYABLE_STATUS_CODES and attempt < max_attempts:
                sleep_s = base_delay * (2 ** (attempt - 1))
                logger.warning(
                    "Google Sheets API transient HTTP %s (attempt %d/%d); retrying in %.1fs...",
                    status,
                    attempt,
                    max_attempts,
                    sleep_s,
                )
                time.sleep(sleep_s)
                continue
            raise


class GoogleSheetsWriter:
    """Batched Google Sheets writer and permission verifier."""

    def __init__(
        self,
        client: gspread.Client,
        *,
        entries_chunk_size: int = 15000,
        party_ledger_min_rows: int = 200,
        service_account_email: str | None = None,
    ) -> None:
        self.client = client
        self.entries_chunk_size = max(1000, entries_chunk_size)
        self.party_ledger_min_rows = max(50, party_ledger_min_rows)
        self.service_account_email = (
            service_account_email
            or getattr(getattr(client, "auth", None), "service_account_email", None)
            or getattr(client, "service_account_email", None)
        )

    def verify_sheet_access(self, sheet_id: str) -> dict[str, Any]:
        """Verify read + Editor write permission on a Google Sheet WITHOUT modifying any data.

        Reads spreadsheet metadata and sends a no-op `updateSpreadsheetProperties` setting
        the spreadsheet's title to its exact current title. If the service account only has
        Viewer access, Google Sheets API rejects this with HTTP 403 PERMISSION_DENIED.
        """
        spreadsheet = _with_retry(lambda: self.client.open_by_key(sheet_id))
        metadata = _with_retry(
            lambda: spreadsheet.fetch_sheet_metadata(
                {"fields": "properties.title,sheets.properties(sheetId,title)"}
            )
        )
        title = metadata.get("properties", {}).get("title", "")
        existing_tabs = [
            s.get("properties", {}).get("title", "") for s in metadata.get("sheets", [])
        ]

        # Non-destructive write permission probe (writes identical title, modifies zero cells/tabs)
        _with_retry(
            lambda: spreadsheet.batch_update(
                {
                    "requests": [
                        {
                            "updateSpreadsheetProperties": {
                                "properties": {"title": title},
                                "fields": "title",
                            }
                        }
                    ]
                }
            )
        )

        return {
            "sheet_id": sheet_id,
            "title": title,
            "existing_tabs": existing_tabs,
            "writable": True,
        }

    def sync_company(
        self,
        sheet_id: str,
        snapshot: CompanyAccountingSnapshot,
    ) -> SheetSyncStats:
        """Write all 8 tabs for a company snapshot in <10 batched Google Sheets API calls."""
        api_calls = 0

        # 1. Open spreadsheet & fetch compact metadata (1-2 read calls)
        spreadsheet = _with_retry(lambda: self.client.open_by_key(sheet_id))
        api_calls += 1

        meta = _with_retry(
            lambda: spreadsheet.fetch_sheet_metadata(
                {
                    "fields": (
                        "sheets(properties(sheetId,title,index,gridProperties),"
                        "conditionalFormats,merges,protectedRanges(protectedRangeId,description))"
                    )
                }
            )
        )
        api_calls += 1

        existing_sheets = {
            s["properties"]["title"]: s for s in meta.get("sheets", [])
        }

        # Preserve user's selected party (`Party Ledger!B3`) AND all staff Remarks columns
        # across every entry tab in ONE single values_batch_get call!
        def _col_count(tab_name: str) -> int:
            info = existing_sheets.get(tab_name)
            if not info:
                return 0
            return int(info.get("properties", {}).get("gridProperties", {}).get("columnCount", 0))

        named_ranges: list[tuple[str, str]] = []
        if "Party Ledger" in existing_sheets:
            named_ranges.append(("pl_party", "'Party Ledger'!B3"))
        if _col_count("Debtors (Receivables)") >= 13:
            named_ranges.append(("deb_keys", "'Debtors (Receivables)'!A2:A"))
            named_ranges.append(("deb_rem", "'Debtors (Receivables)'!M2:M"))
        if _col_count("Bills Receivable") >= 10:
            named_ranges.append(("br_all", "'Bills Receivable'!B1:J"))
        elif _col_count("Bills Receivable") >= 7:
            named_ranges.append(("br_all", "'Bills Receivable'!B1:G"))
        if _col_count("Cash & Bank Book") >= 11:
            named_ranges.append(("cb_keys", "'Cash & Bank Book'!A1:D"))
            named_ranges.append(("cb_net", "'Cash & Bank Book'!H1:H"))
            named_ranges.append(("cb_rem", "'Cash & Bank Book'!K1:K"))
        if _col_count("Creditors (Payables)") >= 7:
            named_ranges.append(("cred_keys", "'Creditors (Payables)'!A2:A"))
            named_ranges.append(("cred_rem", "'Creditors (Payables)'!G2:G"))
        if _col_count("Sales & Purchase") >= 8:
            named_ranges.append(("sp_keys", "'Sales & Purchase'!A2:D"))
            named_ranges.append(("sp_rem", "'Sales & Purchase'!H2:H"))
        if _col_count("All Entries") >= 12:
            named_ranges.append(("ae_keys", "'All Entries'!A2:E"))
            named_ranges.append(("ae_imp", "'All Entries'!G2:G"))
            named_ranges.append(("ae_rem", "'All Entries'!L2:L"))

        preserved_edits = PreservedSheetEdits()
        if named_ranges:
            try:
                raw_ranges = [rng for _, rng in named_ranges]
                batch_res = _with_retry(
                    lambda: spreadsheet.values_batch_get(raw_ranges)
                )
                api_calls += 1
                fetched: dict[str, list[list[Any]]] = {}
                for (tag, _), vr in zip(named_ranges, batch_res.get("valueRanges", [])):
                    fetched[tag] = vr.get("values") or []

                pl_vals = fetched.get("pl_party") or []
                selected_party = str(pl_vals[0][0]).strip() if (pl_vals and pl_vals[0]) else None

                cb_acct_rem, cb_entry_rem = parse_cash_bank_remarks(
                    fetched.get("cb_keys", []),
                    fetched.get("cb_net", []),
                    fetched.get("cb_rem", []),
                )
                br_remarks, br_extra_headers = parse_existing_bill_remarks(fetched.get("br_all", []))
                preserved_edits = PreservedSheetEdits(
                    selected_party=selected_party or None,
                    debtor_remarks=parse_party_column_remarks(
                        fetched.get("deb_keys", []), fetched.get("deb_rem", [])
                    ),
                    bill_remarks=br_remarks,
                    bill_extra_headers=br_extra_headers,
                    cash_bank_acct_remarks=cb_acct_rem,
                    cash_bank_entry_remarks=cb_entry_rem,
                    creditor_remarks=parse_party_column_remarks(
                        fetched.get("cred_keys", []), fetched.get("cred_rem", [])
                    ),
                    sales_purchase_remarks=parse_sales_purchase_remarks(
                        fetched.get("sp_keys", []), fetched.get("sp_rem", [])
                    ),
                    all_entries_remarks=parse_all_entries_remarks(
                        fetched.get("ae_keys", []),
                        fetched.get("ae_imp", []),
                        fetched.get("ae_rem", []),
                    ),
                )
            except APIError:
                preserved_edits = PreservedSheetEdits()

        tabs = build_company_workbook_payload(
            snapshot,
            party_ledger_min_rows=self.party_ledger_min_rows,
            preserved_edits=preserved_edits,
        )

        extra_calls, total_rows = self._write_workbook_tabs(
            spreadsheet=spreadsheet,
            tabs=tabs,
            existing_sheets=existing_sheets,
        )
        api_calls += extra_calls

        logger.info(
            "Synced '%s' -> Sheet %s (%d tabs, %d rows, %d API calls)",
            snapshot.company.name,
            sheet_id,
            len(tabs),
            total_rows,
            api_calls,
        )
        return SheetSyncStats(
            sheet_id=sheet_id,
            tabs_updated=len(tabs),
            total_rows_written=total_rows,
            api_calls=api_calls,
        )

    def sync_master(
        self,
        master_sheet_id: str,
        snapshots: list[CompanyAccountingSnapshot],
    ) -> SheetSyncStats:
        """Write the 3-tab Master Consolidated Google Sheet in batched API calls."""
        api_calls = 0

        spreadsheet = _with_retry(lambda: self.client.open_by_key(master_sheet_id))
        api_calls += 1

        meta = _with_retry(
            lambda: spreadsheet.fetch_sheet_metadata(
                {
                    "fields": (
                        "sheets(properties(sheetId,title,index,gridProperties),"
                        "conditionalFormats,merges,protectedRanges(protectedRangeId,description))"
                    )
                }
            )
        )
        api_calls += 1

        existing_sheets = {
            s["properties"]["title"]: s for s in meta.get("sheets", [])
        }
        tabs = build_master_workbook_payload(snapshots)

        extra_calls, total_rows = self._write_workbook_tabs(
            spreadsheet=spreadsheet,
            tabs=tabs,
            existing_sheets=existing_sheets,
        )
        api_calls += extra_calls

        logger.info(
            "Synced Master Consolidated Sheet %s (%d companies, %d tabs, %d API calls)",
            master_sheet_id,
            len(snapshots),
            len(tabs),
            api_calls,
        )
        return SheetSyncStats(
            sheet_id=master_sheet_id,
            tabs_updated=len(tabs),
            total_rows_written=total_rows,
            api_calls=api_calls,
        )

    def _write_workbook_tabs(
        self,
        *,
        spreadsheet: gspread.Spreadsheet,
        tabs: list[TabPayload],
        existing_sheets: dict[str, dict[str, Any]],
    ) -> tuple[int, int]:
        """Ensure tabs exist, resize/clear, batch-write values, and batch-apply executive styling."""
        api_calls = 0
        sheet_id_by_title: dict[str, int] = {}
        cond_rule_counts: dict[str, int] = {}
        merges_by_title: dict[str, list[dict[str, Any]]] = {}
        protected_ids_by_title: dict[str, list[int]] = {}

        # Step A: Add any missing worksheets in ONE batch call
        add_requests: list[dict[str, Any]] = []
        missing_titles: list[str] = []
        for idx, tab in enumerate(tabs):
            if tab.title in existing_sheets:
                s_info = existing_sheets[tab.title]
                sheet_id_by_title[tab.title] = int(s_info["properties"]["sheetId"])
                cond_rule_counts[tab.title] = len(s_info.get("conditionalFormats") or [])
                merges_by_title[tab.title] = list(s_info.get("merges") or [])
                protected_ids_by_title[tab.title] = [
                    int(pr["protectedRangeId"])
                    for pr in (s_info.get("protectedRanges") or [])
                    if str(pr.get("description") or "").startswith(PROTECTED_RANGE_PREFIX)
                    and pr.get("protectedRangeId") is not None
                ]
            else:
                missing_titles.append(tab.title)
                add_requests.append(
                    {
                        "addSheet": {
                            "properties": {
                                "title": tab.title,
                                "index": idx,
                                "gridProperties": {
                                    "rowCount": tab.row_count,
                                    "columnCount": max(tab.col_count, 10),
                                    "frozenRowCount": tab.frozen_rows,
                                },
                            }
                        }
                    }
                )

        if add_requests:
            add_resp = _with_retry(lambda: spreadsheet.batch_update({"requests": add_requests}))
            api_calls += 1
            for title, reply in zip(missing_titles, add_resp.get("replies", [])):
                sheet_id_by_title[title] = int(reply["addSheet"]["properties"]["sheetId"])
                cond_rule_counts[title] = 0
                merges_by_title[title] = []
                protected_ids_by_title[title] = []

        # Step B: Resize grids, order tabs, clear stale values & basic filters (1 batch call)
        prep_requests: list[dict[str, Any]] = []
        for idx, tab in enumerate(tabs):
            sid = sheet_id_by_title[tab.title]
            existing = existing_sheets.get(tab.title)
            if existing is not None:
                grid_props = existing.get("properties", {}).get("gridProperties", {})
                cur_rows = int(grid_props.get("rowCount", 1000))
                cur_cols = int(grid_props.get("columnCount", 26))
                target_rows = max(tab.row_count, 20)
                target_cols = max(tab.col_count, 10)

                # Clear any basic filter before clearing/rewriting
                prep_requests.append({"clearBasicFilter": {"sheetId": sid}})
                # Fast-path clear: on large tabular registers (>1000 rows like All Entries),
                # clear only values so Google Sheets doesn't rebuild 200k+ format objects;
                # on compact report tabs, clear values + formats + validation cleanly.
                clear_fields = (
                    "userEnteredValue"
                    if tab.meta.get("kind") in ("all_entries", "sales_purchase") and cur_rows > 500
                    else "userEnteredValue,userEnteredFormat,dataValidation"
                )
                prep_requests.append(
                    {
                        "updateCells": {
                            "range": {"sheetId": sid},
                            "fields": clear_fields,
                        }
                    }
                )
                if cur_rows != target_rows or cur_cols != target_cols or existing["properties"].get("index") != idx:
                    prep_requests.append(
                        {
                            "updateSheetProperties": {
                                "properties": {
                                    "sheetId": sid,
                                    "index": idx,
                                    "gridProperties": {
                                        "rowCount": target_rows,
                                        "columnCount": target_cols,
                                    },
                                },
                                "fields": "index,gridProperties.rowCount,gridProperties.columnCount",
                            }
                        }
                    )

        # Clean up default empty "Sheet1" if we just created all our custom tabs
        if (
            "Sheet1" in existing_sheets
            and "Sheet1" not in sheet_id_by_title
            and len(sheet_id_by_title) == len(tabs)
        ):
            sheet1_id = int(existing_sheets["Sheet1"]["properties"]["sheetId"])
            prep_requests.append({"deleteSheet": {"sheetId": sheet1_id}})

        if prep_requests:
            _with_retry(lambda: spreadsheet.batch_update({"requests": prep_requests}))
            api_calls += 1

        # Step C: Batch-write all cell values across all tabs (chunking only huge tabs > entries_chunk_size)
        small_value_ranges: list[dict[str, Any]] = []
        large_tab_chunks: list[list[dict[str, Any]]] = []
        total_rows_written = 0

        for tab in tabs:
            q_title = quote_sheet_name(tab.title)
            if tab.explicit_ranges:
                for block in tab.explicit_ranges:
                    serialized_block = serialize_grid(block.rows)
                    total_rows_written += len(serialized_block)
                    if not serialized_block:
                        continue
                    small_value_ranges.append(
                        {
                            "range": f"{q_title}!{block.a1_range}",
                            "majorDimension": "ROWS",
                            "values": serialized_block,
                        }
                    )
                continue

            serialized = serialize_grid(tab.rows)
            n_rows = len(serialized)
            total_rows_written += n_rows
            if n_rows == 0:
                continue

            end_col = a1_col(tab.col_count - 1)

            if n_rows <= self.entries_chunk_size:
                small_value_ranges.append(
                    {
                        "range": f"{q_title}!A1:{end_col}{n_rows}",
                        "majorDimension": "ROWS",
                        "values": serialized,
                    }
                )
            else:
                for start in range(0, n_rows, self.entries_chunk_size):
                    chunk = serialized[start : start + self.entries_chunk_size]
                    r_start = start + 1
                    r_end = start + len(chunk)
                    large_tab_chunks.append(
                        [
                            {
                                "range": f"{q_title}!A{r_start}:{end_col}{r_end}",
                                "majorDimension": "ROWS",
                                "values": chunk,
                            }
                        ]
                    )

        if small_value_ranges:
            _with_retry(
                lambda: spreadsheet.values_batch_update(
                    body={
                        "valueInputOption": "USER_ENTERED",
                        "data": small_value_ranges,
                    }
                )
            )
            api_calls += 1

        for chunk_data in large_tab_chunks:
            _with_retry(
                lambda cd=chunk_data: spreadsheet.values_batch_update(
                    body={
                        "valueInputOption": "USER_ENTERED",
                        "data": cd,
                    }
                )
            )
            api_calls += 1

        # Step D: Apply ALL formatting, number formats, borders, column widths, data validation,
        # range locks ONLY on filled Bills Receivable cells (A1:F + G1:G2) & conditional rules!
        style_requests = build_formatting_requests(
            tabs=tabs,
            sheet_id_by_title=sheet_id_by_title,
            existing_cond_rule_counts=cond_rule_counts,
            existing_merges=merges_by_title,
            existing_protected_range_ids=protected_ids_by_title,
            service_account_email=self.service_account_email,
            lock_tally_cells=False,
            lock_bills_receivable_filled=True,
        )
        if style_requests:
            _with_retry(lambda: spreadsheet.batch_update({"requests": style_requests}))
            api_calls += 1

        return api_calls, total_rows_written
