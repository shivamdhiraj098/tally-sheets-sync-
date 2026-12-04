"""Configuration loading and validation for Tally -> Supabase -> Google Sheets sync."""

from __future__ import annotations

import base64
import json
import os
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

import yaml
from dotenv import load_dotenv


class ConfigError(ValueError):
    """Raised when configuration or credentials are missing or invalid."""


@dataclass(frozen=True)
class CompanySheetMapping:
    """Configuration for a single Tally company's Google Sheet."""

    company_name: str
    sheet_id: str
    enabled: bool = True
    fy_start: date | None = None
    fy_end: date | None = None


@dataclass(frozen=True)
class SyncSettings:
    """Runtime tuning options."""

    entries_chunk_size: int = 15000
    include_credit_debit_notes: bool = True
    party_ledger_min_rows: int = 200
    sync_interval_seconds: int = 300


@dataclass(frozen=True)
class AppConfig:
    """Complete validated application configuration."""

    database_url: str
    companies: tuple[CompanySheetMapping, ...]
    master_sheet_id: str | None = None
    state_file: Path = field(default_factory=lambda: Path(".sync_state.json"))
    service_account_info: dict[str, Any] | None = None
    service_account_file: Path | None = None
    settings: SyncSettings = field(default_factory=SyncSettings)

    def enabled_companies(self, only_company: str | None = None) -> list[CompanySheetMapping]:
        """Return enabled company mappings, optionally filtered by exact or case-insensitive name."""
        active = [c for c in self.companies if c.enabled]
        if not only_company:
            return active
        needle = only_company.strip().lower()
        matched = [c for c in active if c.company_name.strip().lower() == needle]
        if not matched:
            available = ", ".join(c.company_name for c in active) or "(none)"
            raise ConfigError(
                f"Company '{only_company}' not found in enabled sheets_config.yaml mappings. "
                f"Available: {available}"
            )
        return matched


def _parse_optional_date(raw: Any, field_name: str) -> date | None:
    if raw is None or raw == "":
        return None
    if isinstance(raw, date):
        return raw
    if isinstance(raw, str):
        try:
            return date.fromisoformat(raw.strip())
        except ValueError as exc:
            raise ConfigError(f"Invalid ISO date for {field_name}: '{raw}' (expected YYYY-MM-DD)") from exc
    raise ConfigError(f"Invalid type for {field_name}: {type(raw).__name__}")


def _validate_sheet_id(sheet_id: str, label: str) -> str:
    cleaned = sheet_id.strip()
    if not cleaned:
        raise ConfigError(f"Empty Google Sheet ID for {label}.")
    if "REPLACE_WITH" in cleaned or "YOUR_" in cleaned:
        raise ConfigError(
            f"Placeholder Google Sheet ID detected for {label}: '{cleaned}'. "
            "Replace it with a real Google Spreadsheet ID from its URL."
        )
    # Allow user to paste full Google Sheets URL and extract ID gracefully
    if "docs.google.com/spreadsheets/d/" in cleaned:
        after = cleaned.split("docs.google.com/spreadsheets/d/", 1)[1]
        cleaned = after.split("/", 1)[0].split("?", 1)[0].strip()
    return cleaned


def load_service_account_info(
    env: dict[str, str] | None = None,
    service_account_file_override: str | Path | None = None,
) -> tuple[dict[str, Any], Path | None]:
    """Load Google Service Account JSON from env (raw JSON or base64) or file path."""
    environ = env if env is not None else os.environ

    raw_json_env = (environ.get("GOOGLE_SERVICE_ACCOUNT_JSON") or "").strip()
    if raw_json_env:
        info = _decode_service_account_json(raw_json_env)
        _validate_service_account_dict(info, source="GOOGLE_SERVICE_ACCOUNT_JSON")
        return info, None

    file_path_str = (
        str(service_account_file_override)
        if service_account_file_override
        else (environ.get("GOOGLE_SERVICE_ACCOUNT_FILE") or "service_account.json").strip()
    )
    path = Path(file_path_str)
    if not path.is_file():
        raise ConfigError(
            f"Google Service Account file not found at '{path}'. "
            "Set GOOGLE_SERVICE_ACCOUNT_FILE or GOOGLE_SERVICE_ACCOUNT_JSON."
        )
    try:
        info = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ConfigError(f"Invalid JSON in service account file '{path}': {exc}") from exc

    _validate_service_account_dict(info, source=str(path))
    return info, path


def _decode_service_account_json(raw: str) -> dict[str, Any]:
    text = raw.strip()
    if text.startswith("{"):
        try:
            return json.loads(text)
        except json.JSONDecodeError as exc:
            raise ConfigError(f"Invalid JSON in GOOGLE_SERVICE_ACCOUNT_JSON: {exc}") from exc
    try:
        decoded = base64.b64decode(text).decode("utf-8")
        return json.loads(decoded)
    except Exception as exc:
        raise ConfigError(
            "GOOGLE_SERVICE_ACCOUNT_JSON must be valid JSON or base64-encoded JSON."
        ) from exc


def _validate_service_account_dict(info: Any, source: str) -> None:
    if not isinstance(info, dict):
        raise ConfigError(f"Service account credentials from {source} must be a JSON object.")
    required = ("type", "client_email", "private_key", "token_uri")
    missing = [k for k in required if not info.get(k)]
    if missing:
        raise ConfigError(
            f"Service account JSON ({source}) is missing required keys: {', '.join(missing)}"
        )
    if info.get("type") != "service_account":
        raise ConfigError(
            f"Expected 'type': 'service_account' in {source}, got '{info.get('type')}'."
        )


