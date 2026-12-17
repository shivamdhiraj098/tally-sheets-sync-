"""Tests for Google Sheets batch payloads, styling, formulas, chunking, and --verify-only."""

from __future__ import annotations

import base64
import json
from datetime import date, datetime, timezone
from pathlib import Path

import pytest

from tally_sheets_sync.config import (
    AppConfig,
    CompanySheetMapping,
    ConfigError,
    SyncSettings,
    load_service_account_info,
    parse_sheets_config_yaml,
)
from tally_sheets_sync.extractor import extract_company_snapshot, fetch_companies
from tally_sheets_sync.orchestrator import SyncOrchestrator
from tally_sheets_sync.sheet_payloads import COMPANY_TAB_ORDER, MASTER_TAB_ORDER, Formula, serialize_cell
from tally_sheets_sync.sheet_styling import INR_FORMAT, NAVY_HEADER_BG
from tally_sheets_sync.sheets_writer import GoogleSheetsWriter
from tally_sheets_sync.state_store import SyncStateStore
from tests.conftest import FakeGspreadClient, FakeSpreadsheet
from tests.test_accounting import _seed_kushal_agro_base


def test_company_sheet_tabs_formulas_styling_and_batch_efficiency(tally_db):
    seed_engine, ro_engine = tally_db
    _seed_kushal_agro_base(seed_engine)

    comp = fetch_companies(ro_engine)[0]
    snapshot = extract_company_snapshot(
        ro_engine,
        comp,
        as_of_date=date(2026, 11, 20),
        sync_timestamp=datetime(2026, 11, 20, 6, 0, tzinfo=timezone.utc),
    )

    sheet = FakeSpreadsheet("sheet-1", "Kushal Agro 2026-27")
    client = FakeGspreadClient({"sheet-1": sheet})
    writer = GoogleSheetsWriter(client)

    stats = writer.sync_company("sheet-1", snapshot)

    # 1. Exact 8 tabs created in exact order & default Sheet1 removed
    ordered_titles = [
        s["properties"]["title"]
        for s in sorted(sheet.sheets.values(), key=lambda x: x["properties"]["index"])
    ]
    assert tuple(ordered_titles) == COMPANY_TAB_ORDER
    assert "Sheet1" not in sheet.sheets

    # 2. Strictly < 10 Google Sheets API calls (typically 5-6 total including reads!)
    assert stats.api_calls < 10
    assert stats.tabs_updated == 9
    assert len(sheet.values_batch_calls) == 1  # ALL 9 tabs written in 1 values_batch_update!

    # 2b. Bills Receivable tab has exact Tally columns, party subtotal, Grand Total, and overdue formula
    br_key = [k for k in sheet.written_ranges if k.startswith("'Bills Receivable'!")][0]
    br_rows = sheet.written_ranges[br_key]
    assert br_rows[1][:7] == [
        "Date",
        "Ref. No.",
        "Party's Name",
        "Pending Amount",
        "Due on",
        "Overdue by days",
        "Remarks / Follow-up",
    ]
    assert any(r[2] == "Newbey Tractors" for r in br_rows)
    assert any(r[1] == "INV-001" and r[3] == 400000.0 for r in br_rows)
    assert br_rows[-1][2].startswith("GRAND TOTAL")
    assert "=SUMIF(" in br_rows[-1][3]

    # 3. Party Ledger has native FILTER, SUMIF, SCAN formulas on clean non-overlapping ranges
    assert "'Party Ledger'!A1:I6" in sheet.written_ranges
    assert "'Party Ledger'!A7:A7" in sheet.written_ranges
    assert "'Party Ledger'!I7:I7" in sheet.written_ranges
    pl_top = sheet.written_ranges["'Party Ledger'!A1:I6"]
    assert pl_top[2][1] == "Newbey Tractors"  # Defaults to #1 Debtor by balance!
    assert "=SUMIF(" in pl_top[3][3]
    assert "=SUMIF(" in pl_top[3][5]
    assert "=B4 + SUMIF(" in pl_top[3][7]

    pl_filter = sheet.written_ranges["'Party Ledger'!A7:A7"][0][0]
    pl_running = sheet.written_ranges["'Party Ledger'!I7:I7"][0][0]
    assert "FILTER(" in pl_filter and "'All Entries'!$E$2:$E=$B$3" in pl_filter
    assert "SCAN($B$4" in pl_running and "LAMBDA(" in pl_running

    # 4. Phone number with leading '+' escaped cleanly so Sheets won't evaluate as formula
    debtor_range_key = [k for k in sheet.written_ranges if k.startswith("'Debtors (Receivables)'!")][0]
    debtor_rows = sheet.written_ranges[debtor_range_key]
    nt_row = [r for r in debtor_rows if r[0] == "Newbey Tractors"][0]
    assert nt_row[10] == "'+91-9876543210"
    assert nt_row[9] == "PENDING"

    # 5. Formatting batch contains #0F172A navy headers, frozenRowCount=1, INR format, data validation, conditional rules
    all_style_reqs = [req for batch in sheet.batch_update_calls for req in batch]
    assert any(
        r.get("repeatCell", {}).get("cell", {}).get("userEnteredFormat", {}).get("backgroundColor")
        == NAVY_HEADER_BG
        for r in all_style_reqs
    )
    assert any(
        r.get("updateSheetProperties", {}).get("properties", {}).get("gridProperties", {}).get("frozenRowCount") == 1
        for r in all_style_reqs
    )
    assert any(
        r.get("repeatCell", {})
        .get("cell", {})
        .get("userEnteredFormat", {})
        .get("numberFormat", {})
        .get("pattern")
        == INR_FORMAT
        for r in all_style_reqs
    )
    assert any(
        r.get("setDataValidation", {}).get("rule", {}).get("condition", {}).get("type") == "ONE_OF_RANGE"
        for r in all_style_reqs
    )
    assert any("addConditionalFormatRule" in r for r in all_style_reqs)
    # Google Sheets API v4 rejects unsupported fields (like horizontalAlignment) inside ConditionalFormatRule.format
    for r in all_style_reqs:
        if "addConditionalFormatRule" in r:
            fmt = r["addConditionalFormatRule"]["rule"]["booleanRule"]["format"]
            assert set(fmt.keys()).issubset({"backgroundColor", "textFormat"})
    assert any(
        r.get("updateDimensionProperties", {}).get("properties", {}).get("hiddenByUser") is True
        for r in all_style_reqs
    )

    # 5b. ONLY `Bills Receivable` has filled-cell range locks (A1:F<end> and G1:G2 header);
    #     Col G3:, empty cols H..J+, empty bottom rows, AND all other 8 tabs stay 100% UNLOCKED!
    for title in COMPANY_TAB_ORDER:
        prs = sheet.sheets[title]["protectedRanges"]
        if title == "Bills Receivable":
            assert len(prs) == 2
            ranges = [
                (
                    p["range"]["startRowIndex"],
                    p["range"]["endRowIndex"],
                    p["range"]["startColumnIndex"],
                    p["range"]["endColumnIndex"],
                )
                for p in prs
            ]
            assert (0, len(br_rows), 0, 6) in ranges  # A1:F<end_row> locked
            assert (0, 2, 6, 7) in ranges            # G1:G2 header locked
            for p in prs:
                assert p["warningOnly"] is False
                assert p["editors"]["users"] == ["tally-bot@test.iam.gserviceaccount.com"]
                assert p["editors"]["domainUsersCanEdit"] is False
        else:
            assert prs == [], f"Expected {title} to remain completely unlocked"

    # Simulate a stale Tally Auto-Sync protected range on Dashboard and verify it gets removed cleanly
    sheet.sheets["Dashboard"]["protectedRanges"].append(
        {
            "protectedRangeId": 9999,
            "description": "Tally Auto-Sync: Old lock",
            "range": {"sheetId": sheet.sheets["Dashboard"]["properties"]["sheetId"]},
        }
    )

    # 6. Steady-state re-sync preserves user's Party Ledger dropdown choice, Remarks across Cols G..J,
    #    clears stale conditional rules & removes any stale locks without duplicating Bills Receivable locks!
    cond_count_before = len(sheet.sheets["Debtors (Receivables)"]["conditionalFormats"])
    assert cond_count_before > 0
    sheet.cell_overrides["'Party Ledger'!B3"] = [["HDFC Bank"]]
    sheet.cell_overrides["'Debtors (Receivables)'!A2:A"] = [["Newbey Tractors"], ["Old Farm Traders"]]
    sheet.cell_overrides["'Debtors (Receivables)'!M2:M"] = [["promised Friday"], ["legal notice"]]
    sheet.cell_overrides["'Bills Receivable'!B1:J"] = [
        ["Banner", "", "", "", "", "", "", "", ""],
        ["Ref. No.", "Party's Name", "Pending Amount", "Due on", "Overdue by days", "Remarks / Follow-up", "Collector", "", ""],
        ["", "Newbey Tractors", "", "", "", "45", "anuj", "", ""],
        ["INV-001", "", 400000.0, "2026-12-01", 0, "call Monday", "followup", "", ""],
    ]
    sheet.cell_overrides["'Creditors (Payables)'!A2:A"] = [["Steel Corp India"]]
    sheet.cell_overrides["'Creditors (Payables)'!G2:G"] = [["pay next week"]]
    sheet.cell_overrides["'Sales & Purchase'!A2:D"] = [["2026-11-01", "INV-001", "Sales", "Newbey Tractors"]]
    sheet.cell_overrides["'Sales & Purchase'!H2:H"] = [["dispatched truck #4"]]

    stats2 = writer.sync_company("sheet-1", snapshot)
    assert stats2.api_calls < 10
    # User selection in B3 preserved!
    assert sheet.written_ranges["'Party Ledger'!A1:I6"][2][1] == "HDFC Bank"
    # Staff remarks preserved across Col G & extra open Col H (plus custom header H2)!
    deb_key2 = [k for k in sheet.written_ranges if k.startswith("'Debtors (Receivables)'!")][0]
    nt_deb = [r for r in sheet.written_ranges[deb_key2] if r[0] == "Newbey Tractors"][0]
    assert nt_deb[12] == "promised Friday"
    br_key2 = [k for k in sheet.written_ranges if k.startswith("'Bills Receivable'!")][0]
    br_rows2 = sheet.written_ranges[br_key2]
    assert br_rows2[1][7] == "Collector"
    nt_header = [r for r in br_rows2 if r[2] == "Newbey Tractors"][0]
    nt_bill = [r for r in br_rows2 if r[1] == "INV-001"][0]
    assert nt_header[6] == "45" and nt_header[7] == "anuj"
    assert nt_bill[6] == "call Monday" and nt_bill[7] == "followup"
    cred_key2 = [k for k in sheet.written_ranges if k.startswith("'Creditors (Payables)'!")][0]
    assert [r for r in sheet.written_ranges[cred_key2] if r[0] == "Steel Corp India"][0][6] == "pay next week"
    sp_key2 = [k for k in sheet.written_ranges if k.startswith("'Sales & Purchase'!")][0]
    assert [r for r in sheet.written_ranges[sp_key2] if r[1] == "INV-001"][0][7] == "dispatched truck #4"
    # Conditional format rules did NOT duplicate; ONLY Bills Receivable keeps its 2 range locks!
    assert len(sheet.sheets["Debtors (Receivables)"]["conditionalFormats"]) == cond_count_before
    for title in COMPANY_TAB_ORDER:
        if title == "Bills Receivable":
            assert len(sheet.sheets[title]["protectedRanges"]) == 2
        else:
            assert sheet.sheets[title]["protectedRanges"] == []


