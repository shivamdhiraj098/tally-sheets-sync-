"""Typed domain models for extracted TallyPrime accounting data."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal

ZERO = Decimal("0.00")


@dataclass(frozen=True)
class CompanyMetadata:
    """Row from Supabase `companies` table (used for fast change detection)."""

    id: int
    guid: str
    name: str
    formal_name: str
    books_from: date | None
    currency_symbol: str
    gstin: str
    state: str
    last_mst_alter_id: int
    last_vch_alter_id: int
    last_sync_at: datetime | None
    is_active: bool
    last_reconcile_at: datetime | None = None
    active_voucher_count: int = 0
    deleted_voucher_count: int = 0


@dataclass(frozen=True)
class LedgerSummary:
    """Consolidated metadata and balances for any Tally ledger."""

    ledger_id: int
    name: str
    parent_group_name: str
    primary_group: str
    top_group: str
    nature: str  # 'Assets' | 'Liabilities' | 'Income' | 'Expenses'
    is_revenue: bool
    affects_gross_profit: bool
    is_cash_or_bank: bool
    is_debtor: bool
    is_creditor: bool
    is_gst_ledger: bool
    # Tally signed opening balance (<0 Dr, >0 Cr)
    opening_signed: Decimal
    # Period totals from valid vouchers
    total_debit: Decimal
    total_credit: Decimal
    # Tally signed closing balance = opening_signed + SUM(amount)
    closing_signed: Decimal
    credit_period_days: int
    gstin: str
    phone: str
    state: str

    @property
    def opening_dr_minus_cr(self) -> Decimal:
        """Opening balance in +Dr / -Cr convention (positive = Dr/Receivable/Asset)."""
        return -self.opening_signed

    @property
    def closing_dr_minus_cr(self) -> Decimal:
        """Closing balance in +Dr / -Cr convention (positive = Dr/Receivable/Asset)."""
        return -self.closing_signed


@dataclass(frozen=True)
class DebtorRow:
    """Row for `Debtors (Receivables)` tab."""

    ledger_id: int
    party_name: str
    opening: Decimal  # +ve means they owed us at period start
    total_billed: Decimal  # +Dr
    total_received: Decimal  # -Cr (stored positive; Balance = Opening + Billed - Received)
    balance_left: Decimal  # -closing_signed
    age_0_30: Decimal
    age_31_60: Decimal
    age_61_90: Decimal
    age_90_plus: Decimal
    status: str  # 'PAID' | 'PENDING' | 'OVERDUE'
    phone: str
    gstin: str


@dataclass(frozen=True)
class CreditorRow:
    """Row for `Creditors (Payables)` tab."""

    ledger_id: int
    party_name: str
    opening: Decimal  # +ve means we owed them at period start
    total_purchased: Decimal  # +Cr
    total_paid: Decimal  # -Dr (stored positive; Balance = Opening + Purchased - Paid)
    balance_left: Decimal  # +closing_signed
    status: str  # 'PAID' | 'PENDING'


@dataclass(frozen=True)
class CashBankAccountSummary:
    """Top summary row per Cash / Bank / Bank OD account."""

    ledger_id: int
    account_name: str
    group_name: str
    opening_balance: Decimal  # +ve = funds available, -ve = OD drawn
    total_inflow: Decimal  # +Dr
    total_outflow: Decimal  # -Cr (stored positive)
    closing_balance: Decimal  # opening + inflow - outflow


@dataclass(frozen=True)
class CashBankEntry:
    """Chronological transaction row in `Cash & Bank Book`."""

    voucher_date: date
    voucher_number: str
    voucher_type: str
    account_name: str
    counterparty: str
    inflow: Decimal  # debit_amount (>= 0)
    outflow: Decimal  # credit_amount (>= 0)
    net_impact: Decimal  # inflow - outflow (+ve inflow, -ve outflow)
    running_balance: Decimal  # per-account live running balance
    narration: str


@dataclass(frozen=True)
class SalesPurchaseRow:
    """Invoice register row for `Sales & Purchase` tab."""

    voucher_date: date
    voucher_number: str
    voucher_type: str
    base_voucher_type: str
    party_name: str
    items_summary: str
    amount: Decimal
    narration: str


@dataclass(frozen=True)
class AllEntryRow:
    """Chronological ledger entry row for `All Entries` tab (powers `Party Ledger`)."""

    voucher_date: date
    voucher_number: str
    voucher_type: str
    party_name: str
    ledger_name: str
    group_name: str
    signed_impact: Decimal  # debit_amount - credit_amount = -tally_amount (+Dr / -Cr)
    debit_amount: Decimal
    credit_amount: Decimal
    items_summary: str
    narration: str


@dataclass(frozen=True)
class StatementLine:
    """Single grouped line item on Trading, P&L, or Balance Sheet."""

    label: str
    amount: Decimal


@dataclass(frozen=True)
class FinancialStatements:
    """Structured Trading A/c, P&L, and Balance Sheet matching Tally to ₹0.00."""

    # Trading Account
    opening_stock: Decimal
    closing_stock: Decimal
    sales_lines: tuple[StatementLine, ...]
    direct_income_lines: tuple[StatementLine, ...]
    purchase_lines: tuple[StatementLine, ...]
    direct_expense_lines: tuple[StatementLine, ...]
    total_sales: Decimal
    total_direct_incomes: Decimal
    total_purchases: Decimal
    total_direct_expenses: Decimal
    gross_profit: Decimal

    # Profit & Loss Account
    indirect_income_lines: tuple[StatementLine, ...]
    indirect_expense_lines: tuple[StatementLine, ...]
    total_indirect_incomes: Decimal
    total_indirect_expenses: Decimal
    net_profit: Decimal

    # Balance Sheet
    liability_lines: tuple[StatementLine, ...]
    asset_lines: tuple[StatementLine, ...]
    opening_balance_diff: Decimal  # Non-zero only if Tally opening trial balance itself was untallied
    total_liabilities: Decimal
    total_assets: Decimal
    is_tallied: bool
    tally_difference: Decimal


@dataclass(frozen=True)
class DashboardKPIs:
    """Headline executive metrics for `Dashboard` & Master Consolidated sheet."""

    company_name: str
    formal_name: str
    financial_year: str
    gstin: str
    state: str
    total_sales: Decimal
    total_purchases: Decimal
    gross_profit: Decimal
    net_profit: Decimal
    cash_and_bank_total: Decimal
    total_receivables: Decimal
    total_payables: Decimal
    overdue_90_plus: Decimal
    active_debtors_count: int
    overdue_debtors_count: int
    total_vouchers_count: int
    total_entries_count: int
    last_tally_sync_ist: str
    last_sheet_sync_ist: str


@dataclass(frozen=True)
class BillReceivableRow:
    """Single pending bill row in TallyPrime's `Bills Receivable` report."""

    bill_date: date
    ref_no: str
    pending_amount: Decimal
    due_date: date
    overdue_days: int


@dataclass(frozen=True)
class PartyBillsReceivable:
    """All pending receivable bills grouped under one party (matches Tally Bills Receivable)."""

    party_name: str
    group_name: str
    bills: tuple[BillReceivableRow, ...]
    total_pending: Decimal


@dataclass(frozen=True)
class CompanyAccountingSnapshot:
    """Complete extracted accounting data for one company ready for Google Sheets."""

    company: CompanyMetadata
    as_of_date: date
    financial_year: str
    kpis: DashboardKPIs
    ledgers: tuple[LedgerSummary, ...]
    debtors: tuple[DebtorRow, ...]
    creditors: tuple[CreditorRow, ...]
    cash_bank_accounts: tuple[CashBankAccountSummary, ...]
    cash_bank_entries: tuple[CashBankEntry, ...]
    sales_purchase: tuple[SalesPurchaseRow, ...]
    statements: FinancialStatements
    all_entries: tuple[AllEntryRow, ...] = field(default_factory=tuple)
    bills_receivable: tuple[PartyBillsReceivable, ...] = field(default_factory=tuple)
