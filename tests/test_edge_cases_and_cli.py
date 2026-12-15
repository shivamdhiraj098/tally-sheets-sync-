"""Additional edge-case tests: stock_items fallback, multi-year FY slicing, Credit/Debit Notes & CLI."""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

from sqlalchemy import text

from tally_sheets_sync import cli
from tally_sheets_sync.extractor import extract_company_snapshot, fetch_companies
from tests.conftest import FakeGspreadClient, FakeSpreadsheet, init_test_db
from tests.test_accounting import _seed_kushal_agro_base


def test_stock_items_fallback_and_credit_note_handling(tally_db):
    """When stock_snapshots is empty, fall back to stock_items; Credit Notes net against Sales."""
    seed_engine, ro_engine = tally_db
    with seed_engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO companies (id, guid, name, books_from, is_active) "
                "VALUES (1, 'g-si', 'Stock Fallback Co', '2026-04-01', TRUE)"
            )
        )
        conn.execute(
            text(
                """
                INSERT INTO ledgers (id, company_id, name, primary_group, nature, is_revenue, affects_gross_profit, is_debtor, opening_balance)
                VALUES
                    (1, 1, 'Capital', 'Capital Account', 'Liabilities', FALSE, FALSE, FALSE, 500000),
                    (2, 1, 'Customer A', 'Sundry Debtors', 'Assets', FALSE, FALSE, TRUE, 0),
                    (3, 1, 'Sales A/c', 'Sales Accounts', 'Income', TRUE, TRUE, FALSE, 0),
                    (4, 1, 'Cash', 'Cash-in-Hand', 'Assets', FALSE, FALSE, FALSE, -300000)
                """
            )
        )
        # Note: Capital (+5L) + Cash (-3L) = +2L opening_balance sum, matched by stock_items opening_value = ₹2,00,000!
        conn.execute(
            text(
                """
                INSERT INTO stock_items (id, company_id, name, base_unit, opening_qty, opening_value, closing_qty, closing_value)
                VALUES (1, 1, 'Trolley Frame', 'Nos', 10, 200000.00, 6, 120000.00)
                """
            )
        )
        # Sales ₹2,00,000 + Credit Note (Sales Return) ₹50,000 => Net Sales ₹1,50,000
        conn.execute(
            text(
                """
                INSERT INTO vouchers (id, company_id, voucher_date, voucher_type, base_voucher_type,
                                      voucher_number, party_ledger_name, total_amount, is_cancelled, is_optional, is_deleted)
                VALUES
                    (1, 1, '2026-06-10', 'Sales', 'Sales', 'S-01', 'Customer A', 200000.00, FALSE, FALSE, FALSE),
                    (2, 1, '2026-06-15', 'Credit Note', 'Credit Note', 'CN-01', 'Customer A', 50000.00, FALSE, FALSE, FALSE)
                """
            )
        )
        conn.execute(
            text(
                """
                INSERT INTO voucher_ledger_entries (id, company_id, voucher_id, voucher_date, ledger_id, ledger_name, amount, debit_amount, credit_amount)
                VALUES
                    (1, 1, 1, '2026-06-10', 2, 'Customer A', -200000.00, 200000.00, 0.00),
                    (2, 1, 1, '2026-06-10', 3, 'Sales A/c', 200000.00, 0.00, 200000.00),
                    (3, 1, 2, '2026-06-15', 3, 'Sales A/c', -50000.00, 50000.00, 0.00),
                    (4, 1, 2, '2026-06-15', 2, 'Customer A', 50000.00, 0.00, 50000.00)
                """
            )
        )

    comp = fetch_companies(ro_engine)[0]
    snap = extract_company_snapshot(ro_engine, comp, as_of_date=date(2026, 7, 1))

    assert snap.statements.opening_stock == Decimal("200000.00")
    assert snap.statements.closing_stock == Decimal("120000.00")
    assert snap.statements.total_sales == Decimal("150000.00")
    # GP = (Net Sales 1.5L + Closing Stock 1.2L) - Opening Stock 2.0L = ₹70,000
    assert snap.statements.gross_profit == Decimal("70000.00")
    assert snap.statements.net_profit == Decimal("70000.00")
    # Assets: Cash 3L + Debtor 1.5L + Closing Stock 1.2L = 5.7L
    # Liab: Capital 5L + NP 0.7L = 5.7L -> TALLIED to ₹0.00!
    assert snap.statements.is_tallied is True
    assert snap.statements.total_assets == Decimal("570000.00")
    assert snap.statements.total_liabilities == Decimal("570000.00")

    # Credit Note appears as negative return in Sales & Purchase register
    cn_rows = [r for r in snap.sales_purchase if r.base_voucher_type == "Credit Note"]
    assert len(cn_rows) == 1
    assert cn_rows[0].amount == Decimal("-50000.00")


