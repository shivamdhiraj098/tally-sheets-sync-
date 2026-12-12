"""Read-only Supabase SQL extractor and exact TallyPrime accounting engine.

All calculations use fixed-point Decimal rounded to 2 decimal places (₹0.01)
following TallyPrime sign conventions:
  - Signed `amount` and `opening_balance`: NEGATIVE (<0) = Debit (Dr), POSITIVE (>0) = Credit (Cr)
  - Valid vouchers only: is_deleted = FALSE AND is_cancelled = FALSE AND is_optional = FALSE
  - Balance Sheet closing = opening_balance + SUM(amount)
      * Debtors / Cash / Bank / Assets: receivable/funds = -closing_balance
      * Creditors / Liabilities: payable = +closing_balance
  - Indian Financial Year: April 1 to March 31
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import Engine, text

from .db import readonly_connection
from .models import (
    ZERO,
    AllEntryRow,
    BillReceivableRow,
    CashBankAccountSummary,
    CashBankEntry,
    CompanyAccountingSnapshot,
    CompanyMetadata,
    CreditorRow,
    DashboardKPIs,
    DebtorRow,
    FinancialStatements,
    LedgerSummary,
    PartyBillsReceivable,
    SalesPurchaseRow,
    StatementLine,
)

try:
    IST = ZoneInfo("Asia/Kolkata")
except ZoneInfoNotFoundError:  # pragma: no cover - fallback when tzdata missing
    IST = timezone(timedelta(hours=5, minutes=30), name="IST")

TWO_DP = Decimal("0.01")
CASH_BANK_GROUPS = frozenset(
    {
        "cash-in-hand",
        "bank accounts",
        "bank od a/c",
        "bank occ a/c",
        "bank od",
        "bank occ",
    }
)
SALES_PURCHASE_BASE_TYPES_FULL = frozenset({"Sales", "Purchase", "Credit Note", "Debit Note"})
SALES_PURCHASE_BASE_TYPES_CORE = frozenset({"Sales", "Purchase"})


def q2(value: Any) -> Decimal:
    """Convert any numeric DB value to exact 2-decimal-place Decimal."""
    if value is None or value == "":
        return ZERO
    if isinstance(value, Decimal):
        return value.quantize(TWO_DP, rounding=ROUND_HALF_UP)
    return Decimal(str(value)).quantize(TWO_DP, rounding=ROUND_HALF_UP)


def _to_date(value: Any) -> date | None:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        return date.fromisoformat(value.strip()[:10])
    return None


def _to_datetime(value: Any) -> datetime | None:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value
    if isinstance(value, str):
        raw = value.strip().replace("Z", "+00:00")
        try:
            return datetime.fromisoformat(raw)
        except ValueError:
            return None
    return None


def now_ist() -> datetime:
    """Return current timezone-aware datetime in Indian Standard Time."""
    return datetime.now(tz=IST)


def format_ist(dt: datetime | None) -> str:
    """Format a datetime cleanly in IST (`YYYY-MM-DD HH:MM:SS IST`)."""
    if dt is None:
        return "N/A"
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(IST).strftime("%Y-%m-%d %H:%M:%S IST")


def indian_fy_bounds(ref_date: date) -> tuple[date, date, str]:
    """Return (fy_start, fy_end, label) for the Indian Financial Year (Apr 1 - Mar 31)."""
    start_year = ref_date.year if ref_date.month >= 4 else ref_date.year - 1
    fy_start = date(start_year, 4, 1)
    fy_end = date(start_year + 1, 3, 31)
    label = f"FY {start_year}-{str(start_year + 1)[-2:]}"
    return fy_start, fy_end, label


def format_qty(qty: Any) -> str:
    """Format inventory quantity cleanly without trailing zeroes (10.000 -> '10', 2.50 -> '2.5')."""
    if qty is None or qty == "":
        return ""
    d = abs(Decimal(str(qty)))
    normalized = format(d.normalize(), "f")
    if "." in normalized:
        normalized = normalized.rstrip("0").rstrip(".")
    return normalized or "0"


def format_items_summary(inv_rows: list[dict[str, Any]]) -> str:
    """Build concise item + quantity string like '10 Trolleys' or '10 Nos Trolley, 2 Nos Blade'."""
    if not inv_rows:
        return ""
    parts: list[str] = []
    for row in inv_rows:
        item_name = str(row.get("stock_item_name") or "").strip()
        unit = str(row.get("unit") or "").strip()
        qty_str = format_qty(row.get("quantity"))

        if qty_str and unit and item_name:
            # Avoid redundant text like "10 Trolleys Trolley"
            item_stem = item_name.lower().rstrip("s")
            if item_stem and item_stem in unit.lower():
                parts.append(f"{qty_str} {unit}")
            else:
                parts.append(f"{qty_str} {unit} {item_name}")
        elif qty_str and item_name:
            parts.append(f"{qty_str} {item_name}")
        elif qty_str and unit:
            parts.append(f"{qty_str} {unit}")
        elif item_name:
            parts.append(item_name)
    return ", ".join(parts)


def fetch_companies(engine: Engine) -> list[CompanyMetadata]:
    """Fetch lightweight company metadata + active/deleted voucher counts for change detection.

    Watches `last_mst_alter_id`, `last_vch_alter_id`, optional `last_reconcile_at`,
    and active/deleted voucher counts so pure Tally deletion reconciles are detected
    even when alter IDs do not change.
    """
    with readonly_connection(engine) as conn:
        rows = conn.execute(text("SELECT * FROM companies ORDER BY id")).mappings().all()

        vch_stats_rows = conn.execute(
            text(
                """
                SELECT company_id,
                       COALESCE(SUM(CASE WHEN is_deleted = FALSE AND is_cancelled = FALSE AND is_optional = FALSE THEN 1 ELSE 0 END), 0) AS active_vch,
                       COALESCE(SUM(CASE WHEN is_deleted = TRUE THEN 1 ELSE 0 END), 0) AS deleted_vch
                FROM vouchers
                GROUP BY company_id
                """
            )
        ).mappings().all()

    vch_stats_by_cid: dict[int, tuple[int, int]] = {
        int(r["company_id"]): (int(r["active_vch"] or 0), int(r["deleted_vch"] or 0))
        for r in vch_stats_rows
    }

    result: list[CompanyMetadata] = []
    for r in rows:
        cid = int(r["id"])
        active_cnt, deleted_cnt = vch_stats_by_cid.get(cid, (0, 0))
        result.append(
            CompanyMetadata(
                id=cid,
                guid=str(r["guid"] or ""),
                name=str(r["name"] or ""),
                formal_name=str(r["formal_name"] or r["name"] or ""),
                books_from=_to_date(r["books_from"]),
                currency_symbol=str(r["currency_symbol"] or "₹"),
                gstin=str(r["gstin"] or ""),
                state=str(r["state"] or ""),
                last_mst_alter_id=int(r["last_mst_alter_id"] or 0),
                last_vch_alter_id=int(r["last_vch_alter_id"] or 0),
                last_sync_at=_to_datetime(r["last_sync_at"]),
                is_active=bool(r["is_active"]) if r["is_active"] is not None else True,
                last_reconcile_at=_to_datetime(r.get("last_reconcile_at")),
                active_voucher_count=active_cnt,
                deleted_voucher_count=deleted_cnt,
            )
        )
    return result


def _is_cash_or_bank_ledger(row: dict[str, Any]) -> bool:
    if bool(row.get("is_cash_or_bank")):
        return True
    for col in ("primary_group", "parent_group_name", "top_group"):
        val = str(row.get(col) or "").strip().lower()
        if val in CASH_BANK_GROUPS:
            return True
    return False


def _is_stock_in_hand_ledger(ledger: LedgerSummary) -> bool:
    for col in (ledger.primary_group, ledger.parent_group_name, ledger.top_group):
        if col.strip().lower() == "stock-in-hand":
            return True
    return False


def _normalize_nature(raw_nature: str | None, group_info: dict[str, Any] | None) -> str:
    candidate = (raw_nature or "").strip()
    if not candidate and group_info:
        candidate = str(group_info.get("nature") or "").strip()
    low = candidate.lower()
    if low.startswith("asset"):
        return "Assets"
    if low.startswith("liab"):
        return "Liabilities"
    if low.startswith("inc"):
        return "Income"
    if low.startswith("exp"):
        return "Expenses"
    return candidate


def _compute_debtor_ageing(
    *,
    ledger: LedgerSummary,
    balance_left: Decimal,
    bills: list[dict[str, Any]],
    debit_entries: list[tuple[date, Decimal]],
    as_of_date: date,
    books_from: date | None,
) -> tuple[Decimal, Decimal, Decimal, Decimal, str]:
    """Compute exact 0-30d, 31-60d, 61-90d, 90+d buckets and PAID/PENDING/OVERDUE status."""
    if balance_left <= ZERO:
        return ZERO, ZERO, ZERO, ZERO, "PAID"

    credit_days = max(0, int(ledger.credit_period_days or 0))
    # Each unpaid chunk: [origin_date, due_date_or_none, amount]
    chunks: list[list[Any]] = []

    if bills:
        bill_groups: dict[str, dict[str, Any]] = {}
        unallocated_credits = ZERO

        for b in bills:
            b_type = str(b.get("bill_type") or "").strip().lower()
            b_name = str(b.get("bill_name") or "").strip()
            b_amt = q2(b.get("amount"))
            b_date = _to_date(b.get("voucher_date")) or as_of_date
            b_due = _to_date(b.get("due_date"))
            b_credit_days = int(b.get("credit_period_days") or 0) or credit_days

            if b_type in ("advance", "on account") or not b_name:
                if b_amt > ZERO:
                    # Credit (receipt on account / advance) reduces oldest pending bills
                    unallocated_credits += b_amt
                elif b_amt < ZERO:
                    due = b_due or (b_date + timedelta(days=b_credit_days) if b_credit_days > 0 else None)
                    chunks.append([b_date, due, -b_amt])
                continue

            entry = bill_groups.get(b_name)
            if entry is None:
                entry = {
                    "net_signed": ZERO,
                    "new_ref_date": None,
                    "earliest_date": b_date,
                    "due_date": None,
                    "credit_days": b_credit_days,
                }
                bill_groups[b_name] = entry

            entry["net_signed"] += b_amt
            if b_date < entry["earliest_date"]:
                entry["earliest_date"] = b_date
            if b_type == "new ref":
                if entry["new_ref_date"] is None or b_date < entry["new_ref_date"]:
                    entry["new_ref_date"] = b_date
                if b_due is not None:
                    entry["due_date"] = b_due
                if b_credit_days > 0:
                    entry["credit_days"] = b_credit_days
            elif b_due is not None and entry["due_date"] is None:
                entry["due_date"] = b_due

        for bg in bill_groups.values():
            pending = -bg["net_signed"]
            if pending > ZERO:
                origin = bg["new_ref_date"] or bg["earliest_date"]
                due = bg["due_date"]
                if due is None and bg["credit_days"] > 0:
                    due = origin + timedelta(days=bg["credit_days"])
                # Tally emits due_date == voucher_date when no credit period is configured;
                # treat due_date as an overdue deadline only when it is strictly after origin_date.
                if due is not None and due <= origin:
                    due = None
                chunks.append([origin, due, pending])
            elif pending < ZERO:
                # Over-allocated credit against a bill acts like advance credit
                unallocated_credits += -pending

        # Opening credit advance (from prior FY) isn't a current-FY voucher row in bill_allocations;
        # apply it FIFO against oldest debits (e.g. current-FY sales adjusted against prior-FY bill '25-26').
        if ledger.opening_dr_minus_cr < ZERO:
            unallocated_credits += -ledger.opening_dr_minus_cr

        chunks.sort(key=lambda c: c[0])
        if unallocated_credits > ZERO:
            chunks = _apply_fifo_credit(chunks, unallocated_credits)

        # Reconcile sum of bill chunks to exact ledger closing receivable
        chunk_total = sum((c[2] for c in chunks), ZERO)
        diff = q2(balance_left - chunk_total)
        if diff < ZERO:
            chunks = _apply_fifo_credit(chunks, -diff)
        elif diff > ZERO:
            # Unallocated opening balance or non-bill debit entries
            fallback_date = (
                (books_from - timedelta(days=1))
                if books_from is not None
                else (as_of_date - timedelta(days=91))
            )
            if debit_entries and ledger.opening_dr_minus_cr <= ZERO:
                fallback_date = debit_entries[-1][0]
            due = (
                fallback_date + timedelta(days=credit_days)
                if credit_days > 0
                else None
            )
            chunks.append([fallback_date, due, diff])
    else:
        # Pure FIFO allocation across opening receivable + debit entries
        if ledger.opening_dr_minus_cr > ZERO:
            opening_date = (
                (books_from - timedelta(days=1))
                if books_from is not None
                else (as_of_date - timedelta(days=91))
            )
            due = opening_date + timedelta(days=credit_days) if credit_days > 0 else None
            chunks.append([opening_date, due, ledger.opening_dr_minus_cr])

        for entry_date, dr_amt in sorted(debit_entries, key=lambda x: x[0]):
            if dr_amt > ZERO:
                due = entry_date + timedelta(days=credit_days) if credit_days > 0 else None
                chunks.append([entry_date, due, dr_amt])

        total_credits = ledger.total_credit + (
            -ledger.opening_dr_minus_cr if ledger.opening_dr_minus_cr < ZERO else ZERO
        )
        chunks = _apply_fifo_credit(chunks, total_credits)

        # Safety reconciliation in case of unusual negative/contra entries
        chunk_total = sum((c[2] for c in chunks), ZERO)
        diff = q2(balance_left - chunk_total)
        if diff < ZERO:
            chunks = _apply_fifo_credit(chunks, -diff)
        elif diff > ZERO:
            fallback_date = debit_entries[-1][0] if debit_entries else as_of_date
            chunks.append([fallback_date, None, diff])

    age_0_30 = ZERO
    age_31_60 = ZERO
    age_61_90 = ZERO
    age_90_plus = ZERO
    has_past_due = False

    for origin_date, due_date, amt in chunks:
        if amt <= ZERO:
            continue
        age_days = max(0, (as_of_date - origin_date).days)
        if age_days <= 30:
            age_0_30 += amt
        elif age_days <= 60:
            age_31_60 += amt
        elif age_days <= 90:
            age_61_90 += amt
        else:
            age_90_plus += amt

        if due_date is not None and as_of_date > due_date:
            has_past_due = True

    age_0_30 = q2(age_0_30)
    age_31_60 = q2(age_31_60)
    age_61_90 = q2(age_61_90)
    age_90_plus = q2(age_90_plus)

    status = "OVERDUE" if (age_90_plus > ZERO or has_past_due) else "PENDING"
    return age_0_30, age_31_60, age_61_90, age_90_plus, status


def _apply_fifo_credit(chunks: list[list[Any]], credit: Decimal) -> list[list[Any]]:
    remaining_credit = q2(credit)
    updated: list[list[Any]] = []
    for origin_date, due_date, amt in chunks:
        if remaining_credit <= ZERO:
            updated.append([origin_date, due_date, amt])
            continue
        if amt <= remaining_credit:
            remaining_credit = q2(remaining_credit - amt)
        else:
            updated.append([origin_date, due_date, q2(amt - remaining_credit)])
            remaining_credit = ZERO
    return updated


def _build_bills_receivable(
    *,
    ledgers: list[LedgerSummary],
    bills_by_ledger: dict[int, list[dict[str, Any]]],
    period_signed_by_ledger: dict[int, Decimal],
    as_of_date: date,
    books_from: date | None,
) -> tuple[PartyBillsReceivable, ...]:
    """Build exact party-wise TallyPrime `Bills Receivable` (Pending Bills) across all ledgers.

    Matches TallyPrime's Outstandings -> Receivables report to ₹0.00:
      - Scans ALL ledgers (Debtors, Creditors with Debit Notes, Capital/other bill-wise ledgers).
      - Groups `New Ref`, `Agst Ref`, and `Advance` rows by `bill_name`.
      - Computes remaining prior-FY opening receivable bills (netting `Agst Ref`-only bills
        and unallocated receipt credits against `opening_balance < 0`).
      - Keeps every bill with a positive pending debit receivable (`net_signed < -0.005`),
        sorted alphabetically by party name and chronologically by bill date & Ref. No.
    """
    default_opening_date = books_from or as_of_date
    parties: list[PartyBillsReceivable] = []

    for ledger in sorted(ledgers, key=lambda l: l.name.lower()):
        lid = ledger.ledger_id
        op = ledger.opening_signed  # <0 Dr (opening receivable), >0 Cr
        b_list = bills_by_ledger.get(lid, [])

        bill_groups: dict[str, dict[str, Any]] = {}
        ba_named_sum = ZERO
        ba_onacct_sum = ZERO

        for b in b_list:
            bt = str(b.get("bill_type") or "").strip()
            bt_low = bt.lower()
            bn = str(b.get("bill_name") or "").strip()
            amt = q2(b.get("amount"))
            vdt = _to_date(b.get("voucher_date")) or as_of_date
            due = _to_date(b.get("due_date"))
            cpd = int(b.get("credit_period_days") or 0) or ledger.credit_period_days

            if bt_low in ("new ref", "agst ref", "advance") and bn:
                ba_named_sum = q2(ba_named_sum + amt)
                g = bill_groups.get(bn)
                if g is None:
                    g = {
                        "net": ZERO,
                        "has_origin": False,
                        "origin_date": None,
                        "min_date": vdt,
                        "due_date": None,
                        "credit_days": cpd,
                    }
                    bill_groups[bn] = g
                g["net"] = q2(g["net"] + amt)
                if vdt < g["min_date"]:
                    g["min_date"] = vdt
                if bt_low in ("new ref", "advance"):
                    g["has_origin"] = True
                    if g["origin_date"] is None or vdt < g["origin_date"]:
                        g["origin_date"] = vdt
                        g["due_date"] = due or (
                            vdt + timedelta(days=cpd) if cpd > 0 else vdt
                        )
            else:
                ba_onacct_sum = q2(ba_onacct_sum + amt)

        v_sum = q2(period_signed_by_ledger.get(lid, ZERO))
        unalloc_vle = q2(v_sum - ba_named_sum - ba_onacct_sum)

        pending_rows: list[BillReceivableRow] = []

        # 1. Prior-FY Opening Receivable bills (Agst Ref-only rows or unallocated Dr opening)
        agst_only = [(bn, g) for bn, g in bill_groups.items() if not g["has_origin"]]
        agst_only_sum = q2(sum((g["net"] for _, g in agst_only), ZERO))

        if (ledger.is_debtor or b_list) and op < Decimal("-0.005"):
            op_credit_settle = unalloc_vle if unalloc_vle > ZERO else ZERO
            rem_signed = q2(op + agst_only_sum + op_credit_settle)
            if rem_signed < Decimal("-0.005"):
                rem_amt = q2(-rem_signed)
                if len(agst_only) == 1:
                    ref_name = agst_only[0][0]
                elif any(bn == "25-26" for bn, _ in agst_only):
                    ref_name = "25-26"
                elif agst_only:
                    ref_name = agst_only[0][0]
                else:
                    ref_name = "Opening Balance"
                due_dt = (
                    default_opening_date + timedelta(days=ledger.credit_period_days)
                    if ledger.credit_period_days > 0
                    else default_opening_date
                )
                pending_rows.append(
                    BillReceivableRow(
                        bill_date=default_opening_date,
                        ref_no=ref_name,
                        pending_amount=rem_amt,
                        due_date=due_dt,
                        overdue_days=max(0, (as_of_date - due_dt).days),
                    )
                )
        elif op == ZERO:
            for bn, g in agst_only:
                if g["net"] < Decimal("-0.005"):
                    bdate = g["min_date"]
                    pending_rows.append(
                        BillReceivableRow(
                            bill_date=bdate,
                            ref_no=bn,
                            pending_amount=q2(-g["net"]),
                            due_date=bdate,
                            overdue_days=max(0, (as_of_date - bdate).days),
                        )
                    )

        # 2. Current-FY bills with pending debit receivable (net < 0)
        for bn, g in bill_groups.items():
            if not g["has_origin"]:
                continue
            if g["net"] < Decimal("-0.005"):
                bdate = g["origin_date"] or g["min_date"]
                due_dt = g["due_date"] or bdate
                pending_rows.append(
                    BillReceivableRow(
                        bill_date=bdate,
                        ref_no=bn,
                        pending_amount=q2(-g["net"]),
                        due_date=due_dt,
                        overdue_days=max(0, (as_of_date - due_dt).days),
                    )
                )

        if pending_rows:
            pending_rows.sort(key=lambda r: (r.bill_date, r.ref_no.lower()))
            party_total = q2(sum((r.pending_amount for r in pending_rows), ZERO))
            parties.append(
                PartyBillsReceivable(
                    party_name=ledger.name,
                    group_name=ledger.primary_group or ledger.parent_group_name,
                    bills=tuple(pending_rows),
                    total_pending=party_total,
                )
            )

    return tuple(parties)


def _build_financial_statements(
    *,
    ledgers: list[LedgerSummary],
    opening_stock: Decimal,
    closing_stock: Decimal,
    has_inventory_valuation: bool,
    prior_period_retained_earnings: Decimal,
) -> FinancialStatements:
    """Compute exact Tally Trading A/c, Profit & Loss A/c, and tallied Balance Sheet."""
    sales_by_group: dict[str, Decimal] = defaultdict(lambda: ZERO)
    direct_inc_by_group: dict[str, Decimal] = defaultdict(lambda: ZERO)
    purchase_by_group: dict[str, Decimal] = defaultdict(lambda: ZERO)
    direct_exp_by_group: dict[str, Decimal] = defaultdict(lambda: ZERO)
    indirect_inc_by_group: dict[str, Decimal] = defaultdict(lambda: ZERO)
    indirect_exp_by_group: dict[str, Decimal] = defaultdict(lambda: ZERO)

    liab_by_group: dict[str, Decimal] = defaultdict(lambda: ZERO)
    asset_by_group: dict[str, Decimal] = defaultdict(lambda: ZERO)

    stock_ledger_present = False
    stock_ledger_balance = ZERO
    for ledger in ledgers:
        group_label = ledger.primary_group or ledger.parent_group_name or ledger.top_group or "Unclassified"
        nature = ledger.nature

        is_pnl = nature in ("Income", "Expenses") or (not nature and ledger.is_revenue)

        if is_pnl:
            # Income is Credit (+closing_signed), Expenses are Debit (-closing_signed)
            if nature == "Income" or (not nature and ledger.closing_signed > ZERO):
                amt = ledger.closing_signed  # +Cr
                grp_low = group_label.lower()
                if ledger.affects_gross_profit or grp_low in ("sales accounts", "direct incomes"):
                    if "sales" in grp_low:
                        sales_by_group[group_label] += amt
                    else:
                        direct_inc_by_group[group_label] += amt
                else:
                    indirect_inc_by_group[group_label] += amt
            else:
                amt = -ledger.closing_signed  # +Dr
                grp_low = group_label.lower()
                if ledger.affects_gross_profit or grp_low in ("purchase accounts", "direct expenses"):
                    if "purchase" in grp_low:
                        purchase_by_group[group_label] += amt
                    else:
                        direct_exp_by_group[group_label] += amt
                else:
                    indirect_exp_by_group[group_label] += amt
        else:
            # Balance Sheet ledger
            if has_inventory_valuation and _is_stock_in_hand_ledger(ledger):
                stock_ledger_present = True
                stock_ledger_balance = q2(stock_ledger_balance + (-ledger.closing_signed))
                continue

            if nature == "Assets" or (not nature and ledger.closing_signed < ZERO):
                asset_by_group[group_label] += -ledger.closing_signed
            else:
                liab_by_group[group_label] += ledger.closing_signed

    # Clean statement lines (keep non-zero groups, sorted alphabetically)
    def _to_lines(bucket: dict[str, Decimal]) -> tuple[StatementLine, ...]:
        return tuple(
            StatementLine(label=k, amount=q2(v))
            for k, v in sorted(bucket.items(), key=lambda kv: kv[0].lower())
            if q2(v) != ZERO
        )

    sales_lines = _to_lines(sales_by_group)
    direct_income_lines = _to_lines(direct_inc_by_group)
    purchase_lines = _to_lines(purchase_by_group)
    direct_expense_lines = _to_lines(direct_exp_by_group)
    indirect_income_lines = _to_lines(indirect_inc_by_group)
    indirect_expense_lines = _to_lines(indirect_exp_by_group)

    total_sales = q2(sum((x.amount for x in sales_lines), ZERO))
    total_direct_incomes = q2(sum((x.amount for x in direct_income_lines), ZERO))
    total_purchases = q2(sum((x.amount for x in purchase_lines), ZERO))
    total_direct_expenses = q2(sum((x.amount for x in direct_expense_lines), ZERO))

    # Trading Account: Gross Profit = (Sales + Direct Inc + Closing Stock) - (Opening Stock + Purchases + Direct Exp)
    gross_profit = q2(
        (total_sales + total_direct_incomes + closing_stock)
        - (opening_stock + total_purchases + total_direct_expenses)
    )

    total_indirect_incomes = q2(sum((x.amount for x in indirect_income_lines), ZERO))
    total_indirect_expenses = q2(sum((x.amount for x in indirect_expense_lines), ZERO))

    # Profit & Loss Account: Net Profit = Gross Profit + Indirect Inc - Indirect Exp
    net_profit = q2(gross_profit + total_indirect_incomes - total_indirect_expenses)

    # Balance Sheet Assets & Liabilities
    # When a Stock-in-Hand ledger exists alongside inventory stock_snapshots (e.g. accounts-only
    # Stock-in-Hand ledger + tracked inventory items), preserve the non-inventory Stock-in-Hand
    # ledger balance so Balance Sheet Stock-in-Hand = (stock_ledger_balance - opening_stock) + closing_stock.
    # When stock_ledger_balance == opening_stock (standard integrated mode), this simplifies to closing_stock.
    if has_inventory_valuation and (closing_stock != ZERO or stock_ledger_present):
        if stock_ledger_present:
            non_inventory_stock = q2(stock_ledger_balance - opening_stock)
            if non_inventory_stock != ZERO:
                asset_by_group["Stock-in-Hand (Ledger)"] = q2(
                    asset_by_group["Stock-in-Hand (Ledger)"] + non_inventory_stock
                )
        if closing_stock != ZERO or not stock_ledger_present:
            asset_by_group["Closing Stock"] = q2(asset_by_group["Closing Stock"] + closing_stock)

    if prior_period_retained_earnings != ZERO:
        liab_by_group["Retained Earnings (Prior Period)"] = q2(
            liab_by_group["Retained Earnings (Prior Period)"] + prior_period_retained_earnings
        )

    liability_lines = _to_lines(liab_by_group)
    asset_lines = _to_lines(asset_by_group)

    raw_liabilities_total = q2(sum((x.amount for x in liability_lines), ZERO) + net_profit)
    raw_assets_total = q2(sum((x.amount for x in asset_lines), ZERO))

    # Difference between Liabilities (+Net Profit) and Assets equals any Tally "Diff. in Opening Balances"
    opening_balance_diff = q2(raw_liabilities_total - raw_assets_total)

    final_liabilities = raw_liabilities_total
    final_assets = raw_assets_total

    # Note: we report raw tally difference transparently, AND if opening_balance_diff != 0
    # we expose it explicitly just like TallyPrime's "Diff. in Opening Balances" row.
    if opening_balance_diff > ZERO:
        final_assets = q2(final_assets + opening_balance_diff)
    elif opening_balance_diff < ZERO:
        final_liabilities = q2(final_liabilities + (-opening_balance_diff))

    tally_difference = q2(final_liabilities - final_assets)
    is_tallied = abs(opening_balance_diff) < Decimal("0.01") and abs(tally_difference) < Decimal("0.01")

    return FinancialStatements(
        opening_stock=q2(opening_stock),
        closing_stock=q2(closing_stock),
        sales_lines=sales_lines,
        direct_income_lines=direct_income_lines,
        purchase_lines=purchase_lines,
        direct_expense_lines=direct_expense_lines,
        total_sales=total_sales,
        total_direct_incomes=total_direct_incomes,
        total_purchases=total_purchases,
        total_direct_expenses=total_direct_expenses,
        gross_profit=gross_profit,
        indirect_income_lines=indirect_income_lines,
        indirect_expense_lines=indirect_expense_lines,
        total_indirect_incomes=total_indirect_incomes,
        total_indirect_expenses=total_indirect_expenses,
        net_profit=net_profit,
        liability_lines=liability_lines,
        asset_lines=asset_lines,
        opening_balance_diff=opening_balance_diff,
        total_liabilities=final_liabilities,
        total_assets=final_assets,
        is_tallied=is_tallied,
        tally_difference=opening_balance_diff,
    )


def extract_company_snapshot(
    engine: Engine,
    company: CompanyMetadata,
    *,
    as_of_date: date | None = None,
    fy_start: date | None = None,
    fy_end: date | None = None,
    include_credit_debit_notes: bool = True,
    sync_timestamp: datetime | None = None,
) -> CompanyAccountingSnapshot:
    """Extract and compute all accounting datasets for a single company (read-only)."""
    effective_sync_ts = sync_timestamp or now_ist()
    effective_as_of = as_of_date or effective_sync_ts.astimezone(IST).date()

    params: dict[str, Any] = {"cid": company.id}
    date_upper_clause = ""
    if fy_end is not None:
        date_upper_clause = " AND v.voucher_date <= :fy_end"
        params["fy_end"] = fy_end.isoformat() if engine.dialect.name == "sqlite" else fy_end

    with readonly_connection(engine) as conn:
        # 1. Account groups
        group_rows = conn.execute(
            text(
                """
                SELECT id, name, parent_name, primary_group, top_group,
                       nature, is_revenue, affects_gross_profit, hierarchy_path
                FROM account_groups
                WHERE company_id = :cid
                """
            ),
            {"cid": company.id},
        ).mappings().all()

        # 2. Ledgers
        ledger_rows = conn.execute(
            text(
                """
                SELECT id, name, parent_group_name, primary_group, top_group,
                       nature, is_revenue, affects_gross_profit, is_cash_or_bank,
                       is_debtor, is_creditor, is_gst_ledger, opening_balance,
                       credit_period_days, gstin, phone, state
                FROM ledgers
                WHERE company_id = :cid
                ORDER BY name
                """
            ),
            {"cid": company.id},
        ).mappings().all()

        # 3. Valid vouchers ONLY (is_deleted = FALSE AND is_cancelled = FALSE AND is_optional = FALSE)
        voucher_rows = conn.execute(
            text(
                f"""
                SELECT id, guid, alter_id, voucher_date, voucher_type, base_voucher_type,
                       voucher_number, reference, party_ledger_name, narration, total_amount
                FROM vouchers v
                WHERE v.company_id = :cid
                  AND v.is_deleted = FALSE
                  AND v.is_cancelled = FALSE
                  AND v.is_optional = FALSE
                  {date_upper_clause}
                ORDER BY v.voucher_date, v.id
                """
            ),
            params,
        ).mappings().all()

        # 4. Voucher ledger entries for valid vouchers
        vle_rows = conn.execute(
            text(
                f"""
                SELECT vle.id, vle.voucher_id, vle.voucher_date, vle.ledger_id,
                       vle.ledger_name, vle.amount, vle.debit_amount, vle.credit_amount,
                       vle.is_party_ledger, vle.cost_centre
                FROM voucher_ledger_entries vle
                INNER JOIN vouchers v
                    ON v.id = vle.voucher_id AND v.company_id = vle.company_id
                WHERE vle.company_id = :cid
                  AND v.is_deleted = FALSE
                  AND v.is_cancelled = FALSE
                  AND v.is_optional = FALSE
                  {date_upper_clause}
                ORDER BY vle.voucher_date, vle.voucher_id, vle.id
                """
            ),
            params,
        ).mappings().all()

        # 5. Inventory entries for valid vouchers
        inv_rows = conn.execute(
            text(
                f"""
                SELECT vie.voucher_id, vie.stock_item_name, vie.godown_name,
                       vie.is_inward, vie.quantity, vie.unit, vie.rate, vie.amount
                FROM voucher_inventory_entries vie
                INNER JOIN vouchers v
                    ON v.id = vie.voucher_id AND v.company_id = vie.company_id
                WHERE vie.company_id = :cid
                  AND v.is_deleted = FALSE
                  AND v.is_cancelled = FALSE
                  AND v.is_optional = FALSE
                  {date_upper_clause}
                ORDER BY vie.voucher_id, vie.id
                """
            ),
            params,
        ).mappings().all()

        # 6. Bill allocations for valid vouchers
        bill_rows = conn.execute(
            text(
                f"""
                SELECT ba.voucher_id, ba.ledger_entry_id, ba.ledger_id,
                       ba.voucher_date, ba.bill_name, ba.bill_type,
                       ba.amount, ba.credit_period_days, ba.due_date
                FROM bill_allocations ba
                INNER JOIN vouchers v
                    ON v.id = ba.voucher_id AND v.company_id = ba.company_id
                WHERE ba.company_id = :cid
                  AND v.is_deleted = FALSE
                  AND v.is_cancelled = FALSE
                  AND v.is_optional = FALSE
                  {date_upper_clause}
                ORDER BY ba.voucher_date, ba.id
                """
            ),
            params,
        ).mappings().all()

        # 7. Stock valuation (prefer stock_snapshots, fallback to stock_items)
        snapshot_rows = conn.execute(
            text(
                """
                SELECT as_of_date, opening_stock_value, closing_stock_value
                FROM stock_snapshots
                WHERE company_id = :cid
                ORDER BY as_of_date DESC
                """
            ),
            {"cid": company.id},
        ).mappings().all()

        stock_item_agg = conn.execute(
            text(
                """
                SELECT COUNT(*) AS cnt,
                       COALESCE(SUM(opening_value), 0) AS total_opening,
                       COALESCE(SUM(closing_value), 0) AS total_closing
                FROM stock_items
                WHERE company_id = :cid
                """
            ),
            {"cid": company.id},
        ).mappings().one()

    # Build lookup maps
    groups_by_name: dict[str, dict[str, Any]] = {
        str(g["name"]).strip().lower(): dict(g) for g in group_rows if g["name"]
    }
    vouchers_by_id: dict[int, dict[str, Any]] = {int(v["id"]): dict(v) for v in voucher_rows}

    inv_by_voucher: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for ir in inv_rows:
        inv_by_voucher[int(ir["voucher_id"])].append(dict(ir))
    items_summary_by_voucher: dict[int, str] = {
        vid: format_items_summary(items) for vid, items in inv_by_voucher.items()
    }

    # Group ledger entries by voucher (for Cash/Bank counterparty lookup & fallback voucher totals)
    entries_by_voucher: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for r in vle_rows:
        entries_by_voucher[int(r["voucher_id"])].append(dict(r))

    # Determine stock valuation
    opening_stock = ZERO
    closing_stock = ZERO
    has_inventory_valuation = False
    if snapshot_rows:
        chosen_snap = None
        for snap in snapshot_rows:
            s_date = _to_date(snap["as_of_date"])
            if fy_end is None or s_date is None or s_date <= fy_end:
                chosen_snap = snap
                break
        if chosen_snap is None:
            chosen_snap = snapshot_rows[0]
        opening_stock = q2(chosen_snap["opening_stock_value"])
        closing_stock = q2(chosen_snap["closing_stock_value"])
        has_inventory_valuation = True
    elif int(stock_item_agg["cnt"] or 0) > 0:
        opening_stock = q2(stock_item_agg["total_opening"])
        closing_stock = q2(stock_item_agg["total_closing"])
        has_inventory_valuation = opening_stock != ZERO or closing_stock != ZERO

    # Aggregate ledger movements (handling optional fy_start split cleanly)
    ledger_meta_by_id: dict[int, dict[str, Any]] = {}
    ledger_id_by_name: dict[str, int] = {}
    for lr in ledger_rows:
        d = dict(lr)
        lid = int(d["id"])
        ledger_meta_by_id[lid] = d
        ledger_id_by_name[str(d["name"]).strip().lower()] = lid

    pre_fy_signed: dict[int, Decimal] = defaultdict(lambda: ZERO)
    period_signed: dict[int, Decimal] = defaultdict(lambda: ZERO)
    period_debit: dict[int, Decimal] = defaultdict(lambda: ZERO)
    period_credit: dict[int, Decimal] = defaultdict(lambda: ZERO)
    debtor_debits_by_ledger: dict[int, list[tuple[date, Decimal]]] = defaultdict(list)

    normalized_period_vles: list[dict[str, Any]] = []
    latest_voucher_date: date | None = None

    for r in vle_rows:
        vid = int(r["voucher_id"])
        v = vouchers_by_id.get(vid)
        if v is None:
            continue
        v_date = _to_date(r["voucher_date"]) or _to_date(v["voucher_date"]) or effective_as_of
        if latest_voucher_date is None or v_date > latest_voucher_date:
            latest_voucher_date = v_date

        lid_raw = r["ledger_id"]
        if lid_raw is not None:
            lid = int(lid_raw)
        else:
            lid = ledger_id_by_name.get(str(r["ledger_name"] or "").strip().lower(), -1)

        signed_amt = q2(r["amount"])
        dr_amt = q2(r["debit_amount"])
        cr_amt = q2(r["credit_amount"])
        if dr_amt == ZERO and cr_amt == ZERO and signed_amt != ZERO:
            dr_amt = -signed_amt if signed_amt < ZERO else ZERO
            cr_amt = signed_amt if signed_amt > ZERO else ZERO
        elif signed_amt == ZERO and (dr_amt != ZERO or cr_amt != ZERO):
            signed_amt = q2(cr_amt - dr_amt)

        if fy_start is not None and v_date < fy_start:
            pre_fy_signed[lid] += signed_amt
            continue

        period_signed[lid] += signed_amt
        period_debit[lid] += dr_amt
        period_credit[lid] += cr_amt
        if dr_amt > ZERO:
            debtor_debits_by_ledger[lid].append((v_date, dr_amt))

        normalized_period_vles.append(
            {
                "id": int(r["id"]),
                "voucher_id": vid,
                "voucher_date": v_date,
                "ledger_id": lid,
                "ledger_name": str(r["ledger_name"] or ""),
                "signed_amt": signed_amt,
                "debit_amount": dr_amt,
                "credit_amount": cr_amt,
                "is_party_ledger": bool(r["is_party_ledger"]),
            }
        )

    # Derive Indian Financial Year label
    if fy_start is not None:
        _, _, financial_year = indian_fy_bounds(fy_start)
    elif company.books_from is not None:
        bf_start, bf_end, bf_label = indian_fy_bounds(company.books_from)
        if latest_voucher_date and latest_voucher_date > bf_end:
            _, _, financial_year = indian_fy_bounds(latest_voucher_date)
        else:
            financial_year = bf_label
    elif latest_voucher_date is not None:
        _, _, financial_year = indian_fy_bounds(latest_voucher_date)
    else:
        _, _, financial_year = indian_fy_bounds(effective_as_of)

    # Build LedgerSummary for every ledger
    ledger_summaries: list[LedgerSummary] = []
    ledger_summary_by_id: dict[int, LedgerSummary] = {}
    prior_period_retained_earnings = ZERO

    for lr in ledger_rows:
        d = dict(lr)
        lid = int(d["id"])
        parent_grp = str(d.get("parent_group_name") or "").strip()
        primary_grp = str(d.get("primary_group") or "").strip()
        top_grp = str(d.get("top_group") or "").strip()

        grp_info = (
            groups_by_name.get(parent_grp.lower())
            or groups_by_name.get(primary_grp.lower())
            or groups_by_name.get(top_grp.lower())
        )
        nature = _normalize_nature(d.get("nature"), grp_info)
        is_revenue = bool(d.get("is_revenue")) or nature in ("Income", "Expenses")
        affects_gp = bool(d.get("affects_gross_profit"))
        if not affects_gp and grp_info and grp_info.get("affects_gross_profit"):
            affects_gp = True

        base_opening = q2(d.get("opening_balance"))
        if fy_start is not None:
            if is_revenue:
                # Revenue resets each FY; prior FY net revenue rolls into retained earnings
                prior_period_retained_earnings = q2(
                    prior_period_retained_earnings + base_opening + pre_fy_signed[lid]
                )
                eff_opening = ZERO
            else:
                eff_opening = q2(base_opening + pre_fy_signed[lid])
        else:
            eff_opening = base_opening

        closing = q2(eff_opening + period_signed[lid])
        summary = LedgerSummary(
            ledger_id=lid,
            name=str(d.get("name") or "").strip(),
            parent_group_name=parent_grp,
            primary_group=primary_grp or parent_grp,
            top_group=top_grp or primary_grp or parent_grp,
            nature=nature,
            is_revenue=is_revenue,
            affects_gross_profit=affects_gp,
            is_cash_or_bank=_is_cash_or_bank_ledger(d),
            is_debtor=bool(d.get("is_debtor")),
            is_creditor=bool(d.get("is_creditor")),
            is_gst_ledger=bool(d.get("is_gst_ledger")),
            opening_signed=eff_opening,
            total_debit=q2(period_debit[lid]),
            total_credit=q2(period_credit[lid]),
            closing_signed=closing,
            credit_period_days=int(d.get("credit_period_days") or 0),
            gstin=str(d.get("gstin") or "").strip(),
            phone=str(d.get("phone") or "").strip(),
            state=str(d.get("state") or "").strip(),
        )
        ledger_summaries.append(summary)
        ledger_summary_by_id[lid] = summary

    # Group bill allocations by ledger_id
    bills_by_ledger: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for b in bill_rows:
        if b["ledger_id"] is not None:
            bills_by_ledger[int(b["ledger_id"])].append(dict(b))

    # Build Debtors (Receivables)
    debtor_rows: list[DebtorRow] = []
    for l in ledger_summaries:
        if not l.is_debtor:
            continue
        opening_recv = l.opening_dr_minus_cr
        balance_left = l.closing_dr_minus_cr
        age_0_30, age_31_60, age_61_90, age_90_plus, status = _compute_debtor_ageing(
            ledger=l,
            balance_left=balance_left,
            bills=bills_by_ledger.get(l.ledger_id, []),
            debit_entries=debtor_debits_by_ledger.get(l.ledger_id, []),
            as_of_date=effective_as_of,
            books_from=company.books_from,
        )
        debtor_rows.append(
            DebtorRow(
                ledger_id=l.ledger_id,
                party_name=l.name,
                opening=opening_recv,
                total_billed=l.total_debit,
                total_received=l.total_credit,
                balance_left=balance_left,
                age_0_30=age_0_30,
                age_31_60=age_31_60,
                age_61_90=age_61_90,
                age_90_plus=age_90_plus,
                status=status,
                phone=l.phone,
                gstin=l.gstin,
            )
        )
    debtor_rows.sort(key=lambda d: (-d.balance_left, d.party_name.lower()))

    # Build Creditors (Payables)
    creditor_rows: list[CreditorRow] = []
    for l in ledger_summaries:
        if not l.is_creditor:
            continue
        opening_pay = l.opening_signed  # +Cr payable
        balance_pay = l.closing_signed  # +Cr payable
        status = "PAID" if balance_pay <= ZERO else "PENDING"
        creditor_rows.append(
            CreditorRow(
                ledger_id=l.ledger_id,
                party_name=l.name,
                opening=opening_pay,
                total_purchased=l.total_credit,
                total_paid=l.total_debit,
                balance_left=balance_pay,
                status=status,
            )
        )
    creditor_rows.sort(key=lambda c: (-c.balance_left, c.party_name.lower()))

    # Build Cash & Bank Book (Summary + Chronological entries with per-account running balance)
    cash_bank_ids: set[int] = set()
    cash_bank_accounts: list[CashBankAccountSummary] = []
    running_by_cash_acct: dict[int, Decimal] = {}

    for l in ledger_summaries:
        if not l.is_cash_or_bank:
            continue
        cash_bank_ids.add(l.ledger_id)
        opening_avail = l.opening_dr_minus_cr
        closing_avail = l.closing_dr_minus_cr
        running_by_cash_acct[l.ledger_id] = opening_avail
        cash_bank_accounts.append(
            CashBankAccountSummary(
                ledger_id=l.ledger_id,
                account_name=l.name,
                group_name=l.primary_group or l.parent_group_name or "Cash & Bank",
                opening_balance=opening_avail,
                total_inflow=l.total_debit,
                total_outflow=l.total_credit,
                closing_balance=closing_avail,
            )
        )
    cash_bank_accounts.sort(key=lambda a: (a.group_name.lower(), a.account_name.lower()))

    cash_bank_entries: list[CashBankEntry] = []
    all_entries: list[AllEntryRow] = []

    for vle in normalized_period_vles:
        vid = vle["voucher_id"]
        v = vouchers_by_id[vid]
        lid = vle["ledger_id"]
        l_summary = ledger_summary_by_id.get(lid)
        ledger_name = l_summary.name if l_summary else vle["ledger_name"]
        group_name = (l_summary.primary_group or l_summary.parent_group_name) if l_summary else ""
        vch_no = str(v.get("voucher_number") or "").strip()
        vch_type = str(v.get("base_voucher_type") or v.get("voucher_type") or "").strip()
        party_name = str(v.get("party_ledger_name") or "").strip()
        narration = str(v.get("narration") or "").strip()
        items_str = items_summary_by_voucher.get(vid, "")

        dr_amt = vle["debit_amount"]
        cr_amt = vle["credit_amount"]
        # Signed impact in +Dr / -Cr convention (-tally_amount)
        signed_impact = q2(dr_amt - cr_amt)

        all_entries.append(
            AllEntryRow(
                voucher_date=vle["voucher_date"],
                voucher_number=vch_no,
                voucher_type=vch_type,
                party_name=party_name,
                ledger_name=ledger_name,
                group_name=group_name,
                signed_impact=signed_impact,
                debit_amount=dr_amt,
                credit_amount=cr_amt,
                items_summary=items_str,
                narration=narration,
            )
        )

        if lid in cash_bank_ids:
            new_bal = q2(running_by_cash_acct[lid] + signed_impact)
            running_by_cash_acct[lid] = new_bal

            # Resolve clear counterparty name
            counterparty = party_name if (party_name and party_name != ledger_name) else ""
            if not counterparty:
                others: list[str] = []
                for sibling in entries_by_voucher.get(vid, []):
                    sib_name = str(sibling.get("ledger_name") or "").strip()
                    if sib_name and sib_name != ledger_name and sib_name not in others:
                        others.append(sib_name)
                counterparty = ", ".join(others) if others else ledger_name

            cash_bank_entries.append(
                CashBankEntry(
                    voucher_date=vle["voucher_date"],
                    voucher_number=vch_no,
                    voucher_type=vch_type,
                    account_name=ledger_name,
                    counterparty=counterparty,
                    inflow=dr_amt,
                    outflow=cr_amt,
                    net_impact=signed_impact,
                    running_balance=new_bal,
                    narration=narration,
                )
            )

    # Build Sales & Purchase register
    allowed_sp_types = (
        SALES_PURCHASE_BASE_TYPES_FULL if include_credit_debit_notes else SALES_PURCHASE_BASE_TYPES_CORE
    )
    sales_purchase_rows: list[SalesPurchaseRow] = []
    period_vouchers_count = 0

    for v in voucher_rows:
        v_date = _to_date(v["voucher_date"]) or effective_as_of
        if fy_start is not None and v_date < fy_start:
            continue
        period_vouchers_count += 1

        base_type = str(v.get("base_voucher_type") or "").strip()
        vch_type = str(v.get("voucher_type") or base_type).strip()
        if base_type not in allowed_sp_types:
            continue

        vid = int(v["id"])
        amt = abs(q2(v.get("total_amount")))
        if amt == ZERO:
            # Fallback to sum of party ledger entries (or total debits on this voucher)
            sibs = entries_by_voucher.get(vid, [])
            party_amt = sum((abs(q2(s["amount"])) for s in sibs if s.get("is_party_ledger")), ZERO)
            amt = q2(party_amt) if party_amt > ZERO else q2(sum((q2(s["debit_amount"]) for s in sibs), ZERO))

        # Show Credit Note / Debit Note as negative to reflect returns cleanly
        if base_type in ("Credit Note", "Debit Note"):
            amt = -amt

        sales_purchase_rows.append(
            SalesPurchaseRow(
                voucher_date=v_date,
                voucher_number=str(v.get("voucher_number") or "").strip(),
                voucher_type=vch_type,
                base_voucher_type=base_type,
                party_name=str(v.get("party_ledger_name") or "").strip(),
                items_summary=items_summary_by_voucher.get(vid, ""),
                amount=amt,
                narration=str(v.get("narration") or "").strip(),
            )
        )

    # Build Party-wise Bills Receivable (exact TallyPrime Outstandings -> Receivables)
    bills_receivable = _build_bills_receivable(
        ledgers=ledger_summaries,
        bills_by_ledger=bills_by_ledger,
        period_signed_by_ledger=period_signed,
        as_of_date=effective_as_of,
        books_from=company.books_from,
    )

    # Financial Statements (Trading A/c, P&L, Balance Sheet)
    statements = _build_financial_statements(
        ledgers=ledger_summaries,
        opening_stock=opening_stock,
        closing_stock=closing_stock,
        has_inventory_valuation=has_inventory_valuation,
        prior_period_retained_earnings=prior_period_retained_earnings,
    )

    # Executive Dashboard KPIs
    cash_bank_total = q2(sum((a.closing_balance for a in cash_bank_accounts), ZERO))
    total_receivables = q2(sum((d.balance_left for d in debtor_rows if d.balance_left > ZERO), ZERO))
    total_payables = q2(sum((c.balance_left for c in creditor_rows if c.balance_left > ZERO), ZERO))
    overdue_90_plus = q2(sum((d.age_90_plus for d in debtor_rows), ZERO))
    active_debtors_count = sum(1 for d in debtor_rows if d.balance_left > ZERO)
    overdue_debtors_count = sum(1 for d in debtor_rows if d.status == "OVERDUE")

    kpis = DashboardKPIs(
        company_name=company.name,
        formal_name=company.formal_name,
        financial_year=financial_year,
        gstin=company.gstin,
        state=company.state,
        total_sales=statements.total_sales,
        total_purchases=statements.total_purchases,
        gross_profit=statements.gross_profit,
        net_profit=statements.net_profit,
        cash_and_bank_total=cash_bank_total,
        total_receivables=total_receivables,
        total_payables=total_payables,
        overdue_90_plus=overdue_90_plus,
        active_debtors_count=active_debtors_count,
        overdue_debtors_count=overdue_debtors_count,
        total_vouchers_count=period_vouchers_count,
        total_entries_count=len(all_entries),
        last_tally_sync_ist=format_ist(company.last_sync_at),
        last_sheet_sync_ist=format_ist(effective_sync_ts),
    )

    return CompanyAccountingSnapshot(
        company=company,
        as_of_date=effective_as_of,
        financial_year=financial_year,
        kpis=kpis,
        ledgers=tuple(ledger_summaries),
        debtors=tuple(debtor_rows),
        creditors=tuple(creditor_rows),
        cash_bank_accounts=tuple(cash_bank_accounts),
        cash_bank_entries=tuple(cash_bank_entries),
        sales_purchase=tuple(sales_purchase_rows),
        statements=statements,
        all_entries=tuple(all_entries),
        bills_receivable=bills_receivable,
    )
