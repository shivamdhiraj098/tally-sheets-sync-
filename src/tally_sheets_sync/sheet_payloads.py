"""Google Sheets cell-grid & formula builders for Company and Master workbooks.

Produces pure data structures (grids + layout metadata) decoupled from the network
API so everything is fast, deterministic, and 100% unit-testable.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Any

from .models import ZERO, CompanyAccountingSnapshot

COMPANY_TAB_ORDER: tuple[str, ...] = (
    "Dashboard",
    "Debtors (Receivables)",
    "Bills Receivable",
    "Party Ledger",
    "Cash & Bank Book",
    "Creditors (Payables)",
    "Sales & Purchase",
    "P&L & Balance Sheet",
    "All Entries",
)

MASTER_TAB_ORDER: tuple[str, ...] = (
    "Consolidated Overview",
    "All Debtors Snapshot",
    "Cash & Bank Consolidated",
)

_FORMULA_ESCAPE_PREFIXES = ("=", "+", "-", "@")


@dataclass(frozen=True)
class Formula:
    """Explicit wrapper distinguishing intentional Google Sheets formulas from user text."""

    expression: str


@dataclass(frozen=True)
class RangeBlock:
    """Explicit A1 range and 2D values block for sparse tabs (e.g. Party Ledger)."""

    a1_range: str
    rows: list[list[Any]]


@dataclass(frozen=True)
class TabPayload:
    """Value grid and structural layout metadata for a single worksheet tab."""

    title: str
    rows: list[list[Any]]
    col_count: int
    min_row_count: int
    frozen_rows: int = 1
    meta: dict[str, Any] = field(default_factory=dict)
    explicit_ranges: tuple[RangeBlock, ...] = field(default_factory=tuple)

    @property
    def row_count(self) -> int:
        return max(len(self.rows), self.min_row_count)


def serialize_cell(value: Any) -> Any:
    """Convert Python/Decimal/Formula values to safe Google Sheets USER_ENTERED values.

    Literal strings starting with '=', '+', '-', or '@' (e.g. phone numbers like '+91...')
    are prefixed with a leading apostrophe so Google Sheets displays them as text instead
    of attempting formula evaluation. Intentional `Formula` objects pass through unescaped.
    """
    if value is None:
        return ""
    if isinstance(value, Formula):
        return value.expression
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value
    text_val = str(value)
    if text_val and text_val[0] in _FORMULA_ESCAPE_PREFIXES:
        return "'" + text_val
    return text_val


def serialize_grid(rows: list[list[Any]]) -> list[list[Any]]:
    """Serialize an entire 2D grid for Google Sheets `values_batch_update`."""
    return [[serialize_cell(cell) for cell in row] for row in rows]


def a1_col(col_index_zero_based: int) -> str:
    """Convert 0-based column index to A1 column letters (0 -> A, 25 -> Z, 26 -> AA)."""
    n = col_index_zero_based + 1
    chars: list[str] = []
    while n > 0:
        n, rem = divmod(n - 1, 26)
        chars.append(chr(65 + rem))
    return "".join(reversed(chars))


def quote_sheet_name(title: str) -> str:
    """Quote a worksheet title safely for Google Sheets A1 notation."""
    escaped = title.replace("'", "''")
    return f"'{escaped}'"


def _build_dashboard_tab(snapshot: CompanyAccountingSnapshot) -> TabPayload:
    kpis = snapshot.kpis
    stmt = snapshot.statements

    rows: list[list[Any]] = [
        [
            f"EXECUTIVE FINANCIAL DASHBOARD — {kpis.company_name} ({kpis.financial_year})",
            "",
            "",
            "",
            "",
            "",
        ],
        [
            f"Formal Name: {kpis.formal_name}",
            f"GSTIN: {kpis.gstin or 'N/A'}",
            f"State: {kpis.state or 'N/A'}",
            f"Vouchers: {kpis.total_vouchers_count:,}",
            f"Tally Sync: {kpis.last_tally_sync_ist}",
            f"Sheet Sync: {kpis.last_sheet_sync_ist}",
        ],
        ["", "", "", "", "", ""],
        [
            "PROFITABILITY & LIQUIDITY KPI",
            "Amount (₹)",
            "Context / Margin",
            "RECEIVABLES & HEALTH KPI",
            "Amount / Value",
            "Status / Detail",
        ],
        [
            "Company Name",
            kpis.company_name,
            f"Financial Year: {kpis.financial_year}",
            "Total Receivables (Debtors)",
            kpis.total_receivables,
            f"{kpis.active_debtors_count} Active Debtors",
        ],
        [
            "Total Sales (Net)",
            kpis.total_sales,
            "Trading A/c Sales",
            "Total Payables (Creditors)",
            kpis.total_payables,
            f"{sum(1 for c in snapshot.creditors if c.balance_left > ZERO)} Active Creditors",
        ],
        [
            "Total Purchases (Net)",
            kpis.total_purchases,
            "Trading A/c Purchases",
            "Overdue >90 Days",
            kpis.overdue_90_plus,
            f"{kpis.overdue_debtors_count} Overdue Parties",
        ],
        [
            "Gross Profit / (Loss)",
            kpis.gross_profit,
            Formula('=IF(B6>0, "GP Margin: " & TEXT(B8/B6, "0.0%"), "GP Margin: N/A")'),
            "Net Working Liquidity",
            Formula("=B10+E5-E6"),
            "Cash & Bank + Receivables - Payables",
        ],
        [
            "Net Profit / (Loss)",
            kpis.net_profit,
            Formula('=IF(B6>0, "NP Margin: " & TEXT(B9/B6, "0.0%"), "NP Margin: N/A")'),
            "Balance Sheet Status",
            stmt.tally_difference,
            "TALLIED" if stmt.is_tallied else "CHECK DIFF",
        ],
        [
            "Cash & Bank Total",
            kpis.cash_and_bank_total,
            f"{len(snapshot.cash_bank_accounts)} Cash/Bank/OD Accounts",
            "Last Synced At (IST)",
            kpis.last_sheet_sync_ist,
            f"Tally Last Sync: {kpis.last_tally_sync_ist}",
        ],
        ["", "", "", "", "", ""],
        [
            "TOP 10 DEBTORS BY OUTSTANDING RECEIVABLE",
            "",
            "",
            "",
            "",
            "",
        ],
        [
            "Party Name",
            "Opening",
            "Total Billed (+Dr)",
            "Total Received (-Cr)",
            "Balance Left to Receive",
            "Status",
        ],
    ]

    top_debtors = snapshot.debtors[:10]
    if top_debtors:
        for d in top_debtors:
            rows.append(
                [
                    d.party_name,
                    d.opening,
                    d.total_billed,
                    d.total_received,
                    d.balance_left,
                    d.status,
                ]
            )
    else:
        rows.append(["No sundry debtors found", ZERO, ZERO, ZERO, ZERO, "PAID"])

    return TabPayload(
        title="Dashboard",
        rows=rows,
        col_count=6,
        min_row_count=max(26, len(rows) + 4),
        frozen_rows=1,
        meta={
            "kind": "dashboard",
            "top_debtors_start_row": 14,  # 1-based row index of first top debtor
            "top_debtors_end_row": len(rows),
        },
    )


@dataclass(frozen=True)
class PreservedSheetEdits:
    """User-entered values preserved across automatic Tally syncs."""

    selected_party: str | None = None
    debtor_remarks: dict[str, str] = field(default_factory=dict)
    bill_remarks: dict[tuple[str, str], tuple[str, ...]] = field(default_factory=dict)
    bill_extra_headers: tuple[str, ...] = ()
    cash_bank_acct_remarks: dict[str, str] = field(default_factory=dict)
    cash_bank_entry_remarks: dict[tuple[str, str, str, str, str, int], str] = field(default_factory=dict)
    creditor_remarks: dict[str, str] = field(default_factory=dict)
    sales_purchase_remarks: dict[tuple[str, str, str, str, int], str] = field(default_factory=dict)
    all_entries_remarks: dict[tuple[str, str, str, str, str, int], str] = field(default_factory=dict)


def _norm_key_str(val: Any) -> str:
    return str(val).strip().lower() if val is not None else ""


def _norm_amount_str(val: Any) -> str:
    """Normalize currency/numeric cell display strings like '+₹5,000.00' or 5000.0 to '5000.00'."""
    if val is None or val == "":
        return "0.00"
    if isinstance(val, Decimal):
        return f"{val:.2f}"
    if isinstance(val, (int, float)):
        return f"{Decimal(str(val)):.2f}"
    cleaned = str(val).replace("₹", "").replace(",", "").replace("+", "").strip()
    if not cleaned:
        return "0.00"
    try:
        return f"{Decimal(cleaned):.2f}"
    except Exception:
        return cleaned


def parse_party_column_remarks(key_rows: list[list[Any]], remark_rows: list[list[Any]]) -> dict[str, str]:
    """Map party_name (lowercase) -> remark from parallel 1-col slices (e.g. Debtors A2:A & M2:M)."""
    out: dict[str, str] = {}
    for k_row, r_row in zip(key_rows, remark_rows):
        party = _norm_key_str(k_row[0] if k_row else "")
        remark = str(r_row[0]).strip() if r_row and r_row[0] is not None else ""
        if party and remark and not party.startswith("total (") and not party.startswith("no sundry"):
            out[party] = remark
    return out


def parse_sales_purchase_remarks(
    key_rows: list[list[Any]], remark_rows: list[list[Any]]
) -> dict[tuple[str, str, str, str, int], str]:
    """Map (date, vch_no, type, party, occurrence) -> remark from A2:D & H2:H."""
    out: dict[tuple[str, str, str, str, int], str] = {}
    seen: Counter[tuple[str, str, str, str]] = Counter()
    for k_row, r_row in zip(key_rows, remark_rows):
        vdate = _norm_key_str(k_row[0] if len(k_row) > 0 else "")
        vno = _norm_key_str(k_row[1] if len(k_row) > 1 else "")
        vtype = _norm_key_str(k_row[2] if len(k_row) > 2 else "")
        party = _norm_key_str(k_row[3] if len(k_row) > 3 else "")
        if not vdate or vdate.startswith("total ("):
            continue
        base = (vdate, vno, vtype, party)
        occ = seen[base]
        seen[base] += 1
        remark = str(r_row[0]).strip() if r_row and r_row[0] is not None else ""
        if remark:
            out[(*base, occ)] = remark
    return out


def parse_cash_bank_remarks(
    acct_or_date_rows: list[list[Any]],
    net_rows: list[list[Any]],
    remark_rows: list[list[Any]],
) -> tuple[dict[str, str], dict[tuple[str, str, str, str, str, int], str]]:
    """Extract account summary remarks & chronological entry remarks from Cash & Bank Book.

    `acct_or_date_rows`: A1:D (0=Date/Account, 1=Vch/Group, 2=Type, 3=Account)
    `net_rows`: H1:H (Net +/-)
    `remark_rows`: K1:K (Remarks)
    """
    acct_remarks: dict[str, str] = {}
    entry_remarks: dict[tuple[str, str, str, str, str, int], str] = {}
    seen: Counter[tuple[str, str, str, str, str]] = Counter()
    in_register = False

    max_len = max(len(acct_or_date_rows), len(remark_rows))
    for i in range(max_len):
        row = acct_or_date_rows[i] if i < len(acct_or_date_rows) else []
        col0 = str(row[0]).strip() if len(row) > 0 and row[0] is not None else ""
        if i <= 1:
            continue
        if col0.upper().startswith("CHRONOLOGICAL CASH"):
            in_register = True
            continue
        if in_register and col0 == "Date":
            continue

        rem_row = remark_rows[i] if i < len(remark_rows) else []
        remark = str(rem_row[0]).strip() if rem_row and rem_row[0] is not None else ""

        if not in_register:
            if col0 and not col0.upper().startswith("TOTAL CASH") and not col0.startswith("No Cash/Bank"):
                if remark:
                    acct_remarks[col0.lower()] = remark
        else:
            if not col0:
                continue
            vdate = col0.lower()
            vno = _norm_key_str(row[1] if len(row) > 1 else "")
            vtype = _norm_key_str(row[2] if len(row) > 2 else "")
            acct = _norm_key_str(row[3] if len(row) > 3 else "")
            net_r = net_rows[i] if i < len(net_rows) else []
            net_s = _norm_amount_str(net_r[0] if net_r else "")
            base = (vdate, vno, vtype, acct, net_s)
            occ = seen[base]
            seen[base] += 1
            if remark:
                entry_remarks[(*base, occ)] = remark

    return acct_remarks, entry_remarks


def parse_all_entries_remarks(
    key_rows: list[list[Any]],
    impact_rows: list[list[Any]],
    remark_rows: list[list[Any]],
) -> dict[tuple[str, str, str, str, str, int], str]:
    """Map (date, vch_no, type, ledger, signed_impact, occurrence) -> remark from All Entries."""
    if not remark_rows:
        return {}
    out: dict[tuple[str, str, str, str, str, int], str] = {}
    seen: Counter[tuple[str, str, str, str, str]] = Counter()
    for i, r_row in enumerate(remark_rows):
        if i >= len(key_rows):
            break
        k_row = key_rows[i]
        vdate = _norm_key_str(k_row[0] if len(k_row) > 0 else "")
        vno = _norm_key_str(k_row[1] if len(k_row) > 1 else "")
        vtype = _norm_key_str(k_row[2] if len(k_row) > 2 else "")
        ledger = _norm_key_str(k_row[4] if len(k_row) > 4 else "")
        imp_r = impact_rows[i] if i < len(impact_rows) else []
        imp_s = _norm_amount_str(imp_r[0] if imp_r else "")
        base = (vdate, vno, vtype, ledger, imp_s)
        occ = seen[base]
        seen[base] += 1
        remark = str(r_row[0]).strip() if r_row and r_row[0] is not None else ""
        if remark:
            out[(*base, occ)] = remark
    return out


def _build_debtors_tab(
    snapshot: CompanyAccountingSnapshot,
    *,
    preserved_remarks: dict[str, str] | None = None,
) -> TabPayload:
    remarks_map = preserved_remarks or {}
    header = [
        "Party Name",
        "Opening",
        "Total Billed (+Dr)",
        "Total Received (-Cr)",
        "Balance Left to Receive",
        "0-30d",
        "31-60d",
        "61-90d",
        "90+d Overdue",
        "Status",
        "Phone",
        "GSTIN",
        "Remarks",
    ]
    rows: list[list[Any]] = [header]

    for d in snapshot.debtors:
        rows.append(
            [
                d.party_name,
                d.opening,
                d.total_billed,
                d.total_received,
                d.balance_left,
                d.age_0_30,
                d.age_31_60,
                d.age_61_90,
                d.age_90_plus,
                d.status,
                d.phone,
                d.gstin,
                remarks_map.get(d.party_name.lower(), ""),
            ]
        )

    data_end_row = len(rows)
    if snapshot.debtors:
        rows.append(
            [
                f"TOTAL ({len(snapshot.debtors)} Debtors)",
                Formula(f"=SUM(B2:B{data_end_row})"),
                Formula(f"=SUM(C2:C{data_end_row})"),
                Formula(f"=SUM(D2:D{data_end_row})"),
                Formula(f"=SUM(E2:E{data_end_row})"),
                Formula(f"=SUM(F2:F{data_end_row})"),
                Formula(f"=SUM(G2:G{data_end_row})"),
                Formula(f"=SUM(H2:H{data_end_row})"),
                Formula(f"=SUM(I2:I{data_end_row})"),
                "",
                "",
                "",
                "",
            ]
        )
    else:
        rows.append(["No sundry debtors found", ZERO, ZERO, ZERO, ZERO, ZERO, ZERO, ZERO, ZERO, "PAID", "", "", ""])
        data_end_row = 2

    return TabPayload(
        title="Debtors (Receivables)",
        rows=rows,
        col_count=13,
        min_row_count=max(20, len(rows) + 5),
        frozen_rows=1,
        meta={
            "kind": "debtors",
            "data_start_row": 2,
            "data_end_row": data_end_row,
            "total_row": len(rows) if snapshot.debtors else None,
        },
    )


def parse_existing_bill_remarks(
    raw_rows: list[list[Any]],
) -> tuple[dict[tuple[str, str], tuple[str, ...]], tuple[str, ...]]:
    """Extract user-entered Remarks (Cols G..J) from an existing `Bills Receivable` tab (B1:J).

    Preserves staff follow-up notes in Col G (`Remarks / Follow-up`) and any extra open
    columns H..J across automatic 60-second syncs, plus any custom headers written in H2:J2.
    Expected input range is `'Bills Receivable'!B1:J` (0=Ref No, 1=Party Name, 5..8=Cols G..J).
    """
    remarks: dict[tuple[str, str], tuple[str, ...]] = {}
    extra_headers: tuple[str, ...] = ("", "", "")
    current_party = ""

    for r_idx, row in enumerate(raw_rows):
        if r_idx == 0:
            continue
        if r_idx == 1:
            # Preserve any user-typed column titles in H2:J2 (indices 6..8 in B1:J)
            extra_headers = tuple(
                str(row[c]).strip() if len(row) > c and row[c] is not None else ""
                for c in (6, 7, 8)
            )
            continue

        ref_no = str(row[0]).strip() if len(row) > 0 and row[0] is not None else ""
        party_cell = str(row[1]).strip() if len(row) > 1 and row[1] is not None else ""
        note_cells = tuple(
            str(row[c]).strip() if len(row) > c and row[c] is not None else ""
            for c in (5, 6, 7, 8)
        )
        has_note = any(note_cells)

        if party_cell and not ref_no:
            if party_cell.startswith("GRAND TOTAL"):
                continue
            if party_cell.startswith("Total — "):
                if current_party and has_note:
                    remarks[(current_party.lower(), "__SUBTOTAL__")] = note_cells
                continue
            current_party = party_cell
            if has_note:
                remarks[(current_party.lower(), "__PARTY__")] = note_cells
        elif ref_no and current_party and has_note:
            remarks[(current_party.lower(), ref_no.lower())] = note_cells

    return remarks, extra_headers


def _normalize_bill_remark_tuple(val: str | tuple[str, ...] | None) -> tuple[str, str, str, str]:
    if not val:
        return ("", "", "", "")
    if isinstance(val, str):
        return (val, "", "", "")
    padded = list(val[:4]) + [""] * max(0, 4 - len(val))
    return (padded[0], padded[1], padded[2], padded[3])


def _build_bills_receivable_tab(
    snapshot: CompanyAccountingSnapshot,
    *,
    preserved_remarks: dict[tuple[str, str], Any] | None = None,
    extra_headers: tuple[str, ...] = (),
) -> TabPayload:
    remarks_map = preserved_remarks or {}
    h_hdr = extra_headers[0] if len(extra_headers) > 0 else ""
    i_hdr = extra_headers[1] if len(extra_headers) > 1 else ""
    j_hdr = extra_headers[2] if len(extra_headers) > 2 else ""

    period_start = snapshot.company.books_from.strftime("%d-%b-%y") if snapshot.company.books_from else snapshot.financial_year
    as_of_str = snapshot.as_of_date.strftime("%d-%b-%y")

    rows: list[list[Any]] = [
        [
            f"BILLS RECEIVABLE (PENDING BILLS) — {snapshot.company.name} ({period_start} to {as_of_str})",
            "",
            "",
            "",
            "",
            "",
            "",
            "",
            "",
            "",
        ],
        [
            "Date",
            "Ref. No.",
            "Party's Name",
            "Pending Amount",
            "Due on",
            "Overdue by days",
            "Remarks / Follow-up",
            h_hdr,
            i_hdr,
            j_hdr,
        ],
    ]

    party_header_rows: list[int] = []  # 1-based row numbers
    subtotal_rows: list[int] = []
    bill_row_indices: list[int] = []
    total_bills = 0

    if snapshot.bills_receivable:
        for group in snapshot.bills_receivable:
            p_notes = _normalize_bill_remark_tuple(
                remarks_map.get((group.party_name.lower(), "__PARTY__"))
            )
            # Party group header row (matches Tally format: Party's Name in Col C, Remarks in Cols G..J)
            party_row_1based = len(rows) + 1
            party_header_rows.append(party_row_1based)
            rows.append(["", "", group.party_name, "", "", "", *p_notes])

            first_bill_r = len(rows) + 1
            for bill in group.bills:
                bill_r = len(rows) + 1
                bill_row_indices.append(bill_r)
                total_bills += 1
                b_notes = _normalize_bill_remark_tuple(
                    remarks_map.get((group.party_name.lower(), bill.ref_no.lower()))
                )
                rows.append(
                    [
                        bill.bill_date,
                        bill.ref_no,
                        "",
                        bill.pending_amount,
                        bill.due_date,
                        Formula(f"=MAX(0, TODAY()-E{bill_r})"),
                        *b_notes,
                    ]
                )
            last_bill_r = len(rows)

            # Party subtotal row
            sub_r = len(rows) + 1
            subtotal_rows.append(sub_r)
            s_notes = _normalize_bill_remark_tuple(
                remarks_map.get((group.party_name.lower(), "__SUBTOTAL__"))
            )
            rows.append(
                [
                    "",
                    "",
                    f"Total — {group.party_name}",
                    Formula(f"=SUM(D{first_bill_r}:D{last_bill_r})"),
                    "",
                    "",
                    *s_notes,
                ]
            )

        last_body_row = len(rows)
        grand_total_row = last_body_row + 1
        # Sum ONLY actual bill rows (non-blank Ref. No. in Col B) so party subtotals are never double-counted
        rows.append(
            [
                "",
                "",
                f"GRAND TOTAL ({len(snapshot.bills_receivable)} Parties | {total_bills} Pending Bills)",
                Formula(f'=SUMIF(B3:B{last_body_row}, "<>", D3:D{last_body_row})'),
                "",
                "",
                "",
                "",
                "",
                "",
            ]
        )
    else:
        rows.append(["", "", "No pending bills receivable", ZERO, "", "", "", "", "", ""])
        grand_total_row = None

    return TabPayload(
        title="Bills Receivable",
        rows=rows,
        col_count=10,
        min_row_count=max(25, len(rows) + 5),
        frozen_rows=2,
        meta={
            "kind": "bills_receivable",
            "party_header_rows": party_header_rows,
            "subtotal_rows": subtotal_rows,
            "grand_total_row": grand_total_row,
            "total_bills": total_bills,
        },
    )


def _build_party_ledger_tab(
    snapshot: CompanyAccountingSnapshot,
    *,
    selected_party: str | None = None,
    min_rows: int = 200,
) -> TabPayload:
    # Build complete sorted ledger lookup list (Debtors/Creditors/All ledgers cleanly sorted)
    # Place Debtors first (highest balance), then Creditors, then all remaining ledgers alphabetically
    # so the dropdown immediately highlights key parties at the top!
    seen_names: set[str] = set()
    ordered_ledgers: list[tuple[str, str, str, Decimal]] = []

    ledger_by_name = {l.name: l for l in snapshot.ledgers}

    for d in snapshot.debtors:
        if d.party_name not in seen_names and d.party_name in ledger_by_name:
            l = ledger_by_name[d.party_name]
            ordered_ledgers.append((l.name, l.primary_group or l.parent_group_name, l.nature, l.opening_dr_minus_cr))
            seen_names.add(d.party_name)

    for c in snapshot.creditors:
        if c.party_name not in seen_names and c.party_name in ledger_by_name:
            l = ledger_by_name[c.party_name]
            ordered_ledgers.append((l.name, l.primary_group or l.parent_group_name, l.nature, l.opening_dr_minus_cr))
            seen_names.add(c.party_name)

    for l in sorted(snapshot.ledgers, key=lambda x: x.name.lower()):
        if l.name not in seen_names:
            ordered_ledgers.append((l.name, l.primary_group or l.parent_group_name, l.nature, l.opening_dr_minus_cr))
            seen_names.add(l.name)

    # Include any ledger names appearing in entries that weren't in ledgers master
    for e in snapshot.all_entries:
        if e.ledger_name and e.ledger_name not in seen_names:
            ordered_ledgers.append((e.ledger_name, e.group_name, "", ZERO))
            seen_names.add(e.ledger_name)

    if not ordered_ledgers:
        ordered_ledgers.append(("(No Ledgers)", "", "", ZERO))

    # Preserve user's previously chosen party if it still exists; else default to #1 Debtor / first ledger
    valid_names = {x[0] for x in ordered_ledgers}
    if selected_party and selected_party in valid_names:
        default_party = selected_party
    else:
        default_party = ordered_ledgers[0][0]

    # Hidden lookup table sits in Columns M..P (0-based cols 12..15):
    # M: Ledger Name | N: Group | O: Nature | P: Opening Balance (+Dr / -Cr)
    lookup_last_row = 1 + len(ordered_ledgers)

    # Size Party Ledger generously so dynamic FILTER + SCAN never hits grid edge
    entry_counts = Counter(e.ledger_name for e in snapshot.all_entries)
    max_ledger_entries = max(entry_counts.values(), default=0)
    grid_rows_needed = max(min_rows, lookup_last_row + 10, max_ledger_entries + 30)

    # Build visible header/selector block (A1:I6) cleanly separate from spill formulas (A7, I7)
    # and hidden lookup table (M1:P<lookup_last_row>) so FILTER & SCAN spill with zero #REF! risk.
    top_rows: list[list[Any]] = [
        [f"INTERACTIVE PARTY & LEDGER STATEMENT — {snapshot.company.name}", "", "", "", "", "", "", "", ""],
        [
            "Select any party or ledger from the dropdown in cell B3 to view live +/- transactions and running balance.",
            "",
            "",
            "",
            "",
            "",
            "",
            "",
            "",
        ],
        [
            "Select Party / Ledger:",
            default_party,
            "Group:",
            Formula(f'=IFERROR(INDEX($N$2:$N${lookup_last_row}, MATCH($B$3, $M$2:$M${lookup_last_row}, 0)), "")'),
            "Nature:",
            Formula(f'=IFERROR(INDEX($O$2:$O${lookup_last_row}, MATCH($B$3, $M$2:$M${lookup_last_row}, 0)), "")'),
            "Transactions:",
            Formula("=COUNTIF('All Entries'!$E$2:$E, $B$3)"),
            "",
        ],
        [
            "Opening Balance:",
            Formula(f"=IFERROR(INDEX($P$2:$P${lookup_last_row}, MATCH($B$3, $M$2:$M${lookup_last_row}, 0)), 0)"),
            "Total +Dr (Billed/In):",
            Formula("=SUMIF('All Entries'!$E$2:$E, $B$3, 'All Entries'!$H$2:$H)"),
            "Total -Cr (Recd/Out):",
            Formula("=SUMIF('All Entries'!$E$2:$E, $B$3, 'All Entries'!$I$2:$I)"),
            "Closing Balance:",
            Formula("=B4 + SUMIF('All Entries'!$E$2:$E, $B$3, 'All Entries'!$G$2:$G)"),
            Formula(
                '=IF(ABS(H4)<0.01, "PAID", '
                'IF(H4>0, IF(OR(F3="Assets", F3="Expenses"), "PENDING", "ADVANCE (Dr)"), '
                'IF(OR(F3="Liabilities", F3="Income"), "PAYABLE (Cr)", "CREDIT (Cr)")))'
            ),
        ],
        ["", "", "", "", "", "", "", "", ""],
        [
            "Date",
            "Vch No",
            "Type",
            "Items / Qty",
            "Narration",
            "+ Amount (Dr/In)",
            "- Amount (Cr/Out)",
            "Net Impact (+/-)",
            "Running Balance",
        ],
    ]

    filter_formula = Formula(
        "=IFERROR("
        "FILTER({'All Entries'!$A$2:$C, 'All Entries'!$J$2:$K, "
        "'All Entries'!$H$2:$H, 'All Entries'!$I$2:$I, 'All Entries'!$G$2:$G}, "
        "'All Entries'!$E$2:$E=$B$3), "
        '{"No transactions found","","","","","","",""})'
    )
    running_bal_formula = Formula(
        '=IFERROR(IF(A7="No transactions found", "", '
        "SCAN($B$4, FILTER('All Entries'!$G$2:$G, 'All Entries'!$E$2:$E=$B$3), "
        'LAMBDA(acc, val, acc + val))), "")'
    )

    lookup_rows: list[list[Any]] = [["_LedgerName", "_Group", "_Nature", "_OpeningDrCr"]]
    for lname, grp, nat, opening in ordered_ledgers:
        lookup_rows.append([lname, grp, nat, opening])

    # Keep representative rows for inspection/tests alongside exact non-overlapping RangeBlocks
    preview_rows = top_rows + [[filter_formula, "", "", "", "", "", "", "", running_bal_formula]]

    explicit_ranges = (
        RangeBlock(a1_range="A1:I6", rows=top_rows),
        RangeBlock(a1_range="A7:A7", rows=[[filter_formula]]),
        RangeBlock(a1_range="I7:I7", rows=[[running_bal_formula]]),
        RangeBlock(a1_range=f"M1:P{lookup_last_row}", rows=lookup_rows),
    )

    return TabPayload(
        title="Party Ledger",
        rows=preview_rows,
        col_count=16,
        min_row_count=grid_rows_needed,
        frozen_rows=1,
        meta={
            "kind": "party_ledger",
            "lookup_last_row": lookup_last_row,
            "default_party": default_party,
            "grid_rows_needed": grid_rows_needed,
            "ledger_names": [x[0] for x in ordered_ledgers],
        },
        explicit_ranges=explicit_ranges,
    )


def _build_cash_bank_tab(
    snapshot: CompanyAccountingSnapshot,
    *,
    acct_remarks: dict[str, str] | None = None,
    entry_remarks: dict[tuple[str, str, str, str, str, int], str] | None = None,
) -> TabPayload:
    a_rem = acct_remarks or {}
    e_rem = entry_remarks or {}
    rows: list[list[Any]] = [
        [
            f"CASH, BANK & OD BOOK — {snapshot.company.name} ({snapshot.financial_year})",
            "",
            "",
            "",
            "",
            "",
            "",
            "",
            "",
            "",
            "",
        ],
        [
            "Account Name",
            "Group",
            "Opening Balance",
            "Total Inflow (+Dr)",
            "Total Outflow (-Cr)",
            "Closing Balance",
            "Status",
            "",
            "",
            "",
            "Remarks",
        ],
    ]

    acct_start_row = 3
    if snapshot.cash_bank_accounts:
        for acct in snapshot.cash_bank_accounts:
            status = "AVAILABLE" if acct.closing_balance >= ZERO else "OVERDRAWN"
            rows.append(
                [
                    acct.account_name,
                    acct.group_name,
                    acct.opening_balance,
                    acct.total_inflow,
                    acct.total_outflow,
                    acct.closing_balance,
                    status,
                    "",
                    "",
                    "",
                    a_rem.get(acct.account_name.lower(), ""),
                ]
            )
        acct_end_row = len(rows)
        acct_total_row = acct_end_row + 1
        rows.append(
            [
                f"TOTAL CASH & BANK ({len(snapshot.cash_bank_accounts)} Accounts)",
                "",
                Formula(f"=SUM(C{acct_start_row}:C{acct_end_row})"),
                Formula(f"=SUM(D{acct_start_row}:D{acct_end_row})"),
                Formula(f"=SUM(E{acct_start_row}:E{acct_end_row})"),
                Formula(f"=SUM(F{acct_start_row}:F{acct_end_row})"),
                "",
                "",
                "",
                "",
                "",
            ]
        )
    else:
        rows.append(["No Cash/Bank accounts found", "", ZERO, ZERO, ZERO, ZERO, "AVAILABLE", "", "", "", ""])
        acct_end_row = 3
        acct_total_row = None

    # Spacer + Chronological Register
    rows.append([""] * 11)
    register_banner_row = len(rows) + 1
    rows.append(
        [
            "CHRONOLOGICAL CASH & BANK REGISTER (+Inflow / -Outflow with Live Running Balance per Account)",
            "",
            "",
            "",
            "",
            "",
            "",
            "",
            "",
            "",
            "",
        ]
    )
    register_header_row = len(rows) + 1
    rows.append(
        [
            "Date",
            "Vch No",
            "Type",
            "Account",
            "Counterparty / Particular",
            "Inflow (+Dr)",
            "Outflow (-Cr)",
            "Net (+/-)",
            "Account Running Balance",
            "Narration",
            "Remarks",
        ]
    )

    register_start_row = len(rows) + 1
    if snapshot.cash_bank_entries:
        seen_cb: Counter[tuple[str, str, str, str, str]] = Counter()
        for entry in snapshot.cash_bank_entries:
            base = (
                entry.voucher_date.isoformat().lower(),
                entry.voucher_number.strip().lower(),
                entry.voucher_type.strip().lower(),
                entry.account_name.strip().lower(),
                _norm_amount_str(entry.net_impact),
            )
            occ = seen_cb[base]
            seen_cb[base] += 1
            rows.append(
                [
                    entry.voucher_date,
                    entry.voucher_number,
                    entry.voucher_type,
                    entry.account_name,
                    entry.counterparty,
                    entry.inflow,
                    entry.outflow,
                    entry.net_impact,
                    entry.running_balance,
                    entry.narration,
                    e_rem.get((*base, occ), ""),
                ]
            )
    else:
        rows.append(["", "", "", "No cash or bank transactions", "", ZERO, ZERO, ZERO, ZERO, "", ""])

    register_end_row = len(rows)

    return TabPayload(
        title="Cash & Bank Book",
        rows=rows,
        col_count=11,
        min_row_count=max(25, len(rows) + 5),
        frozen_rows=1,
        meta={
            "kind": "cash_bank",
            "acct_start_row": acct_start_row,
            "acct_end_row": acct_end_row,
            "acct_total_row": acct_total_row,
            "register_banner_row": register_banner_row,
            "register_header_row": register_header_row,
            "register_start_row": register_start_row,
            "register_end_row": register_end_row,
        },
    )


def _build_creditors_tab(
    snapshot: CompanyAccountingSnapshot,
    *,
    preserved_remarks: dict[str, str] | None = None,
) -> TabPayload:
    remarks_map = preserved_remarks or {}
    header = [
        "Party Name",
        "Opening",
        "Total Purchased (+Cr)",
        "Total Paid (-Dr)",
        "Balance Left to Pay",
        "Status",
        "Remarks",
    ]
    rows: list[list[Any]] = [header]

    for c in snapshot.creditors:
        rows.append(
            [
                c.party_name,
                c.opening,
                c.total_purchased,
                c.total_paid,
                c.balance_left,
                c.status,
                remarks_map.get(c.party_name.lower(), ""),
            ]
        )

    data_end_row = len(rows)
    if snapshot.creditors:
        rows.append(
            [
                f"TOTAL ({len(snapshot.creditors)} Creditors)",
                Formula(f"=SUM(B2:B{data_end_row})"),
                Formula(f"=SUM(C2:C{data_end_row})"),
                Formula(f"=SUM(D2:D{data_end_row})"),
                Formula(f"=SUM(E2:E{data_end_row})"),
                "",
                "",
            ]
        )
    else:
        rows.append(["No sundry creditors found", ZERO, ZERO, ZERO, ZERO, "PAID", ""])
        data_end_row = 2

    return TabPayload(
        title="Creditors (Payables)",
        rows=rows,
        col_count=7,
        min_row_count=max(20, len(rows) + 5),
        frozen_rows=1,
        meta={
            "kind": "creditors",
            "data_start_row": 2,
            "data_end_row": data_end_row,
            "total_row": len(rows) if snapshot.creditors else None,
        },
    )


def _build_sales_purchase_tab(
    snapshot: CompanyAccountingSnapshot,
    *,
    preserved_remarks: dict[tuple[str, str, str, str, int], str] | None = None,
) -> TabPayload:
    remarks_map = preserved_remarks or {}
    header = [
        "Date",
        "Vch No",
        "Type",
        "Party",
        "Items & Qty",
        "Amount",
        "Narration",
        "Remarks",
    ]
    rows: list[list[Any]] = [header]

    seen_sp: Counter[tuple[str, str, str, str]] = Counter()
    for sp in snapshot.sales_purchase:
        base = (
            sp.voucher_date.isoformat().lower(),
            sp.voucher_number.strip().lower(),
            sp.base_voucher_type.strip().lower(),
            sp.party_name.strip().lower(),
        )
        occ = seen_sp[base]
        seen_sp[base] += 1
        rows.append(
            [
                sp.voucher_date,
                sp.voucher_number,
                sp.base_voucher_type,
                sp.party_name,
                sp.items_summary,
                sp.amount,
                sp.narration,
                remarks_map.get((*base, occ), ""),
            ]
        )

    data_end_row = len(rows)
    if snapshot.sales_purchase:
        rows.append(
            [
                f"TOTAL ({len(snapshot.sales_purchase)} Invoices)",
                "",
                "",
                "",
                "",
                Formula(f"=SUM(F2:F{data_end_row})"),
                "",
                "",
            ]
        )
    else:
        rows.append(["", "", "", "No Sales or Purchase vouchers found", "", ZERO, "", ""])
        data_end_row = 2

    return TabPayload(
        title="Sales & Purchase",
        rows=rows,
        col_count=8,
        min_row_count=max(20, len(rows) + 5),
        frozen_rows=1,
        meta={
            "kind": "sales_purchase",
            "data_start_row": 2,
            "data_end_row": data_end_row,
            "total_row": len(rows) if snapshot.sales_purchase else None,
        },
    )


def _build_pnl_balance_sheet_tab(snapshot: CompanyAccountingSnapshot) -> TabPayload:
    stmt = snapshot.statements
    # Left block (Cols A-D): Trading A/c + P&L A/c
    left_rows: list[tuple[list[Any], str]] = []  # (4 cells, style_tag)

    # Trading Account
    left_rows.append((["TRADING ACCOUNT", "", "", "Trading"], "subsection"))
    if stmt.opening_stock != ZERO:
        left_rows.append((["Opening Stock", stmt.opening_stock, "", "Trading Dr"], "normal"))
    for line in stmt.purchase_lines:
        left_rows.append(([line.label, line.amount, "", "Purchase"], "normal"))
    for line in stmt.direct_expense_lines:
        left_rows.append(([line.label, line.amount, "", "Direct Exp"], "normal"))
    for line in stmt.sales_lines:
        left_rows.append(([line.label, "", line.amount, "Sales"], "normal"))
    for line in stmt.direct_income_lines:
        left_rows.append(([line.label, "", line.amount, "Direct Inc"], "normal"))
    if stmt.closing_stock != ZERO:
        left_rows.append((["Closing Stock", "", stmt.closing_stock, "Trading Cr"], "normal"))

    gp_label = "GROSS PROFIT (c/d)" if stmt.gross_profit >= ZERO else "GROSS LOSS (c/d)"
    left_rows.append(
        (
            [
                gp_label,
                stmt.gross_profit if stmt.gross_profit >= ZERO else "",
                abs(stmt.gross_profit) if stmt.gross_profit < ZERO else "",
                "Trading Result",
            ],
            "highlight",
        )
    )

    # Profit & Loss Account
    left_rows.append((["PROFIT & LOSS ACCOUNT", "", "", "P&L"], "subsection"))
    left_rows.append(
        (
            [
                "Gross Profit / (Loss) b/d",
                abs(stmt.gross_profit) if stmt.gross_profit < ZERO else "",
                stmt.gross_profit if stmt.gross_profit >= ZERO else "",
                "P&L",
            ],
            "normal",
        )
    )
    for line in stmt.indirect_income_lines:
        left_rows.append(([line.label, "", line.amount, "Indirect Inc"], "normal"))
    for line in stmt.indirect_expense_lines:
        left_rows.append(([line.label, line.amount, "", "Indirect Exp"], "normal"))

    np_label = "NET PROFIT" if stmt.net_profit >= ZERO else "NET LOSS"
    left_rows.append(([np_label, "", stmt.net_profit, "Bottom Line"], "total"))

    # Right block (Cols F-I): Balance Sheet (Liabilities vs Assets side-by-side)
    liab_items: list[tuple[str, Decimal]] = [(x.label, x.amount) for x in stmt.liability_lines]
    liab_items.append(("Profit & Loss A/c (Current Period)", stmt.net_profit))
    if stmt.opening_balance_diff < ZERO:
        liab_items.append(("Diff. in Opening Balances", -stmt.opening_balance_diff))

    asset_items: list[tuple[str, Decimal]] = [(x.label, x.amount) for x in stmt.asset_lines]
    if stmt.opening_balance_diff > ZERO:
        asset_items.append(("Diff. in Opening Balances", stmt.opening_balance_diff))

    bs_item_count = max(len(liab_items), len(asset_items), 1)
    bs_data_start_row = 4  # 1-based row where Balance Sheet items start
    bs_data_end_row = bs_data_start_row + bs_item_count - 1
    bs_total_row = bs_data_end_row + 1
    bs_check_row = bs_total_row + 1

    right_rows: list[tuple[list[Any], str]] = []
    for i in range(bs_item_count):
        l_name, l_amt = liab_items[i] if i < len(liab_items) else ("", "")
        a_name, a_amt = asset_items[i] if i < len(asset_items) else ("", "")
        right_rows.append(([l_name, l_amt, a_name, a_amt], "normal"))

    right_rows.append(
        (
            [
                "TOTAL LIABILITIES",
                Formula(f"=SUM(G{bs_data_start_row}:G{bs_data_end_row})"),
                "TOTAL ASSETS",
                Formula(f"=SUM(I{bs_data_start_row}:I{bs_data_end_row})"),
            ],
            "total",
        )
    )
    right_rows.append(
        (
            [
                "BALANCE SHEET CHECK",
                Formula(
                    f'=IF(ABS(G{bs_total_row}-I{bs_total_row})<0.01, "TALLIED (₹0.00)", '
                    f'"DIFF: " & TEXT(G{bs_total_row}-I{bs_total_row}, "₹#,##,##0.00"))'
                ),
                "Opening Trial Balance Diff",
                stmt.opening_balance_diff,
            ],
            "check",
        )
    )

    # Combine left & right blocks cleanly into 9 columns (A..D, spacer E, F..I)
    rows: list[list[Any]] = [
        [
            f"TRADING, P&L & BALANCE SHEET — {snapshot.company.name} ({snapshot.financial_year})",
            "",
            "",
            "",
            "",
            "",
            "",
            "",
            "",
        ],
        [
            "TRADING & PROFIT & LOSS ACCOUNT",
            "",
            "",
            "",
            "",
            f"BALANCE SHEET (AS OF {snapshot.as_of_date.isoformat()})",
            "",
            "",
            "",
        ],
        [
            "Particulars",
            "Dr / Expense (₹)",
            "Cr / Income (₹)",
            "Category",
            "",
            "Liabilities & Capital",
            "Amount (₹)",
            "Assets",
            "Amount (₹)",
        ],
    ]

    left_highlight_rows: list[int] = []
    left_subsection_rows: list[int] = []
    left_total_row: int | None = None

    max_body = max(len(left_rows), len(right_rows))
    for i in range(max_body):
        l_cells, l_tag = left_rows[i] if i < len(left_rows) else (["", "", "", ""], "normal")
        r_cells, _ = right_rows[i] if i < len(right_rows) else (["", "", "", ""], "normal")
        sheet_row_1based = 4 + i
        if l_tag == "subsection":
            left_subsection_rows.append(sheet_row_1based)
        elif l_tag == "highlight":
            left_highlight_rows.append(sheet_row_1based)
        elif l_tag == "total":
            left_total_row = sheet_row_1based
        rows.append(l_cells + [""] + r_cells)

    return TabPayload(
        title="P&L & Balance Sheet",
        rows=rows,
        col_count=9,
        min_row_count=max(25, len(rows) + 5),
        frozen_rows=1,
        meta={
            "kind": "pnl_bs",
            "left_subsection_rows": left_subsection_rows,
            "left_highlight_rows": left_highlight_rows,
            "left_total_row": left_total_row,
            "bs_data_start_row": bs_data_start_row,
            "bs_data_end_row": bs_data_end_row,
            "bs_total_row": bs_total_row,
            "bs_check_row": bs_check_row,
        },
    )


def _build_all_entries_tab(
    snapshot: CompanyAccountingSnapshot,
    *,
    preserved_remarks: dict[tuple[str, str, str, str, str, int], str] | None = None,
) -> TabPayload:
    remarks_map = preserved_remarks or {}
    header = [
        "Date",
        "Vch No",
        "Type",
        "Party",
        "Ledger",
        "Group",
        "Signed +/- Impact",
        "Debit",
        "Credit",
        "Items/Qty",
        "Narration",
        "Remarks",
    ]
    rows: list[list[Any]] = [header]

    if remarks_map:
        seen_ae: Counter[tuple[str, str, str, str, str]] = Counter()
        for e in snapshot.all_entries:
            base = (
                e.voucher_date.isoformat().lower(),
                e.voucher_number.strip().lower(),
                e.voucher_type.strip().lower(),
                e.ledger_name.strip().lower(),
                _norm_amount_str(e.signed_impact),
            )
            occ = seen_ae[base]
            seen_ae[base] += 1
            rows.append(
                [
                    e.voucher_date,
                    e.voucher_number,
                    e.voucher_type,
                    e.party_name,
                    e.ledger_name,
                    e.group_name,
                    e.signed_impact,
                    e.debit_amount,
                    e.credit_amount,
                    e.items_summary,
                    e.narration,
                    remarks_map.get((*base, occ), ""),
                ]
            )
    else:
        # Fast path when no remarks exist on All Entries (zero Counter overhead on 20,000+ rows)
        for e in snapshot.all_entries:
            rows.append(
                [
                    e.voucher_date,
                    e.voucher_number,
                    e.voucher_type,
                    e.party_name,
                    e.ledger_name,
                    e.group_name,
                    e.signed_impact,
                    e.debit_amount,
                    e.credit_amount,
                    e.items_summary,
                    e.narration,
                    "",
                ]
            )

    return TabPayload(
        title="All Entries",
        rows=rows,
        col_count=12,
        min_row_count=max(20, len(rows) + 10),
        frozen_rows=1,
        meta={
            "kind": "all_entries",
            "data_end_row": max(2, len(rows)),
        },
    )


def build_company_workbook_payload(
    snapshot: CompanyAccountingSnapshot,
    *,
    selected_party: str | None = None,
    party_ledger_min_rows: int = 200,
    preserved_bill_remarks: dict[tuple[str, str], str] | None = None,
    preserved_edits: PreservedSheetEdits | None = None,
) -> list[TabPayload]:
    """Build all 9 formatted tab payloads for a single company Google Sheet."""
    edits = preserved_edits or PreservedSheetEdits(
        selected_party=selected_party,
        bill_remarks=preserved_bill_remarks or {},
    )
    eff_selected = selected_party if selected_party is not None else edits.selected_party
    eff_bill_remarks = preserved_bill_remarks if preserved_bill_remarks is not None else edits.bill_remarks

    return [
        _build_dashboard_tab(snapshot),
        _build_debtors_tab(snapshot, preserved_remarks=edits.debtor_remarks),
        _build_bills_receivable_tab(
            snapshot,
            preserved_remarks=eff_bill_remarks,
            extra_headers=edits.bill_extra_headers,
        ),
        _build_party_ledger_tab(
            snapshot,
            selected_party=eff_selected,
            min_rows=party_ledger_min_rows,
        ),
        _build_cash_bank_tab(
            snapshot,
            acct_remarks=edits.cash_bank_acct_remarks,
            entry_remarks=edits.cash_bank_entry_remarks,
        ),
        _build_creditors_tab(snapshot, preserved_remarks=edits.creditor_remarks),
        _build_sales_purchase_tab(snapshot, preserved_remarks=edits.sales_purchase_remarks),
        _build_pnl_balance_sheet_tab(snapshot),
        _build_all_entries_tab(snapshot, preserved_remarks=edits.all_entries_remarks),
    ]


def build_master_workbook_payload(
    snapshots: list[CompanyAccountingSnapshot],
) -> list[TabPayload]:
    """Build the 3-tab Master Consolidated Google Sheet summarizing all companies side-by-side."""
    # Tab 1: Consolidated Overview
    overview_header = [
        "Company Name",
        "Financial Year",
        "Total Sales",
        "Total Purchases",
        "Gross Profit",
        "Net Profit / (Loss)",
        "Cash & Bank Total",
        "Total Receivables",
        "Total Payables",
        "Overdue >90d",
        "BS Status",
        "Last Tally Sync (IST)",
        "Last Sheet Sync (IST)",
    ]
    overview_rows: list[list[Any]] = [overview_header]
    for snap in sorted(snapshots, key=lambda s: s.company.name.lower()):
        k = snap.kpis
        overview_rows.append(
            [
                k.company_name,
                k.financial_year,
                k.total_sales,
                k.total_purchases,
                k.gross_profit,
                k.net_profit,
                k.cash_and_bank_total,
                k.total_receivables,
                k.total_payables,
                k.overdue_90_plus,
                "TALLIED" if snap.statements.is_tallied else "CHECK DIFF",
                k.last_tally_sync_ist,
                k.last_sheet_sync_ist,
            ]
        )

    ov_end = len(overview_rows)
    if snapshots:
        overview_rows.append(
            [
                f"GRAND TOTAL ({len(snapshots)} Companies)",
                "",
                Formula(f"=SUM(C2:C{ov_end})"),
                Formula(f"=SUM(D2:D{ov_end})"),
                Formula(f"=SUM(E2:E{ov_end})"),
                Formula(f"=SUM(F2:F{ov_end})"),
                Formula(f"=SUM(G2:G{ov_end})"),
                Formula(f"=SUM(H2:H{ov_end})"),
                Formula(f"=SUM(I2:I{ov_end})"),
                Formula(f"=SUM(J2:J{ov_end})"),
                "",
                "",
                "",
            ]
        )

    # Tab 2: All Debtors Snapshot (non-zero / active debtors across all companies)
    debtor_header = [
        "Company Name",
        "Party Name",
        "Total Billed (+Dr)",
        "Total Received (-Cr)",
        "Balance Left to Receive",
        "0-30d",
        "31-60d",
        "61-90d",
        "90+d Overdue",
        "Status",
        "Phone",
        "GSTIN",
    ]
    all_debtors: list[tuple[str, Any]] = []
    for snap in snapshots:
        for d in snap.debtors:
            if d.balance_left != ZERO or d.total_billed != ZERO:
                all_debtors.append((snap.company.name, d))
    all_debtors.sort(key=lambda pair: (-pair[1].balance_left, pair[0].lower(), pair[1].party_name.lower()))

    debtor_rows: list[list[Any]] = [debtor_header]
    for cname, d in all_debtors:
        debtor_rows.append(
            [
                cname,
                d.party_name,
                d.total_billed,
                d.total_received,
                d.balance_left,
                d.age_0_30,
                d.age_31_60,
                d.age_61_90,
                d.age_90_plus,
                d.status,
                d.phone,
                d.gstin,
            ]
        )
    md_end = len(debtor_rows)
    if all_debtors:
        debtor_rows.append(
            [
                f"GRAND TOTAL ({len(all_debtors)} Debtors)",
                "",
                Formula(f"=SUM(C2:C{md_end})"),
                Formula(f"=SUM(D2:D{md_end})"),
                Formula(f"=SUM(E2:E{md_end})"),
                Formula(f"=SUM(F2:F{md_end})"),
                Formula(f"=SUM(G2:G{md_end})"),
                Formula(f"=SUM(H2:H{md_end})"),
                Formula(f"=SUM(I2:I{md_end})"),
                "",
                "",
                "",
            ]
        )

    # Tab 3: Cash & Bank Consolidated
    cb_header = [
        "Company Name",
        "Account Name",
        "Group",
        "Opening Balance",
        "Total Inflow (+Dr)",
        "Total Outflow (-Cr)",
        "Closing Balance",
        "Status",
    ]
    cb_rows: list[list[Any]] = [cb_header]
    for snap in sorted(snapshots, key=lambda s: s.company.name.lower()):
        for acct in snap.cash_bank_accounts:
            cb_rows.append(
                [
                    snap.company.name,
                    acct.account_name,
                    acct.group_name,
                    acct.opening_balance,
                    acct.total_inflow,
                    acct.total_outflow,
                    acct.closing_balance,
                    "AVAILABLE" if acct.closing_balance >= ZERO else "OVERDRAWN",
                ]
            )
    cb_end = len(cb_rows)
    if len(cb_rows) > 1:
        cb_rows.append(
            [
                f"GRAND TOTAL ({len(cb_rows) - 1} Accounts)",
                "",
                "",
                Formula(f"=SUM(D2:D{cb_end})"),
                Formula(f"=SUM(E2:E{cb_end})"),
                Formula(f"=SUM(F2:F{cb_end})"),
                Formula(f"=SUM(G2:G{cb_end})"),
                "",
            ]
        )

    return [
        TabPayload(
            title="Consolidated Overview",
            rows=overview_rows,
            col_count=13,
            min_row_count=max(15, len(overview_rows) + 5),
            frozen_rows=1,
            meta={
                "kind": "master_overview",
                "data_end_row": max(2, ov_end),
                "total_row": len(overview_rows) if snapshots else None,
            },
        ),
        TabPayload(
            title="All Debtors Snapshot",
            rows=debtor_rows,
            col_count=12,
            min_row_count=max(20, len(debtor_rows) + 5),
            frozen_rows=1,
            meta={
                "kind": "master_debtors",
                "data_end_row": max(2, md_end),
                "total_row": len(debtor_rows) if all_debtors else None,
            },
        ),
        TabPayload(
            title="Cash & Bank Consolidated",
            rows=cb_rows,
            col_count=8,
            min_row_count=max(15, len(cb_rows) + 5),
            frozen_rows=1,
            meta={
                "kind": "master_cash_bank",
                "data_end_row": max(2, cb_end),
                "total_row": len(cb_rows) if len(cb_rows) > 1 else None,
            },
        ),
    ]