def test_multi_year_fy_slicing_keeps_balance_sheet_tallied(tally_db):
    """When fy_start/fy_end are set on a multi-year company, prior FY revenue rolls into Retained Earnings."""
    seed_engine, ro_engine = tally_db
    with seed_engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO companies (id, guid, name, books_from, is_active) "
                "VALUES (1, 'g-my', 'MultiYear Ltd', '2025-04-01', TRUE)"
            )
        )
        conn.execute(
            text(
                """
                INSERT INTO ledgers (id, company_id, name, primary_group, nature, is_revenue, affects_gross_profit, is_cash_or_bank, opening_balance)
                VALUES
                    (1, 1, 'Capital', 'Capital Account', 'Liabilities', FALSE, FALSE, FALSE, 100000),
                    (2, 1, 'Cash', 'Cash-in-Hand', 'Assets', FALSE, FALSE, TRUE, -100000),
                    (3, 1, 'Sales', 'Sales Accounts', 'Income', TRUE, TRUE, FALSE, 0)
                """
            )
        )
        # FY 2025-26 sale of ₹50,000 + FY 2026-27 sale of ₹80,000
        conn.execute(
            text(
                """
                INSERT INTO vouchers (id, company_id, voucher_date, voucher_type, base_voucher_type, voucher_number, total_amount, is_cancelled, is_optional, is_deleted)
                VALUES
                    (1, 1, '2025-10-01', 'Sales', 'Sales', 'OLD-1', 50000, FALSE, FALSE, FALSE),
                    (2, 1, '2026-05-01', 'Sales', 'Sales', 'NEW-1', 80000, FALSE, FALSE, FALSE)
                """
            )
        )
        conn.execute(
            text(
                """
                INSERT INTO voucher_ledger_entries (id, company_id, voucher_id, voucher_date, ledger_id, ledger_name, amount, debit_amount, credit_amount)
                VALUES
                    (1, 1, 1, '2025-10-01', 2, 'Cash', -50000, 50000, 0),
                    (2, 1, 1, '2025-10-01', 3, 'Sales', 50000, 0, 50000),
                    (3, 1, 2, '2026-05-01', 2, 'Cash', -80000, 80000, 0),
                    (4, 1, 2, '2026-05-01', 3, 'Sales', 80000, 0, 80000)
                """
            )
        )

    comp = fetch_companies(ro_engine)[0]
    snap = extract_company_snapshot(
        ro_engine,
        comp,
        fy_start=date(2026, 4, 1),
        fy_end=date(2027, 3, 31),
        as_of_date=date(2026, 12, 1),
    )

    assert snap.financial_year == "FY 2026-27"
    # Only FY 2026-27 sales appear in current P&L
    assert snap.statements.total_sales == Decimal("80000.00")
    assert snap.statements.net_profit == Decimal("80000.00")
    # Cash opening for FY 2026-27 = 100k + 50k prior year = 150k; closing = 230k!
    assert snap.cash_bank_accounts[0].opening_balance == Decimal("150000.00")
    assert snap.cash_bank_accounts[0].closing_balance == Decimal("230000.00")
    # Balance Sheet: Assets (Cash 230k) == Liab (Capital 100k + Prior Retained 50k + Current NP 80k = 230k)!
    assert snap.statements.is_tallied is True
    assert snap.statements.total_assets == Decimal("230000.00")
    assert snap.statements.total_liabilities == Decimal("230000.00")


