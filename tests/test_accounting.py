"""Tests for exact TallyPrime accounting math, Dr/Cr sign rules, and the Newbey Tractors lifecycle."""

from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal

from sqlalchemy import Engine, text

from tally_sheets_sync.extractor import (
    extract_company_snapshot,
    fetch_companies,
    indian_fy_bounds,
)


def _seed_kushal_agro_base(seed_engine: Engine) -> None:
    """Seed 'Kushal Agro Industries (2026-2027)' with Phase 1 of Newbey Tractors workflow."""
    with seed_engine.begin() as conn:
        conn.execute(
            text(
                """
                INSERT INTO companies (id, guid, name, formal_name, books_from, currency_symbol,
                                       gstin, state, last_mst_alter_id, last_vch_alter_id,
                                       last_sync_at, is_active)
                VALUES (1, 'guid-kushal-2627', 'Kushal Agro Industries (2026-2027)',
                        'Kushal Agro Industries', '2026-04-01', '₹',
                        '23AABCK1234F1Z5', 'Madhya Pradesh', 100, 200,
                        '2026-11-15 10:00:00', TRUE)
                """
            )
        )

        # Account groups
        groups = [
            (1, 1, "Capital Account", "", "Capital Account", "Capital Account", "Liabilities", False, False),
            (2, 1, "Sundry Debtors", "Current Assets", "Sundry Debtors", "Current Assets", "Assets", False, False),
            (3, 1, "Sundry Creditors", "Current Liabilities", "Sundry Creditors", "Current Liabilities", "Liabilities", False, False),
            (4, 1, "Bank Accounts", "Current Assets", "Bank Accounts", "Current Assets", "Assets", False, False),
            (5, 1, "Cash-in-Hand", "Current Assets", "Cash-in-Hand", "Current Assets", "Assets", False, False),
            (6, 1, "Bank OD A/c", "Loans (Liability)", "Bank OD A/c", "Loans (Liability)", "Liabilities", False, False),
            (7, 1, "Sales Accounts", "", "Sales Accounts", "Sales Accounts", "Income", True, True),
            (8, 1, "Purchase Accounts", "", "Purchase Accounts", "Purchase Accounts", "Expenses", True, True),
            (9, 1, "Indirect Expenses", "", "Indirect Expenses", "Indirect Expenses", "Expenses", True, False),
            (10, 1, "Stock-in-Hand", "Current Assets", "Stock-in-Hand", "Current Assets", "Assets", False, False),
        ]
        for g in groups:
            conn.execute(
                text(
                    """
                    INSERT INTO account_groups
                        (id, company_id, name, parent_name, primary_group, top_group,
                         nature, is_revenue, affects_gross_profit)
                    VALUES (:id, :cid, :name, :parent, :pg, :tg, :nat, :rev, :gp)
                    """
                ),
                {
                    "id": g[0], "cid": g[1], "name": g[2], "parent": g[3],
                    "pg": g[4], "tg": g[5], "nat": g[6], "rev": g[7], "gp": g[8],
                },
            )

        # Opening trial balance (perfectly balanced: SUM(opening_balance) == 0):
        #   HDFC Bank:       -100,000 (₹1,00,000 Dr available)
        #   Cash:             -50,000 (₹50,000 Dr available)
        #   Stock-in-Hand:   -600,000 (₹6,00,000 Dr opening stock)
        #   Old Farm Debtor: -200,000 (₹2,00,000 Dr opening receivable -> >90d overdue)
        #   Bank OD Account: +150,000 (₹1,50,000 Cr overdrawn)
        #   Steel Supplier:  +100,000 (₹1,00,000 Cr opening payable)
        #   Owner Capital:   +700,000 (₹7,00,000 Cr capital)
        # Check sum: -100k - 50k - 600k - 200k + 150k + 100k + 700k = 0!
        ledgers = [
            (1, 1, "Owner Capital", "Capital Account", "Capital Account", "Capital Account", "Liabilities", False, False, False, False, False, False, Decimal("700000.00"), 0, "", ""),
            (2, 1, "HDFC Bank", "Bank Accounts", "Bank Accounts", "Current Assets", "Assets", False, False, True, False, False, False, Decimal("-100000.00"), 0, "", ""),
            (3, 1, "Cash", "Cash-in-Hand", "Cash-in-Hand", "Current Assets", "Assets", False, False, True, False, False, False, Decimal("-50000.00"), 0, "", ""),
            (4, 1, "SBI OD Account", "Bank OD A/c", "Bank OD A/c", "Loans (Liability)", "Liabilities", False, False, True, False, False, False, Decimal("150000.00"), 0, "", ""),
            (5, 1, "Newbey Tractors", "Sundry Debtors", "Sundry Debtors", "Current Assets", "Assets", False, False, False, True, False, False, Decimal("0.00"), 30, "23AABCN9999K1Z1", "+91-9876543210"),
            (6, 1, "Old Farm Traders", "Sundry Debtors", "Sundry Debtors", "Current Assets", "Assets", False, False, False, True, False, False, Decimal("-200000.00"), 30, "23AABCO1111M1Z2", "9811122233"),
            (7, 1, "Steel Corp India", "Sundry Creditors", "Sundry Creditors", "Current Liabilities", "Liabilities", False, False, False, False, True, False, Decimal("100000.00"), 45, "23AABCS2222N1Z3", ""),
            (8, 1, "Sales Account", "Sales Accounts", "Sales Accounts", "Sales Accounts", "Income", True, True, False, False, False, False, Decimal("0.00"), 0, "", ""),
            (9, 1, "Purchase Account", "Purchase Accounts", "Purchase Accounts", "Purchase Accounts", "Expenses", True, True, False, False, False, False, Decimal("0.00"), 0, "", ""),
            (10, 1, "Factory Electricity", "Indirect Expenses", "Indirect Expenses", "Indirect Expenses", "Expenses", True, False, False, False, False, False, Decimal("0.00"), 0, "", ""),
            (11, 1, "Opening Inventory", "Stock-in-Hand", "Stock-in-Hand", "Current Assets", "Assets", False, False, False, False, False, False, Decimal("-600000.00"), 0, "", ""),
        ]
        for l in ledgers:
            conn.execute(
                text(
                    """
                    INSERT INTO ledgers
                        (id, company_id, name, parent_group_name, primary_group, top_group,
                         nature, is_revenue, affects_gross_profit, is_cash_or_bank,
                         is_debtor, is_creditor, is_gst_ledger, opening_balance,
                         credit_period_days, gstin, phone)
                    VALUES (:id, :cid, :name, :pgrp, :pg, :tg, :nat, :rev, :gp, :cb,
                            :deb, :cred, :gst, :op, :cpd, :gstin, :phone)
                    """
                ),
                {
                    "id": l[0], "cid": l[1], "name": l[2], "pgrp": l[3], "pg": l[4],
                    "tg": l[5], "nat": l[6], "rev": l[7], "gp": l[8], "cb": l[9],
                    "deb": l[10], "cred": l[11], "gst": l[12], "op": float(l[13]),
                    "cpd": l[14], "gstin": l[15], "phone": l[16],
                },
            )

        # Stock snapshot: Opening Stock ₹6,00,000 -> Closing Stock ₹4,00,000
        conn.execute(
            text(
                """
                INSERT INTO stock_snapshots (id, company_id, as_of_date, opening_stock_value, closing_stock_value)
                VALUES (1, 1, '2026-11-30', 600000.00, 400000.00)
                """
            )
        )

        # Voucher 1: Sales of 10 Trolleys worth ₹9,00,000 to Newbey Tractors (2026-11-01)
        conn.execute(
            text(
                """
                INSERT INTO vouchers
                    (id, company_id, guid, alter_id, voucher_date, voucher_type, base_voucher_type,
                     voucher_number, party_ledger_name, narration, total_amount,
                     is_cancelled, is_optional, is_postdated, is_deleted)
                VALUES
                    (1, 1, 'v-1', 101, '2026-11-01', 'Sales', 'Sales', 'INV-001',
                     'Newbey Tractors', 'Sold 10 agricultural trolleys', 900000.00,
                     FALSE, FALSE, FALSE, FALSE)
                """
            )
        )
        conn.execute(
            text(
                """
                INSERT INTO voucher_ledger_entries
                    (id, company_id, voucher_id, voucher_date, ledger_id, ledger_name,
                     amount, debit_amount, credit_amount, is_party_ledger)
                VALUES
                    (1, 1, 1, '2026-11-01', 5, 'Newbey Tractors', -900000.00, 900000.00, 0.00, TRUE),
                    (2, 1, 1, '2026-11-01', 8, 'Sales Account', 900000.00, 0.00, 900000.00, FALSE)
                """
            )
        )
        conn.execute(
            text(
                """
                INSERT INTO voucher_inventory_entries
                    (id, company_id, voucher_id, voucher_date, stock_item_id, stock_item_name,
                     is_inward, quantity, unit, rate, amount)
                VALUES (1, 1, 1, '2026-11-01', 1, 'Trolley', FALSE, 10, 'Trolleys', 90000.00, 900000.00)
                """
            )
        )
        conn.execute(
            text(
                """
                INSERT INTO bill_allocations
                    (id, company_id, voucher_id, ledger_entry_id, ledger_id, voucher_date,
                     bill_name, bill_type, amount, credit_period_days, due_date)
                VALUES (1, 1, 1, 1, 5, '2026-11-01', 'INV-001', 'New Ref', -900000.00, 30, '2026-12-01')
                """
            )
        )

        # Voucher 2: Receipt of ₹5,00,000 from Newbey Tractors into HDFC Bank (2026-11-10)
        conn.execute(
            text(
                """
                INSERT INTO vouchers
                    (id, company_id, guid, alter_id, voucher_date, voucher_type, base_voucher_type,
                     voucher_number, party_ledger_name, narration, total_amount,
                     is_cancelled, is_optional, is_postdated, is_deleted)
                VALUES
                    (2, 1, 'v-2', 102, '2026-11-10', 'Receipt', 'Receipt', 'RCP-001',
                     'Newbey Tractors', 'Part payment via NEFT', 500000.00,
                     FALSE, FALSE, FALSE, FALSE)
                """
            )
        )
        conn.execute(
            text(
                """
                INSERT INTO voucher_ledger_entries
                    (id, company_id, voucher_id, voucher_date, ledger_id, ledger_name,
                     amount, debit_amount, credit_amount, is_party_ledger)
                VALUES
                    (3, 1, 2, '2026-11-10', 2, 'HDFC Bank', -500000.00, 500000.00, 0.00, FALSE),
                    (4, 1, 2, '2026-11-10', 5, 'Newbey Tractors', 500000.00, 0.00, 500000.00, TRUE)
                """
            )
        )
        conn.execute(
            text(
                """
                INSERT INTO bill_allocations
                    (id, company_id, voucher_id, ledger_entry_id, ledger_id, voucher_date,
                     bill_name, bill_type, amount, credit_period_days, due_date)
                VALUES (2, 1, 2, 4, 5, '2026-11-10', 'INV-001', 'Agst Ref', 500000.00, 30, '2026-12-01')
                """
            )
        )

        # Voucher 3: Purchase of raw steel ₹3,00,000 from Steel Corp India (2026-11-05)
        conn.execute(
            text(
                """
                INSERT INTO vouchers
                    (id, company_id, guid, alter_id, voucher_date, voucher_type, base_voucher_type,
                     voucher_number, party_ledger_name, narration, total_amount,
                     is_cancelled, is_optional, is_postdated, is_deleted)
                VALUES
                    (3, 1, 'v-3', 103, '2026-11-05', 'Purchase', 'Purchase', 'PUR-001',
                     'Steel Corp India', 'Raw steel plates', 300000.00,
                     FALSE, FALSE, FALSE, FALSE)
                """
            )
        )
        conn.execute(
            text(
                """
                INSERT INTO voucher_ledger_entries
                    (id, company_id, voucher_id, voucher_date, ledger_id, ledger_name,
                     amount, debit_amount, credit_amount, is_party_ledger)
                VALUES
                    (5, 1, 3, '2026-11-05', 9, 'Purchase Account', -300000.00, 300000.00, 0.00, FALSE),
                    (6, 1, 3, '2026-11-05', 7, 'Steel Corp India', 300000.00, 0.00, 300000.00, TRUE)
                """
            )
        )

        # Voucher 4: Payment of ₹1,50,000 to Steel Corp India + ₹20,000 Electricity from Cash (2026-11-12)
        conn.execute(
            text(
                """
                INSERT INTO vouchers
                    (id, company_id, guid, alter_id, voucher_date, voucher_type, base_voucher_type,
                     voucher_number, party_ledger_name, narration, total_amount,
                     is_cancelled, is_optional, is_postdated, is_deleted)
                VALUES
                    (4, 1, 'v-4', 104, '2026-11-12', 'Payment', 'Payment', 'PAY-001',
                     'Steel Corp India', 'Supplier payment', 150000.00,
                     FALSE, FALSE, FALSE, FALSE),
                    (5, 1, 'v-5', 105, '2026-11-14', 'Payment', 'Payment', 'PAY-002',
                     'Factory Electricity', 'Nov power bill', 20000.00,
                     FALSE, FALSE, FALSE, FALSE)
                """
            )
        )
        conn.execute(
            text(
                """
                INSERT INTO voucher_ledger_entries
                    (id, company_id, voucher_id, voucher_date, ledger_id, ledger_name,
                     amount, debit_amount, credit_amount, is_party_ledger)
                VALUES
                    (7, 1, 4, '2026-11-12', 7, 'Steel Corp India', -150000.00, 150000.00, 0.00, TRUE),
                    (8, 1, 4, '2026-11-12', 2, 'HDFC Bank', 150000.00, 0.00, 150000.00, FALSE),
                    (9, 1, 5, '2026-11-14', 10, 'Factory Electricity', -20000.00, 20000.00, 0.00, FALSE),
                    (10, 1, 5, '2026-11-14', 3, 'Cash', 20000.00, 0.00, 20000.00, FALSE)
                """
            )
        )

        # INVALID vouchers that MUST BE IGNORED (deleted, cancelled, optional)!
        conn.execute(
            text(
                """
                INSERT INTO vouchers
                    (id, company_id, guid, alter_id, voucher_date, voucher_type, base_voucher_type,
                     voucher_number, party_ledger_name, narration, total_amount,
                     is_cancelled, is_optional, is_postdated, is_deleted)
                VALUES
                    (91, 1, 'v-del', 191, '2026-11-15', 'Sales', 'Sales', 'INV-DEL', 'Newbey Tractors', 'Deleted', 999999.00, FALSE, FALSE, FALSE, TRUE),
                    (92, 1, 'v-can', 192, '2026-11-15', 'Sales', 'Sales', 'INV-CAN', 'Newbey Tractors', 'Cancelled', 888888.00, TRUE, FALSE, FALSE, FALSE),
                    (93, 1, 'v-opt', 193, '2026-11-15', 'Sales', 'Sales', 'INV-OPT', 'Newbey Tractors', 'Optional quote', 777777.00, FALSE, TRUE, FALSE, FALSE)
                """
            )
        )
        conn.execute(
            text(
                """
                INSERT INTO voucher_ledger_entries
                    (id, company_id, voucher_id, voucher_date, ledger_id, ledger_name,
                     amount, debit_amount, credit_amount, is_party_ledger)
                VALUES
                    (91, 1, 91, '2026-11-15', 5, 'Newbey Tractors', -999999.00, 999999.00, 0.00, TRUE),
                    (92, 1, 91, '2026-11-15', 8, 'Sales Account', 999999.00, 0.00, 999999.00, FALSE),
                    (93, 1, 92, '2026-11-15', 5, 'Newbey Tractors', -888888.00, 888888.00, 0.00, TRUE),
                    (94, 1, 92, '2026-11-15', 8, 'Sales Account', 888888.00, 0.00, 888888.00, FALSE),
                    (95, 1, 93, '2026-11-15', 5, 'Newbey Tractors', -777777.00, 777777.00, 0.00, TRUE),
                    (96, 1, 93, '2026-11-15', 8, 'Sales Account', 777777.00, 0.00, 777777.00, FALSE)
                """
            )
        )