def parse_sheets_config_yaml(raw_yaml: str) -> tuple[list[CompanySheetMapping], str | None, SyncSettings]:
    """Parse YAML content defining company -> Google Sheet ID mappings."""
    try:
        data = yaml.safe_load(raw_yaml) or {}
    except yaml.YAMLError as exc:
        raise ConfigError(f"Failed to parse sheets_config YAML: {exc}") from exc

    if not isinstance(data, dict):
        raise ConfigError("sheets_config.yaml root must be a YAML mapping.")

    raw_master = (data.get("master_sheet_id") or "").strip() if isinstance(data.get("master_sheet_id"), str) else ""
    master_sheet_id = _validate_sheet_id(raw_master, "master_sheet_id") if raw_master else None

    raw_settings = data.get("settings") or {}
    if not isinstance(raw_settings, dict):
        raise ConfigError("sheets_config.yaml 'settings' must be a mapping.")

    settings = SyncSettings(
        entries_chunk_size=max(1000, int(raw_settings.get("entries_chunk_size", 15000))),
        include_credit_debit_notes=bool(raw_settings.get("include_credit_debit_notes", True)),
        party_ledger_min_rows=max(50, int(raw_settings.get("party_ledger_min_rows", 200))),
        sync_interval_seconds=max(30, int(raw_settings.get("sync_interval_seconds", 300))),
    )

    raw_companies = data.get("companies")
    if not isinstance(raw_companies, dict) or not raw_companies:
        raise ConfigError(
            "sheets_config.yaml must define a non-empty 'companies' mapping of company_name -> google_sheet_id."
        )

    mappings: list[CompanySheetMapping] = []
    for company_name, spec in raw_companies.items():
        name_str = str(company_name).strip()
        if not name_str:
            raise ConfigError("Company name in sheets_config.yaml cannot be blank.")
        if isinstance(spec, str):
            sheet_id = _validate_sheet_id(spec, f"company '{name_str}'")
            mappings.append(CompanySheetMapping(company_name=name_str, sheet_id=sheet_id))
        elif isinstance(spec, dict):
            enabled = bool(spec.get("enabled", True))
            raw_id = str(spec.get("sheet_id") or "").strip()
            sheet_id = _validate_sheet_id(raw_id, f"company '{name_str}'") if enabled else raw_id
            fy_start = _parse_optional_date(spec.get("fy_start"), f"{name_str}.fy_start")
            fy_end = _parse_optional_date(spec.get("fy_end"), f"{name_str}.fy_end")
            if fy_start and fy_end and fy_start > fy_end:
                raise ConfigError(f"fy_start ({fy_start}) cannot be after fy_end ({fy_end}) for '{name_str}'.")
            mappings.append(
                CompanySheetMapping(
                    company_name=name_str,
                    sheet_id=sheet_id,
                    enabled=enabled,
                    fy_start=fy_start,
                    fy_end=fy_end,
                )
            )
        else:
            raise ConfigError(
                f"Invalid config entry for company '{name_str}': expected sheet ID string or mapping."
            )

    return mappings, master_sheet_id, settings


def load_app_config(
    config_path: str | Path | None = None,
    state_file_override: str | Path | None = None,
    require_google_creds: bool = True,
    env_file: str | Path | None = None,
) -> AppConfig:
    """Load full application config from .env, environment variables, and sheets_config.yaml."""
    if env_file is not None:
        load_dotenv(dotenv_path=env_file, override=False)
    else:
        load_dotenv(override=False)

    database_url = (os.environ.get("DATABASE_URL") or "").strip()
    if not database_url:
        raise ConfigError("DATABASE_URL environment variable is required.")

    yaml_env = (os.environ.get("SHEETS_CONFIG_YAML") or "").strip()
    if yaml_env and config_path is None:
        raw_yaml = yaml_env
    else:
        resolved_cfg = Path(config_path or os.environ.get("SHEETS_CONFIG_PATH") or "sheets_config.yaml")
        if not resolved_cfg.is_file():
            raise ConfigError(
                f"Sheets config file not found at '{resolved_cfg}'. "
                "Copy sheets_config.example.yaml to sheets_config.yaml and add your Google Sheet IDs."
            )
        raw_yaml = resolved_cfg.read_text(encoding="utf-8")

    mappings, master_sheet_id, settings = parse_sheets_config_yaml(raw_yaml)

    env_interval = os.environ.get("SYNC_INTERVAL_SECONDS")
    if env_interval:
        settings = SyncSettings(
            entries_chunk_size=settings.entries_chunk_size,
            include_credit_debit_notes=settings.include_credit_debit_notes,
            party_ledger_min_rows=settings.party_ledger_min_rows,
            sync_interval_seconds=max(30, int(env_interval)),
        )

    state_file = Path(
        state_file_override or os.environ.get("STATE_FILE") or ".sync_state.json"
    )

    sa_info: dict[str, Any] | None = None
    sa_file: Path | None = None
    if require_google_creds:
        sa_info, sa_file = load_service_account_info()

    return AppConfig(
        database_url=database_url,
        companies=tuple(mappings),
        master_sheet_id=master_sheet_id,
        state_file=state_file,
        service_account_info=sa_info,
        service_account_file=sa_file,
        settings=settings,
    )