def test_large_all_entries_chunking_stays_under_10_calls(tally_db):
    """20,000+ All Entries rows chunk automatically and still stay well under 10 API calls."""
    seed_engine, ro_engine = tally_db
    _seed_kushal_agro_base(seed_engine)

    comp = fetch_companies(ro_engine)[0]
    snapshot = extract_company_snapshot(ro_engine, comp, as_of_date=date(2026, 11, 20))

    # Replicate entries to simulate a massive 25,000-row All Entries tab
    big_entries = (snapshot.all_entries * 2500)[:25000]
    from dataclasses import replace

    big_snapshot = replace(snapshot, all_entries=big_entries)

    sheet = FakeSpreadsheet("sheet-big", "Big Company")
    client = FakeGspreadClient({"sheet-big": sheet})
    writer = GoogleSheetsWriter(client, entries_chunk_size=15000)

    stats = writer.sync_company("sheet-big", big_snapshot)
    assert stats.api_calls < 10
    # 1 batch for small tabs + 2 chunk batches for 25,001 All Entries rows = 3 values_batch_update calls
    assert len(sheet.values_batch_calls) == 3
    assert "'All Entries'!A1:L15000" in sheet.written_ranges
    assert "'All Entries'!A15001:L25001" in sheet.written_ranges


def test_master_consolidated_sheet_payload(tally_db):
    seed_engine, ro_engine = tally_db
    _seed_kushal_agro_base(seed_engine)

    comp = fetch_companies(ro_engine)[0]
    snap = extract_company_snapshot(ro_engine, comp, as_of_date=date(2026, 11, 20))

    master = FakeSpreadsheet("master-1", "Group Master")
    client = FakeGspreadClient({"master-1": master})
    writer = GoogleSheetsWriter(client)

    stats = writer.sync_master("master-1", [snap])
    assert stats.api_calls < 10
    ordered_titles = [
        s["properties"]["title"]
        for s in sorted(master.sheets.values(), key=lambda x: x["properties"]["index"])
    ]
    assert tuple(ordered_titles) == MASTER_TAB_ORDER
    ov_key = [k for k in master.written_ranges if k.startswith("'Consolidated Overview'!")][0]
    ov_rows = master.written_ranges[ov_key]
    assert ov_rows[1][0] == "Kushal Agro Industries (2026-2027)"
    assert ov_rows[2][0].startswith("GRAND TOTAL")
    assert ov_rows[2][2] == "=SUM(C2:C2)"