def test_cli_verify_only_and_once_exit_codes(tmp_path: Path, monkeypatch):
    db_file = tmp_path / "cli_test.db"
    seed_engine, ro_engine = init_test_db(db_file)
    _seed_kushal_agro_base(seed_engine)
    ro_engine.dispose()
    seed_engine.dispose()

    sa_file = tmp_path / "sa.json"
    sa_file.write_text(
        json.dumps(
            {
                "type": "service_account",
                "client_email": "sync-bot@demo.iam.gserviceaccount.com",
                "private_key": "-----BEGIN PRIVATE KEY-----\nTEST\n-----END PRIVATE KEY-----\n",
                "token_uri": "https://oauth2.googleapis.com/token",
            }
        ),
        encoding="utf-8",
    )

    cfg_file = tmp_path / "sheets_config.yaml"
    cfg_file.write_text(
        'companies:\n  "Kushal Agro Industries (2026-2027)": "SHEET_CLI_1"\n',
        encoding="utf-8",
    )
    state_file = tmp_path / "state.json"

    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db_file.as_posix()}")
    monkeypatch.setenv("GOOGLE_SERVICE_ACCOUNT_FILE", str(sa_file))
    monkeypatch.delenv("GOOGLE_SERVICE_ACCOUNT_JSON", raising=False)
    monkeypatch.delenv("SHEETS_CONFIG_YAML", raising=False)

    fake_sheet = FakeSpreadsheet("SHEET_CLI_1", "Kushal Sheet")
    fake_client = FakeGspreadClient({"SHEET_CLI_1": fake_sheet})

    with patch("tally_sheets_sync.cli.create_gspread_client", return_value=fake_client):
        # 1. --verify-only exits 0 and makes zero cell writes
        rc_verify = cli.main(
            ["--verify-only", "--config", str(cfg_file), "--state-file", str(state_file)]
        )
        assert rc_verify == 0
        assert len(fake_sheet.values_batch_calls) == 0

        # 2. --once exits 0 and writes all 8 tabs
        rc_once = cli.main(
            ["--once", "--config", str(cfg_file), "--state-file", str(state_file)]
        )
        assert rc_once == 0
        assert len(fake_sheet.values_batch_calls) == 1

        # 3. Second --once skips with ZERO additional sheet writes!
        rc_skip = cli.main(
            ["--once", "--config", str(cfg_file), "--state-file", str(state_file)]
        )
        assert rc_skip == 0
        assert len(fake_sheet.values_batch_calls) == 1

        # 4. --once --force forces refresh
        rc_force = cli.main(
            ["--once", "--force", "--config", str(cfg_file), "--state-file", str(state_file)]
        )
        assert rc_force == 0
        assert len(fake_sheet.values_batch_calls) == 2

    # 5. Missing config file returns exit code 2
    rc_bad = cli.main(["--once", "--config", str(tmp_path / "does_not_exist.yaml")])
    assert rc_bad == 2


def test_health_endpoint_for_render():
    import urllib.request
    from tally_sheets_sync.health import HealthStatus, start_health_server

    status = HealthStatus(interval_seconds=60)
    status.update(cycles=3, last_cycle_ist="2026-12-04 15:35:00 IST", synced=1, skipped=0, errors=0)
    server = start_health_server(0, status)
    try:
        port = server.server_address[1]
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(f"http://127.0.0.1:{port}/health?ping=1", timeout=5) as resp:
            assert resp.status == 200
            body = json.loads(resp.read().decode("utf-8"))
            assert body["status"] == "ok"
            assert body["interval_seconds"] == 60
            assert body["cycles"] == 3
        head_req = urllib.request.Request(f"http://127.0.0.1:{port}/health", method="HEAD")
        with opener.open(head_req, timeout=5) as hresp:
            assert hresp.status == 200
    finally:
        server.shutdown()
        server.server_close()