def test_newbey_tractors_full_lifecycle_9L_to_5L_to_4L_to_0(tally_db):
    """Verify exact Newbey Tractors scenario: ₹9L sale -> ₹5L receipt -> ₹4L final receipt -> ₹0 PAID."""
    seed_engine, ro_engine = tally_db
    _seed_kushal_agro_base(seed_engine)

    # ---------------- STAGE 1: ₹9L sold, ₹5L received -> ₹4L PENDING ----------------
    companies = fetch_companies(ro_engine)
    assert len(companies) == 1
    comp = companies[0]

    snap1 = extract_company_snapshot(
        ro_engine,
        comp,
        as_of_date=date(2026, 11, 20),
        sync_timestamp=datetime(2026, 11, 20, 6, 0, tzinfo=timezone.utc),
    )

    # Debtors check (sorted highest balance first -> Newbey Tractors ₹4L, Old Farm Traders ₹2L)
    debtors_map = {d.party_name: d for d in snap1.debtors}
    nt1 = debtors_map["Newbey Tractors"]
    assert nt1.opening == Decimal("0.00")
    assert nt1.total_billed == Decimal("900000.00")
    assert nt1.total_received == Decimal("500000.00")
    assert nt1.balance_left == Decimal("400000.00")
    assert nt1.age_0_30 == Decimal("400000.00")
    assert nt1.age_90_plus == Decimal("0.00")
    assert nt1.status == "PENDING"

    # Old Farm Traders opening receivable (before 2026-04-01) is >90d OVERDUE
    old1 = debtors_map["Old Farm Traders"]
    assert old1.balance_left == Decimal("200000.00")
    assert old1.age_90_plus == Decimal("200000.00")
    assert old1.status == "OVERDUE"
    assert snap1.kpis.overdue_90_plus == Decimal("200000.00")

    # Cash & Bank check: HDFC Bank opening ₹1L + ₹5L receipt - ₹1.5L supplier pay = ₹4.5L
    cb_map1 = {a.account_name: a for a in snap1.cash_bank_accounts}
    assert cb_map1["HDFC Bank"].opening_balance == Decimal("100000.00")
    assert cb_map1["HDFC Bank"].total_inflow == Decimal("500000.00")
    assert cb_map1["HDFC Bank"].total_outflow == Decimal("150000.00")
    assert cb_map1["HDFC Bank"].closing_balance == Decimal("450000.00")
    assert cb_map1["Cash"].closing_balance == Decimal("30000.00")
    # Bank OD drawn ₹1,50,000 Cr shows as -₹1,50,000.00 available
    assert cb_map1["SBI OD Account"].closing_balance == Decimal("-150000.00")
    assert snap1.kpis.cash_and_bank_total == Decimal("330000.00")

    # Creditors check: Steel Corp opening ₹1L + ₹3L purchase - ₹1.5L paid = ₹2.5L PENDING
    cred_map = {c.party_name: c for c in snap1.creditors}
    assert cred_map["Steel Corp India"].opening == Decimal("100000.00")
    assert cred_map["Steel Corp India"].total_purchased == Decimal("300000.00")
    assert cred_map["Steel Corp India"].total_paid == Decimal("150000.00")
    assert cred_map["Steel Corp India"].balance_left == Decimal("250000.00")
    assert cred_map["Steel Corp India"].status == "PENDING"

    # Sales & Purchase check: includes item qty "10 Trolleys" & excludes deleted/cancelled/optional
    assert len(snap1.sales_purchase) == 2
    sale_row = [r for r in snap1.sales_purchase if r.base_voucher_type == "Sales"][0]
    assert sale_row.party_name == "Newbey Tractors"
    assert sale_row.items_summary == "10 Trolleys"
    assert sale_row.amount == Decimal("900000.00")

    # Trading, P&L, and Balance Sheet EXACT ₹0.00 TALLY check!
    # Gross Profit = (Sales 9L + Closing Stock 4L) - (Opening Stock 6L + Purchases 3L) = 13L - 9L = ₹4,00,000
    # Net Profit = GP 4L - Indirect Exp (Electricity 20k) = ₹3,80,000
    assert snap1.statements.total_sales == Decimal("900000.00")
    assert snap1.statements.total_purchases == Decimal("300000.00")
    assert snap1.statements.gross_profit == Decimal("400000.00")
    assert snap1.statements.net_profit == Decimal("380000.00")
    assert snap1.statements.is_tallied is True
    assert snap1.statements.tally_difference == Decimal("0.00")
    assert snap1.statements.total_liabilities == snap1.statements.total_assets
    # Verify exact BS total:
    # Assets = HDFC (4.5L) + Cash (0.3L) + Debtors (6L) + Closing Stock (4L) = ₹14,80,000
    # Liabilities = Capital (7L) + SBI OD (1.5L) + Creditors (2.5L) + Net Profit (3.8L) = ₹14,80,000
    assert snap1.statements.total_assets == Decimal("1480000.00")
    assert snap1.statements.total_liabilities == Decimal("1480000.00")

    # ---------------- STAGE 2: Newbey Tractors pays final ₹4,00,000 ----------------
    with seed_engine.begin() as conn:
        conn.execute(
            text(
                """
                INSERT INTO vouchers
                    (id, company_id, guid, alter_id, voucher_date, voucher_type, base_voucher_type,
                     voucher_number, party_ledger_name, narration, total_amount,
                     is_cancelled, is_optional, is_postdated, is_deleted)
                VALUES
                    (6, 1, 'v-6', 205, '2026-11-25', 'Receipt', 'Receipt', 'RCP-002',
                     'Newbey Tractors', 'Final balance received via RTGS', 400000.00,
                     FALSE, FALSE, FALSE, FALSE)
                """
            )
        )
        conn.execute(
            text(
                """
                INSERT INTO voucher_ledger_entries
                    (id, company_id, voucher_id, voucher_date, ledger_id, ledger_name,
                     amount, debit_amount, credit_amount, is_party_ledger)
                VALUES
                    (11, 1, 6, '2026-11-25', 2, 'HDFC Bank', -400000.00, 400000.00, 0.00, FALSE),
                    (12, 1, 6, '2026-11-25', 5, 'Newbey Tractors', 400000.00, 0.00, 400000.00, TRUE)
                """
            )
        )
        conn.execute(
            text(
                """
                INSERT INTO bill_allocations
                    (id, company_id, voucher_id, ledger_entry_id, ledger_id, voucher_date,
                     bill_name, bill_type, amount, credit_period_days, due_date)
                VALUES (3, 1, 6, 12, 5, '2026-11-25', 'INV-001', 'Agst Ref', 400000.00, 30, '2026-12-01')
                """
            )
        )
        conn.execute(text("UPDATE companies SET last_vch_alter_id = 205 WHERE id = 1"))

    comp2 = fetch_companies(ro_engine)[0]
    snap2 = extract_company_snapshot(
        ro_engine,
        comp2,
        as_of_date=date(2026, 11, 26),
        sync_timestamp=datetime(2026, 11, 26, 8, 0, tzinfo=timezone.utc),
    )

    # 1. Debtors Summary updates ₹5L -> ₹9L received, ₹4L -> ₹0 left, PENDING -> PAID!
    nt2 = {d.party_name: d for d in snap2.debtors}["Newbey Tractors"]
    assert nt2.total_billed == Decimal("900000.00")
    assert nt2.total_received == Decimal("900000.00")
    assert nt2.balance_left == Decimal("0.00")
    assert nt2.age_0_30 == Decimal("0.00")
    assert nt2.status == "PAID"

    # 2. Cash & Bank Book reflects +₹4,00,000 inflow into HDFC Bank & updated live running balance!
    hdfc_entries = [e for e in snap2.cash_bank_entries if e.account_name == "HDFC Bank"]
    assert len(hdfc_entries) == 3
    assert hdfc_entries[0].net_impact == Decimal("500000.00")
    assert hdfc_entries[0].running_balance == Decimal("600000.00")
    assert hdfc_entries[1].net_impact == Decimal("-150000.00")
    assert hdfc_entries[1].running_balance == Decimal("450000.00")
    assert hdfc_entries[2].net_impact == Decimal("400000.00")
    assert hdfc_entries[2].counterparty == "Newbey Tractors"
    assert hdfc_entries[2].running_balance == Decimal("850000.00")

    cb_map2 = {a.account_name: a for a in snap2.cash_bank_accounts}
    assert cb_map2["HDFC Bank"].closing_balance == Decimal("850000.00")

    # 3. All Entries (powering Party Ledger) shows +₹9L ("10 Trolleys"), -₹5L, -₹4L -> running balance ₹0!
    nt_entries = [e for e in snap2.all_entries if e.ledger_name == "Newbey Tractors"]
    assert len(nt_entries) == 3
    assert nt_entries[0].signed_impact == Decimal("900000.00")
    assert nt_entries[0].items_summary == "10 Trolleys"
    assert nt_entries[1].signed_impact == Decimal("-500000.00")
    assert nt_entries[2].signed_impact == Decimal("-400000.00")

    running = Decimal("0.00")
    running_seq = []
    for e in nt_entries:
        running += e.signed_impact
        running_seq.append(running)
    assert running_seq == [Decimal("900000.00"), Decimal("400000.00"), Decimal("0.00")]

    # Balance Sheet still tallies to exact ₹0.00!
    assert snap2.statements.is_tallied is True
    assert snap2.statements.total_assets == Decimal("1480000.00")
    assert snap2.statements.total_liabilities == Decimal("1480000.00")


