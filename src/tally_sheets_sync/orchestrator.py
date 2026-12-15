"""Multi-company sync orchestrator supporting --once, --loop, and --verify-only."""

from __future__ import annotations

import gc
import logging
import signal
import threading
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from sqlalchemy import Engine

from .config import AppConfig, CompanySheetMapping
from .db import verify_readonly_database
from .extractor import extract_company_snapshot, fetch_companies, format_ist, now_ist
from .health import HealthStatus
from .models import CompanyAccountingSnapshot, CompanyMetadata
from .sheets_writer import GoogleSheetsWriter, SheetSyncStats
from .state_store import SyncStateStore

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class CompanySyncResult:
    """Outcome of syncing a single company in a run."""

    company_name: str
    sheet_id: str
    status: str  # 'SYNCED' | 'SKIPPED' | 'MISSING_IN_DB' | 'ERROR'
    last_mst_alter_id: int = 0
    last_vch_alter_id: int = 0
    api_calls: int = 0
    rows_written: int = 0
    message: str = ""


@dataclass(frozen=True)
class SyncRunReport:
    """Summary of one complete sync cycle."""

    started_at_ist: str
    finished_at_ist: str
    results: tuple[CompanySyncResult, ...] = field(default_factory=tuple)
    master_status: str = "DISABLED"  # 'DISABLED' | 'SYNCED' | 'SKIPPED' | 'ERROR'
    master_api_calls: int = 0
    master_message: str = ""

    @property
    def has_errors(self) -> bool:
        return any(r.status == "ERROR" for r in self.results) or self.master_status == "ERROR"

    @property
    def total_api_calls(self) -> int:
        return sum(r.api_calls for r in self.results) + self.master_api_calls


@dataclass(frozen=True)
class VerifyReport:
    """Structured output of `--verify-only` pre-flight check."""

    db_ok: bool
    db_dialect: str
    table_counts: dict[str, int]
    db_companies: list[dict[str, Any]]
    company_checks: list[dict[str, Any]]
    master_check: dict[str, Any] | None
    errors: list[str]

    @property
    def ok(self) -> bool:
        return self.db_ok and not self.errors


