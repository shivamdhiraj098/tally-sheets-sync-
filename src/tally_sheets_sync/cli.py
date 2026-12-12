"""Command-line interface for TallyPrime (Supabase) -> Google Sheets read-only sync."""

from __future__ import annotations

import argparse
import logging
import os
import sys
from datetime import datetime
from typing import Sequence

from .config import ConfigError, load_app_config
from .db import create_readonly_engine
from .extractor import IST
from .health import HealthStatus, start_health_server
from .orchestrator import SyncOrchestrator, SyncRunReport, VerifyReport
from .sheets_writer import GoogleSheetsWriter, create_gspread_client
from .state_store import SyncStateStore


class _ISTFormatter(logging.Formatter):
    def formatTime(self, record: logging.LogRecord, datefmt: str | None = None) -> str:
        dt = datetime.fromtimestamp(record.created, tz=IST)
        return dt.strftime(datefmt or "%Y-%m-%d %H:%M:%S IST")


def configure_logging(level_name: str = "INFO") -> None:
    level = getattr(logging, level_name.upper(), logging.INFO)
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(_ISTFormatter("%(asctime)s | %(levelname)-7s | %(name)s | %(message)s"))
    root = logging.getLogger()
    root.handlers.clear()
    root.setLevel(level)
    root.addHandler(handler)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="tally-sheets-sync",
        description=(
            "Strictly READ-ONLY sync from existing Supabase PostgreSQL (TallyPrime data) "
            "into executive auto-formatted Google Sheets ($0/month)."
        ),
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--once",
        action="store_true",
        help="Run a single sync pass (with smart change detection) and exit (default).",
    )
    mode.add_argument(
        "--loop",
        action="store_true",
        help="Run continuously on a polling interval (default 300s).",
    )
    mode.add_argument(
        "--verify-only",
        action="store_true",
        help="Pre-flight check: verify Supabase read-only connectivity & Google Sheet write permissions without modifying data.",
    )
    parser.add_argument(
        "--interval",
        type=int,
        default=None,
        help="Polling interval in seconds for --loop mode (default: SYNC_INTERVAL_SECONDS or 300).",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Force full Google Sheets refresh even if alter IDs have not changed.",
    )
    parser.add_argument(
        "--company",
        type=str,
        default=None,
        help="Sync or verify only one specific company name from sheets_config.yaml.",
    )
    parser.add_argument(
        "--config",
        type=str,
        default=None,
        help="Path to sheets_config.yaml (default: SHEETS_CONFIG_PATH or ./sheets_config.yaml).",
    )
    parser.add_argument(
        "--state-file",
        type=str,
        default=None,
        help="Path to local change-detection checkpoint JSON (default: .sync_state.json).",
    )
    parser.add_argument(
        "--log-level",
        type=str,
        default=os.environ.get("LOG_LEVEL", "INFO"),
        choices=["DEBUG", "INFO", "WARNING", "ERROR"],
        help="Logging verbosity (default: INFO).",
    )
    parser.add_argument(
        "--health-port",
        type=int,
        default=None,
        help="Optional HTTP /health port for cloud platforms like Render (auto-reads $PORT in --loop mode).",
    )
    return parser


def _print_verify_report(report: VerifyReport) -> None:
    print("\n================ PRE-FLIGHT VERIFICATION REPORT ================")
    print(f"Supabase PostgreSQL (READ-ONLY): {'OK' if report.db_ok else 'FAILED'} ({report.db_dialect})")
    if report.table_counts:
        print("\nSupabase Table Row Counts:")
        for tbl, cnt in report.table_counts.items():
            print(f"  - {tbl:28s}: {cnt:,}")
    if report.db_companies:
        print(f"\nCompanies found in Supabase ({len(report.db_companies)}):")
        for c in report.db_companies:
            print(
                f"  - {c['name']} | active={c['is_active']} | "
                f"mst_alter={c['last_mst_alter_id']} | vch_alter={c['last_vch_alter_id']}"
            )

    print("\nGoogle Sheets Write Permission Checks (non-destructive):")
    for chk in report.company_checks:
        status = "OK" if (chk["found_in_db"] and chk["writable"]) else "FAILED"
        print(
            f"  - [{status}] {chk['company_name']} -> {chk['sheet_id']} "
            f"(title='{chk['sheet_title']}', in_db={chk['found_in_db']}, writable={chk['writable']})"
        )
        if chk["error"]:
            print(f"      Error: {chk['error']}")

    if report.master_check is not None:
        m = report.master_check
        m_status = "OK" if m["writable"] else "FAILED"
        print(
            f"  - [{m_status}] MASTER CONSOLIDATED -> {m['sheet_id']} "
            f"(title='{m['sheet_title']}', writable={m['writable']})"
        )
        if m["error"]:
            print(f"      Error: {m['error']}")

    print("================================================================")
    if report.ok:
        print("RESULT: ALL CHECKS PASSED — Ready to sync!")
    else:
        print(f"RESULT: FAILED ({len(report.errors)} issue(s))")
    print()


def _print_sync_report(report: SyncRunReport) -> None:
    print(f"\nSync completed ({report.started_at_ist} -> {report.finished_at_ist}):")
    for r in report.results:
        print(
            f"  - [{r.status:13s}] {r.company_name} | mst={r.last_mst_alter_id} "
            f"vch={r.last_vch_alter_id} | api_calls={r.api_calls} | {r.message}"
        )
    if report.master_status != "DISABLED":
        print(
            f"  - [{report.master_status:13s}] MASTER CONSOLIDATED | "
            f"api_calls={report.master_api_calls} | {report.master_message}"
        )
    print(f"Total Google Sheets API calls this run: {report.total_api_calls}\n")


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    configure_logging(args.log_level)

    try:
        config = load_app_config(
            config_path=args.config,
            state_file_override=args.state_file,
            require_google_creds=True,
        )
    except ConfigError as exc:
        logging.error("Configuration error: %s", exc)
        return 2

    engine = create_readonly_engine(config.database_url)
    try:
        client = create_gspread_client(config.service_account_info or {})
        writer = GoogleSheetsWriter(
            client,
            entries_chunk_size=config.settings.entries_chunk_size,
            party_ledger_min_rows=config.settings.party_ledger_min_rows,
            service_account_email=(config.service_account_info or {}).get("client_email"),
        )
        state_store = SyncStateStore(config.state_file)
        orchestrator = SyncOrchestrator(
            engine=engine,
            writer=writer,
            state_store=state_store,
            config=config,
        )

        if args.verify_only:
            v_report = orchestrator.run_verify_only(only_company=args.company)
            _print_verify_report(v_report)
            return 0 if v_report.ok else 1

        if args.loop:
            interval = args.interval or config.settings.sync_interval_seconds
            port_env = (os.environ.get("PORT") or "").strip()
            health_port = args.health_port if args.health_port is not None else (int(port_env) if port_env else None)
            health_status: HealthStatus | None = None
            health_server = None
            if health_port:
                health_status = HealthStatus(interval_seconds=interval)
                health_server = start_health_server(health_port, health_status)
            try:
                orchestrator.run_loop(
                    interval_seconds=interval,
                    force_first=args.force,
                    only_company=args.company,
                    health_status=health_status,
                )
            finally:
                if health_server is not None:
                    health_server.shutdown()
                    health_server.server_close()
            return 0

        # Default: --once
        report = orchestrator.run_once(
            force=args.force,
            only_company=args.company,
        )
        _print_sync_report(report)
        return 1 if report.has_errors else 0
    finally:
        engine.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