def test_debtors_ageing_fifo_fallback_all_four_buckets(tally_db):
    """Debtors without bill_allocations age accurately across 0-30, 31-60, 61-90, and 90+d via FIFO."""
    seed_engine, ro_engine = tally_db
    with seed_engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO companies (id, guid, name, books_from, is_active) "
                "VALUES (1, 'g1', 'Ageing Co', '2026-04-01', TRUE)"
            )
        )
        conn.execute(
            text(
                """
                INSERT INTO ledgers (id, company_id, name, primary_group, nature, is_debtor, is_revenue, affects_gross_profit, opening_balance)
                VALUES
                    (1, 1, 'Multi Bucket Debtor', 'Sundry Debtors', 'Assets', TRUE, FALSE, FALSE, 0),
                    (2, 1, 'Sales', 'Sales Accounts', 'Income', FALSE, TRUE, TRUE, 0),
                    (3, 1, 'Cash', 'Cash-in-Hand', 'Assets', FALSE, FALSE, FALSE, 0)
                """
            )
        )
        # Invoices as of 2026-12-01:
        # 2026-08-01 (122d -> 90+d): ₹100 (₹40 settled by receipt -> ₹60 left in 90+d)
        # 2026-09-15 (77d  -> 61-90d): ₹200
        # 2026-10-15 (47d  -> 31-60d): ₹300
        # 2026-11-20 (11d  -> 0-30d):  ₹400
        vouchers = [
            (1, "2026-08-01", "Sales", 100.0),
            (2, "2026-09-15", "Sales", 200.0),
            (3, "2026-10-15", "Sales", 300.0),
            (4, "2026-11-20", "Sales", 400.0),
            (5, "2026-11-25", "Receipt", 40.0),
        ]
        for vid, vdt, vtype, amt in vouchers:
            conn.execute(
                text(
                    "INSERT INTO vouchers (id, company_id, voucher_date, voucher_type, base_voucher_type, "
                    "voucher_number, party_ledger_name, total_amount, is_cancelled, is_optional, is_deleted) "
                    "VALUES (:id, 1, :dt, :vt, :vt, :vno, 'Multi Bucket Debtor', :amt, FALSE, FALSE, FALSE)"
                ),
                {"id": vid, "dt": vdt, "vt": vtype, "vno": f"V{vid}", "amt": amt},
            )
            if vtype == "Sales":
                conn.execute(
                    text(
                        "INSERT INTO voucher_ledger_entries (id, company_id, voucher_id, voucher_date, ledger_id, ledger_name, amount, debit_amount, credit_amount) "
                        "VALUES (:e1, 1, :vid, :dt, 1, 'Multi Bucket Debtor', :neg, :amt, 0), "
                        "(:e2, 1, :vid, :dt, 2, 'Sales', :amt, 0, :amt)"
                    ),
                    {"e1": vid * 2, "e2": vid * 2 + 1, "vid": vid, "dt": vdt, "amt": amt, "neg": -amt},
                )
            else:
                conn.execute(
                    text(
                        "INSERT INTO voucher_ledger_entries (id, company_id, voucher_id, voucher_date, ledger_id, ledger_name, amount, debit_amount, credit_amount) "
                        "VALUES (:e1, 1, :vid, :dt, 3, 'Cash', :neg, :amt, 0), "
                        "(:e2, 1, :vid, :dt, 1, 'Multi Bucket Debtor', :amt, 0, :amt)"
                    ),
                    {"e1": vid * 2, "e2": vid * 2 + 1, "vid": vid, "dt": vdt, "amt": amt, "neg": -amt},
                )

    comp = fetch_companies(ro_engine)[0]
    snap = extract_company_snapshot(ro_engine, comp, as_of_date=date(2026, 12, 1))
    d = snap.debtors[0]
    assert d.balance_left == Decimal("960.00")
    assert d.age_90_plus == Decimal("60.00")
    assert d.age_61_90 == Decimal("200.00")
    assert d.age_31_60 == Decimal("300.00")
    assert d.age_0_30 == Decimal("400.00")
    assert d.age_0_30 + d.age_31_60 + d.age_61_90 + d.age_90_plus == d.balance_left
    assert d.status == "OVERDUE"