class SyncOrchestrator:
    """Coordinates read-only Supabase extraction, change detection, and batched Sheet pushes."""

    def __init__(
        self,
        *,
        engine: Engine,
        writer: GoogleSheetsWriter,
        state_store: SyncStateStore,
        config: AppConfig,
    ) -> None:
        self.engine = engine
        self.writer = writer
        self.state_store = state_store
        self.config = config

    @staticmethod
    def _match_company(
        mapping: CompanySheetMapping,
        db_companies: list[CompanyMetadata],
    ) -> CompanyMetadata | None:
        # Exact match first
        for c in db_companies:
            if c.name == mapping.company_name:
                return c
        # Case-insensitive trimmed fallback
        needle = mapping.company_name.strip().lower()
        for c in db_companies:
            if c.name.strip().lower() == needle:
                return c
        return None

    def run_verify_only(self, *, only_company: str | None = None) -> VerifyReport:
        """Test Supabase read-only connectivity AND Google Sheet write permissions without modifying data."""
        errors: list[str] = []
        db_ok = False
        db_dialect = ""
        table_counts: dict[str, int] = {}
        db_companies: list[dict[str, Any]] = []

        try:
            db_info = verify_readonly_database(self.engine)
            db_ok = True
            db_dialect = str(db_info["dialect"])
            table_counts = dict(db_info["table_counts"])  # type: ignore[arg-type]
            db_companies = list(db_info["companies"])  # type: ignore[arg-type]
        except Exception as exc:
            errors.append(f"Supabase read-only DB check failed: {exc}")

        db_names_lower = {str(c.get("name") or "").strip().lower(): c for c in db_companies}
        company_checks: list[dict[str, Any]] = []

        for mapping in self.config.enabled_companies(only_company=only_company):
            matched_db = db_names_lower.get(mapping.company_name.strip().lower())
            entry: dict[str, Any] = {
                "company_name": mapping.company_name,
                "sheet_id": mapping.sheet_id,
                "found_in_db": matched_db is not None,
                "writable": False,
                "sheet_title": "",
                "error": "",
            }
            if db_ok and matched_db is None:
                msg = f"Company '{mapping.company_name}' not found in Supabase `companies` table."
                entry["error"] = msg
                errors.append(msg)

            try:
                access = self.writer.verify_sheet_access(mapping.sheet_id)
                entry["writable"] = bool(access["writable"])
                entry["sheet_title"] = str(access["title"])
                entry["existing_tabs"] = access["existing_tabs"]
            except Exception as exc:
                msg = f"Google Sheet permission check failed for '{mapping.company_name}' ({mapping.sheet_id}): {exc}"
                entry["error"] = msg
                errors.append(msg)

            company_checks.append(entry)

        master_check: dict[str, Any] | None = None
        if self.config.master_sheet_id and only_company is None:
            master_check = {
                "sheet_id": self.config.master_sheet_id,
                "writable": False,
                "sheet_title": "",
                "error": "",
            }
            try:
                access = self.writer.verify_sheet_access(self.config.master_sheet_id)
                master_check["writable"] = bool(access["writable"])
                master_check["sheet_title"] = str(access["title"])
                master_check["existing_tabs"] = access["existing_tabs"]
            except Exception as exc:
                msg = f"Master Consolidated Sheet check failed ({self.config.master_sheet_id}): {exc}"
                master_check["error"] = msg
                errors.append(msg)

        return VerifyReport(
            db_ok=db_ok,
            db_dialect=db_dialect,
            table_counts=table_counts,
            db_companies=db_companies,
            company_checks=company_checks,
            master_check=master_check,
            errors=errors,
        )

    def run_once(
        self,
        *,
        force: bool = False,
        only_company: str | None = None,
        as_of_date: date | None = None,
    ) -> SyncRunReport:
        """Execute a single sync pass with smart change detection."""
        started_ts = now_ist()
        started_ist = format_ist(started_ts)

        # Lightweight single query against `companies` first
        db_companies = fetch_companies(self.engine)
        mappings = self.config.enabled_companies(only_company=only_company)

        results: list[CompanySyncResult] = []
        extracted_snapshots: dict[str, CompanyAccountingSnapshot] = {}
        matched_pairs: list[tuple[CompanySheetMapping, CompanyMetadata]] = []

        for mapping in mappings:
            company = self._match_company(mapping, db_companies)
            if company is None:
                msg = f"Company '{mapping.company_name}' not found in Supabase `companies` table."
                logger.warning(msg)
                results.append(
                    CompanySyncResult(
                        company_name=mapping.company_name,
                        sheet_id=mapping.sheet_id,
                        status="MISSING_IN_DB",
                        message=msg,
                    )
                )
                continue

            if not company.is_active:
                logger.info("Skipping inactive company '%s' (is_active=FALSE).", company.name)
                results.append(
                    CompanySyncResult(
                        company_name=company.name,
                        sheet_id=mapping.sheet_id,
                        status="SKIPPED",
                        last_mst_alter_id=company.last_mst_alter_id,
                        last_vch_alter_id=company.last_vch_alter_id,
                        message="Company marked inactive in Supabase",
                    )
                )
                continue

            matched_pairs.append((mapping, company))

            # Smart change detection: zero Google Sheets writes when alter IDs haven't changed!
            if not force and not self.state_store.has_company_changed(company, mapping.sheet_id):
                logger.info(
                    "SKIP '%s' — unchanged (last_mst_alter_id=%d, last_vch_alter_id=%d). Zero Google Sheets calls.",
                    company.name,
                    company.last_mst_alter_id,
                    company.last_vch_alter_id,
                )
                results.append(
                    CompanySyncResult(
                        company_name=company.name,
                        sheet_id=mapping.sheet_id,
                        status="SKIPPED",
                        last_mst_alter_id=company.last_mst_alter_id,
                        last_vch_alter_id=company.last_vch_alter_id,
                        api_calls=0,
                        message="Unchanged since last sync",
                    )
                )
                continue

            try:
                sync_ts = now_ist()
                snapshot = extract_company_snapshot(
                    self.engine,
                    company,
                    as_of_date=as_of_date,
                    fy_start=mapping.fy_start,
                    fy_end=mapping.fy_end,
                    include_credit_debit_notes=self.config.settings.include_credit_debit_notes,
                    sync_timestamp=sync_ts,
                )
                stats: SheetSyncStats = self.writer.sync_company(mapping.sheet_id, snapshot)
                self.state_store.mark_company_synced(
                    company=company,
                    sheet_id=mapping.sheet_id,
                    synced_at_ist=format_ist(sync_ts),
                )
                extracted_snapshots[company.name] = snapshot
                results.append(
                    CompanySyncResult(
                        company_name=company.name,
                        sheet_id=mapping.sheet_id,
                        status="SYNCED",
                        last_mst_alter_id=company.last_mst_alter_id,
                        last_vch_alter_id=company.last_vch_alter_id,
                        api_calls=stats.api_calls,
                        rows_written=stats.total_rows_written,
                        message=f"Updated {stats.tabs_updated} tabs in {stats.api_calls} API calls",
                    )
                )
            except Exception as exc:
                logger.exception("Failed syncing company '%s': %s", company.name, exc)
                results.append(
                    CompanySyncResult(
                        company_name=company.name,
                        sheet_id=mapping.sheet_id,
                        status="ERROR",
                        last_mst_alter_id=company.last_mst_alter_id,
                        last_vch_alter_id=company.last_vch_alter_id,
                        message=str(exc),
                    )
                )

        # Optional Master Consolidated Google Sheet
        master_status = "DISABLED"
        master_api_calls = 0
        master_message = ""

        if self.config.master_sheet_id and only_company is None and matched_pairs:
            matched_companies = [c for _, c in matched_pairs]
            master_changed = force or self.state_store.has_master_changed(
                matched_companies, self.config.master_sheet_id
            )
            if not master_changed:
                master_status = "SKIPPED"
                master_message = "No company changed; skipped Master Consolidated Sheet"
                logger.info("SKIP Master Consolidated Sheet — no company changes detected.")
            else:
                try:
                    sync_ts = now_ist()
                    all_snaps: list[CompanyAccountingSnapshot] = []
                    for mapping, company in matched_pairs:
                        snap = extracted_snapshots.get(company.name)
                        if snap is None:
                            snap = extract_company_snapshot(
                                self.engine,
                                company,
                                as_of_date=as_of_date,
                                fy_start=mapping.fy_start,
                                fy_end=mapping.fy_end,
                                include_credit_debit_notes=self.config.settings.include_credit_debit_notes,
                                sync_timestamp=sync_ts,
                            )
                        all_snaps.append(snap)

                    m_stats = self.writer.sync_master(self.config.master_sheet_id, all_snaps)
                    self.state_store.mark_master_synced(
                        companies=matched_companies,
                        master_sheet_id=self.config.master_sheet_id,
                        synced_at_ist=format_ist(sync_ts),
                    )
                    master_status = "SYNCED"
                    master_api_calls = m_stats.api_calls
                    master_message = (
                        f"Updated Master Consolidated ({len(all_snaps)} companies, {m_stats.api_calls} API calls)"
                    )
                except Exception as exc:
                    logger.exception("Failed syncing Master Consolidated Sheet: %s", exc)
                    master_status = "ERROR"
                    master_message = str(exc)

        finished_ist = format_ist(now_ist())
        return SyncRunReport(
            started_at_ist=started_ist,
            finished_at_ist=finished_ist,
            results=tuple(results),
            master_status=master_status,
            master_api_calls=master_api_calls,
            master_message=master_message,
        )

    def run_loop(
        self,
        *,
        interval_seconds: int = 300,
        force_first: bool = False,
        only_company: str | None = None,
        health_status: HealthStatus | None = None,
    ) -> None:
        """Continuously poll Supabase and sync changed companies every `interval_seconds`."""
        stop_event = threading.Event()

        def _handle_stop(signum, frame):  # pragma: no cover - signal handler
            logger.info("Received signal %s; shutting down gracefully...", signum)
            stop_event.set()

        previous_sigint = signal.getsignal(signal.SIGINT)
        previous_sigterm = signal.getsignal(signal.SIGTERM)
        try:
            signal.signal(signal.SIGINT, _handle_stop)
            signal.signal(signal.SIGTERM, _handle_stop)
        except ValueError:
            # Signals can only be registered in the main thread
            pass

        logger.info(
            "Starting continuous sync loop (interval=%ds, read-only Supabase -> Google Sheets).",
            interval_seconds,
        )
        cycle = 0
        try:
            while not stop_event.is_set():
                cycle += 1
                try:
                    report = self.run_once(
                        force=(force_first and cycle == 1),
                        only_company=only_company,
                    )
                    synced = sum(1 for r in report.results if r.status == "SYNCED")
                    skipped = sum(1 for r in report.results if r.status == "SKIPPED")
                    errored = sum(1 for r in report.results if r.status == "ERROR")
                    logger.info(
                        "Cycle #%d complete: synced=%d, skipped=%d, errors=%d, master=%s, api_calls=%d",
                        cycle,
                        synced,
                        skipped,
                        errored,
                        report.master_status,
                        report.total_api_calls,
                    )
                    if health_status is not None:
                        health_status.update(
                            cycles=cycle,
                            last_cycle_ist=report.finished_at_ist,
                            synced=synced,
                            skipped=skipped,
                            errors=errored + (1 if report.master_status == "ERROR" else 0),
                        )
                    if synced > 0 or report.master_status == "SYNCED":
                        gc.collect()
                except Exception as exc:
                    logger.exception("Unhandled error in sync cycle #%d: %s", cycle, exc)
                    if health_status is not None:
                        health_status.update(
                            cycles=cycle,
                            last_cycle_ist=format_ist(now_ist()),
                            synced=0,
                            skipped=0,
                            errors=1,
                            error_message=str(exc),
                        )

                stop_event.wait(timeout=interval_seconds)
        finally:
            try:
                signal.signal(signal.SIGINT, previous_sigint)
                signal.signal(signal.SIGTERM, previous_sigterm)
            except ValueError:
                pass
            logger.info("Sync loop stopped cleanly.")