def test_verify_only_checks_db_and_permissions_without_modifying_cells(tally_db, tmp_path: Path):
    seed_engine, ro_engine = tally_db
    _seed_kushal_agro_base(seed_engine)

    ok_sheet = FakeSpreadsheet("sheet-ok", "Kushal Sheet", writable=True)
    ro_sheet = FakeSpreadsheet("sheet-ro", "Readonly Master", writable=False)
    client = FakeGspreadClient({"sheet-ok": ok_sheet, "sheet-ro": ro_sheet})
    writer = GoogleSheetsWriter(client)
    state_store = SyncStateStore(tmp_path / ".sync_state.json")

    config_ok = AppConfig(
        database_url="sqlite:///:memory:",
        companies=(CompanySheetMapping("Kushal Agro Industries (2026-2027)", "sheet-ok"),),
        master_sheet_id=None,
        state_file=tmp_path / ".sync_state.json",
        settings=SyncSettings(),
    )
    orch_ok = SyncOrchestrator(engine=ro_engine, writer=writer, state_store=state_store, config=config_ok)
    rep_ok = orch_ok.run_verify_only()
    assert rep_ok.ok is True
    assert rep_ok.db_ok is True
    assert rep_ok.company_checks[0]["writable"] is True
    assert len(ok_sheet.values_batch_calls) == 0  # Zero cell writes!

    # Now verify failure detection when master sheet lacks Editor permission
    config_fail = AppConfig(
        database_url="sqlite:///:memory:",
        companies=(CompanySheetMapping("Kushal Agro Industries (2026-2027)", "sheet-ok"),),
        master_sheet_id="sheet-ro",
        state_file=tmp_path / ".sync_state.json",
        settings=SyncSettings(),
    )
    orch_fail = SyncOrchestrator(engine=ro_engine, writer=writer, state_store=state_store, config=config_fail)
    rep_fail = orch_fail.run_verify_only()
    assert rep_fail.ok is False
    assert rep_fail.master_check["writable"] is False
    assert len(rep_fail.errors) == 1


