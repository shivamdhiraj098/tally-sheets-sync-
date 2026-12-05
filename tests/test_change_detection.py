"""Tests for smart change detection (alter_id checkpointing) and zero-write skipping."""

from __future__ import annotations

from pathlib import Path

from sqlalchemy import text

from tally_sheets_sync.config import AppConfig, CompanySheetMapping, SyncSettings
from tally_sheets_sync.orchestrator import SyncOrchestrator
from tally_sheets_sync.sheets_writer import GoogleSheetsWriter
from tally_sheets_sync.state_store import SyncStateStore
from tests.conftest import FakeGspreadClient, FakeSpreadsheet
from tests.test_accounting import _seed_kushal_agro_base


def test_smart_change_detection_skips_with_zero_api_calls(tally_db, tmp_path: Path):
    seed_engine, ro_engine = tally_db
    _seed_kushal_agro_base(seed_engine)

    comp_sheet = FakeSpreadsheet("sheet-kushal-1", "Kushal Agro Sheet")
    master_sheet = FakeSpreadsheet("sheet-master-1", "Master Consolidated")
    client = FakeGspreadClient({"sheet-kushal-1": comp_sheet, "sheet-master-1": master_sheet})
    writer = GoogleSheetsWriter(client)
    state_store = SyncStateStore(tmp_path / ".sync_state.json")

    config = AppConfig(
        database_url="sqlite:///:memory:",
        companies=(
            CompanySheetMapping(
                company_name="Kushal Agro Industries (2026-2027)",
                sheet_id="sheet-kushal-1",
            ),
        ),
        master_sheet_id="sheet-master-1",
        state_file=tmp_path / ".sync_state.json",
        settings=SyncSettings(),
    )

    orch = SyncOrchestrator(
        engine=ro_engine,
        writer=writer,
        state_store=state_store,
        config=config,
    )

    # Run 1: initial sync -> SYNCED both company and master
    r1 = orch.run_once()
    assert not r1.has_errors
    assert r1.results[0].status == "SYNCED"
    assert r1.results[0].api_calls > 0
    assert r1.results[0].api_calls < 10
    assert r1.master_status == "SYNCED"
    assert r1.master_api_calls > 0

    calls_after_run1 = len(client.open_calls)

    # Run 2: NOTHING changed in Supabase -> ZERO Google Sheets API calls!
    r2 = orch.run_once()
    assert not r2.has_errors
    assert r2.results[0].status == "SKIPPED"
    assert r2.results[0].api_calls == 0
    assert r2.master_status == "SKIPPED"
    assert r2.master_api_calls == 0
    assert r2.total_api_calls == 0
    assert len(client.open_calls) == calls_after_run1  # Literally ZERO gspread calls!

    # Run 3: New voucher arrives (last_vch_alter_id changes 200 -> 201) -> triggers sync!
    with seed_engine.begin() as conn:
        conn.execute(text("UPDATE companies SET last_vch_alter_id = 201 WHERE id = 1"))

    r3 = orch.run_once()
    assert r3.results[0].status == "SYNCED"
    assert r3.results[0].last_vch_alter_id == 201
    assert r3.results[0].api_calls < 10
    assert r3.master_status == "SYNCED"

    # Run 4: Reload state store from disk to verify persistence across restarts -> ZERO calls!
    reloaded_store = SyncStateStore(tmp_path / ".sync_state.json")
    orch_restarted = SyncOrchestrator(
        engine=ro_engine,
        writer=writer,
        state_store=reloaded_store,
        config=config,
    )
    r4 = orch_restarted.run_once()
    assert r4.results[0].status == "SKIPPED"
    assert r4.master_status == "SKIPPED"
    assert r4.total_api_calls == 0

    # Run 5: Master alter_id changes (100 -> 101) -> triggers sync!
    with seed_engine.begin() as conn:
        conn.execute(text("UPDATE companies SET last_mst_alter_id = 101 WHERE id = 1"))
    r5 = orch_restarted.run_once()
    assert r5.results[0].status == "SYNCED"
    assert r5.master_status == "SYNCED"

    # Run 6: --force bypasses change detection even when unchanged!
    r6 = orch_restarted.run_once(force=True)
    assert r6.results[0].status == "SYNCED"
    assert r6.master_status == "SYNCED"

    # Run 7: Pure deletion reconcile (voucher marked is_deleted=TRUE WITHOUT bumping alter_id!)
    # Must immediately trigger a sync and remove the deleted voucher from Sheets!
    with seed_engine.begin() as conn:
        conn.execute(text("UPDATE vouchers SET is_deleted = TRUE WHERE id = 2"))

    r7 = orch_restarted.run_once()
    assert r7.results[0].status == "SYNCED"
    assert r7.master_status == "SYNCED"

    # Run 8: After syncing the deletion, next unchanged cycle skips with 0 API calls again!
    r8 = orch_restarted.run_once()
    assert r8.results[0].status == "SKIPPED"
    assert r8.master_status == "SKIPPED"
    assert r8.total_api_calls == 0

    # Run 9: Updating `last_reconcile_at` (when column exists, as in live Supabase) triggers sync even if counts/alter_ids match!
    with seed_engine.begin() as conn:
        conn.execute(text("ALTER TABLE companies ADD COLUMN last_reconcile_at TIMESTAMP"))
        conn.execute(text("UPDATE companies SET last_reconcile_at = '2026-12-05 10:15:00' WHERE id = 1"))
    r9 = orch_restarted.run_once()
    assert r9.results[0].status == "SYNCED"
    assert r9.master_status == "SYNCED"

    # Run 10: Unchanged after reconcile timestamp sync -> skips with 0 API calls!
    r10 = orch_restarted.run_once()
    assert r10.results[0].status == "SKIPPED"
    assert r10.total_api_calls == 0