def test_indian_financial_year_bounds():
    assert indian_fy_bounds(date(2026, 4, 1)) == (date(2026, 4, 1), date(2027, 3, 31), "FY 2026-27")
    assert indian_fy_bounds(date(2027, 3, 31)) == (date(2026, 4, 1), date(2027, 3, 31), "FY 2026-27")
    assert indian_fy_bounds(date(2026, 3, 31)) == (date(2025, 4, 1), date(2026, 3, 31), "FY 2025-26")
    assert indian_fy_bounds(date(2026, 12, 3)) == (date(2026, 4, 1), date(2027, 3, 31), "FY 2026-27")


def test_large_company_6500_vouchers_20000_entries_performance(tally_db):
    """Ensure extracting 6,500+ vouchers & 19,500+ ledger rows runs fast and tallies to ₹0.00."""
    seed_engine, ro_engine = tally_db
    num_vouchers = 6500

    with seed_engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO companies (id, guid, name, books_from, last_vch_alter_id, is_active) "
                "VALUES (1, 'g-big', 'Large Agro Corp (2026-2027)', '2026-04-01', 6500, TRUE)"
            )
        )
        conn.execute(
            text(
                """
                INSERT INTO ledgers (id, company_id, name, primary_group, nature, is_revenue, affects_gross_profit, is_cash_or_bank, is_debtor, is_gst_ledger, opening_balance)
                VALUES
                    (1, 1, 'Bulk Customer', 'Sundry Debtors', 'Assets', FALSE, FALSE, FALSE, TRUE, FALSE, 0),
                    (2, 1, 'Sales Account', 'Sales Accounts', 'Income', TRUE, TRUE, FALSE, FALSE, FALSE, 0),
                    (3, 1, 'Output CGST', 'Duties & Taxes', 'Liabilities', FALSE, FALSE, FALSE, FALSE, TRUE, 0)
                """
            )
        )
        v_rows = [
            {
                "id": i,
                "vdt": "2026-10-15",
                "vno": f"INV-{i:05d}",
            }
            for i in range(1, num_vouchers + 1)
        ]
        conn.execute(
            text(
                "INSERT INTO vouchers (id, company_id, voucher_date, voucher_type, base_voucher_type, "
                "voucher_number, party_ledger_name, total_amount, is_cancelled, is_optional, is_deleted) "
                "VALUES (:id, 1, :vdt, 'Sales', 'Sales', :vno, 'Bulk Customer', 1180.00, FALSE, FALSE, FALSE)"
            ),
            v_rows,
        )
        # 3 ledger entries per voucher = 19,500 ledger entry rows
        e_rows = []
        eid = 1
        for i in range(1, num_vouchers + 1):
            e_rows.append({"id": eid, "vid": i, "lid": 1, "lname": "Bulk Customer", "amt": -1180.00, "dr": 1180.00, "cr": 0.00})
            e_rows.append({"id": eid + 1, "vid": i, "lid": 2, "lname": "Sales Account", "amt": 1000.00, "dr": 0.00, "cr": 1000.00})
            e_rows.append({"id": eid + 2, "vid": i, "lid": 3, "lname": "Output CGST", "amt": 180.00, "dr": 0.00, "cr": 180.00})
            eid += 3
        conn.execute(
            text(
                "INSERT INTO voucher_ledger_entries (id, company_id, voucher_id, voucher_date, "
                "ledger_id, ledger_name, amount, debit_amount, credit_amount) "
                "VALUES (:id, 1, :vid, '2026-10-15', :lid, :lname, :amt, :dr, :cr)"
            ),
            e_rows,
        )

    comp = fetch_companies(ro_engine)[0]
    snap = extract_company_snapshot(ro_engine, comp, as_of_date=date(2026, 11, 1))

    assert len(snap.all_entries) == 19500
    assert len(snap.sales_purchase) == 6500
    assert snap.kpis.total_sales == Decimal("6500000.00")
    assert snap.kpis.total_receivables == Decimal("7670000.00")
    assert snap.statements.is_tallied is True
    assert snap.statements.tally_difference == Decimal("0.00")