def test_config_parsing_and_cell_sanitization():
    # URL extraction & shorthand + expanded YAML parsing
    yaml_text = """
master_sheet_id: "https://docs.google.com/spreadsheets/d/MASTER_ID_123/edit#gid=0"
companies:
  "Company A": "SHEET_A_456"
  "Company B":
    sheet_id: "https://docs.google.com/spreadsheets/d/SHEET_B_789/edit"
    fy_start: "2026-04-01"
    fy_end: "2027-03-31"
"""
    mappings, master_id, _ = parse_sheets_config_yaml(yaml_text)
    assert master_id == "MASTER_ID_123"
    assert mappings[0].sheet_id == "SHEET_A_456"
    assert mappings[1].sheet_id == "SHEET_B_789"
    assert mappings[1].fy_start == date(2026, 4, 1)

    # Placeholder rejection
    with pytest.raises(ConfigError):
        parse_sheets_config_yaml('companies:\n  "Co": "REPLACE_WITH_GOOGLE_SHEET_ID_1"')

    # Base64 & raw JSON service account credential loading
    fake_sa = {
        "type": "service_account",
        "client_email": "bot@proj.iam.gserviceaccount.com",
        "private_key": "-----BEGIN PRIVATE KEY-----\nabc\n-----END PRIVATE KEY-----\n",
        "token_uri": "https://oauth2.googleapis.com/token",
    }
    b64 = base64.b64encode(json.dumps(fake_sa).encode()).decode()
    loaded_b64, path_b64 = load_service_account_info(env={"GOOGLE_SERVICE_ACCOUNT_JSON": b64})
    assert loaded_b64["client_email"] == fake_sa["client_email"]
    assert path_b64 is None

    loaded_raw, _ = load_service_account_info(env={"GOOGLE_SERVICE_ACCOUNT_JSON": json.dumps(fake_sa)})
    assert loaded_raw["client_email"] == fake_sa["client_email"]

    # Formula sanitization
    assert serialize_cell(Formula("=SUM(A1:A5)")) == "=SUM(A1:A5)"
    assert serialize_cell("=HYPERLINK('evil')") == "'=HYPERLINK('evil')"
    assert serialize_cell("+91-9876543210") == "'+91-9876543210"
    assert serialize_cell("Normal Party") == "Normal Party"