def test_bills_receivable_exact_tally_rules_advance_opening_and_creditor_debit(tally_db):
    """Verify Bills Receivable handles New Ref, Agst Ref, Advance, opening bills, and Creditor debit bills."""
    seed_engine, ro_engine = tally_db
    with seed_engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO companies (id, guid, name, books_from, is_active) "
                "VALUES (1, 'g-br', 'Bills Co', '2026-04-01', TRUE)"
            )
        )
        conn.execute(
            text(
                """
                INSERT INTO ledgers (id, company_id, name, primary_group, nature, is_debtor, is_creditor, is_revenue, affects_gross_profit, opening_balance)
                VALUES
                    (1, 1, 'Alpha Tractors', 'Sundry Debtors', 'Assets', TRUE, FALSE, FALSE, FALSE, -150000),
                    (2, 1, 'Beta Advance Co', 'Sundry Debtors', 'Assets', TRUE, FALSE, FALSE, FALSE, 0),
                    (3, 1, 'Gamma Supplier', 'Sundry Creditors', 'Liabilities', FALSE, TRUE, FALSE, FALSE, 50000),
                    (4, 1, 'Sales', 'Sales Accounts', 'Income', FALSE, FALSE, TRUE, TRUE, 0),
                    (5, 1, 'Bank', 'Bank Accounts', 'Assets', FALSE, FALSE, FALSE, FALSE, 100000)
                """
            )
        )
        # V1: Alpha partial receipt ₹50k Agst Ref '25-26' -> leaves ₹1,00,000 pending on '25-26'
        # V2: Alpha new sale ₹2,35,000 New Ref 'KAI/353'
        # V3: Beta Advance receipt ₹2,00,000 Advance 'KAI/81'
        # V4: Beta Sales ₹2,00,000 Agst Ref 'KAI/81' -> fully settled (0 pending!)
        # V5: Gamma Supplier Debit Note ₹9,180 New Ref 'SMS/5300' -> receivable debit bill on a Creditor!
        vouchers = [
            (1, "2026-05-23", "Receipt", "Alpha Tractors", 50000),
            (2, "2026-10-30", "Sales", "Alpha Tractors", 235000),
            (3, "2026-04-25", "Receipt", "Beta Advance Co", 200000),
            (4, "2026-05-11", "Sales", "Beta Advance Co", 200000),
            (5, "2026-11-06", "Debit Note", "Gamma Supplier", 9180),
        ]
        for vid, vdt, vt, party, amt in vouchers:
            conn.execute(
                text(
                    "INSERT INTO vouchers (id, company_id, voucher_date, voucher_type, base_voucher_type, "
                    "voucher_number, party_ledger_name, total_amount, is_cancelled, is_optional, is_deleted) "
                    "VALUES (:id, 1, :dt, :vt, :vt, :vno, :p, :amt, FALSE, FALSE, FALSE)"
                ),
                {"id": vid, "dt": vdt, "vt": vt, "vno": f"V{vid}", "p": party, "amt": amt},
            )
        vles = [
            (1, 1, "2026-05-23", 5, "Bank", -50000, 50000, 0),
            (2, 1, "2026-05-23", 1, "Alpha Tractors", 50000, 0, 50000),
            (3, 2, "2026-10-30", 1, "Alpha Tractors", -235000, 235000, 0),
            (4, 2, "2026-10-30", 4, "Sales", 235000, 0, 235000),
            (5, 3, "2026-04-25", 5, "Bank", -200000, 200000, 0),
            (6, 3, "2026-04-25", 2, "Beta Advance Co", 200000, 0, 200000),
            (7, 4, "2026-05-11", 2, "Beta Advance Co", -200000, 200000, 0),
            (8, 4, "2026-05-11", 4, "Sales", 200000, 0, 200000),
            (9, 5, "2026-11-06", 3, "Gamma Supplier", -9180, 9180, 0),
            (10, 5, "2026-11-06", 4, "Sales", 9180, 0, 9180),
        ]
        for eid, vid, dt, lid, lname, amt, dr, cr in vles:
            conn.execute(
                text(
                    "INSERT INTO voucher_ledger_entries (id, company_id, voucher_id, voucher_date, ledger_id, ledger_name, amount, debit_amount, credit_amount) "
                    "VALUES (:id, 1, :vid, :dt, :lid, :ln, :amt, :dr, :cr)"
                ),
                {"id": eid, "vid": vid, "dt": dt, "lid": lid, "ln": lname, "amt": amt, "dr": dr, "cr": cr},
            )
        bas = [
            (1, 1, 2, 1, "2026-05-23", "25-26", "Agst Ref", 50000, "2026-05-23"),
            (2, 2, 3, 1, "2026-10-30", "KAI/353", "New Ref", -235000, "2026-10-30"),
            (3, 3, 6, 2, "2026-04-25", "KAI/81", "Advance", 200000, "2026-04-25"),
            (4, 4, 7, 2, "2026-05-11", "KAI/81", "Agst Ref", -200000, "2026-05-11"),
            (5, 5, 9, 3, "2026-11-06", "SMS/5300", "New Ref", -9180, "2026-11-06"),
        ]
        for bid, vid, eid, lid, dt, bname, btype, amt, due in bas:
            conn.execute(
                text(
                    "INSERT INTO bill_allocations (id, company_id, voucher_id, ledger_entry_id, ledger_id, voucher_date, bill_name, bill_type, amount, due_date) "
                    "VALUES (:id, 1, :vid, :eid, :lid, :dt, :bn, :bt, :amt, :due)"
                ),
                {"id": bid, "vid": vid, "eid": eid, "lid": lid, "dt": dt, "bn": bname, "bt": btype, "amt": amt, "due": due},
            )

    comp = fetch_companies(ro_engine)[0]
    snap = extract_company_snapshot(ro_engine, comp, as_of_date=date(2026, 12, 11))

    br_by_party = {p.party_name: p for p in snap.bills_receivable}
    # Beta Advance Co settled completely via Advance + Agst Ref -> NOT in Bills Receivable!
    assert "Beta Advance Co" not in br_by_party
    # Alpha Tractors has '25-26' (₹1,00,000) + 'KAI/353' (₹2,35,000, 42 days overdue) = ₹3,35,000
    assert br_by_party["Alpha Tractors"].total_pending == Decimal("335000.00")
    refs = {b.ref_no: b for b in br_by_party["Alpha Tractors"].bills}
    assert refs["25-26"].pending_amount == Decimal("100000.00")
    assert refs["KAI/353"].pending_amount == Decimal("235000.00")
    assert refs["KAI/353"].overdue_days == 42
    # Creditor Debit Note bill appears in Bills Receivable (matches TallyPrime!)
    assert br_by_party["Gamma Supplier"].total_pending == Decimal("9180.00")
    assert br_by_party["Gamma Supplier"].bills[0].ref_no == "SMS/5300"
