"""Atomic local state checkpoint for smart change detection.

Persists `last_mst_alter_id` and `last_vch_alter_id` per company so unchanged
companies trigger ZERO Google Sheets API writes.
"""

from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .models import CompanyMetadata


@dataclass(frozen=True)
class CompanyCheckpoint:
    """Last successfully pushed alter IDs and deletion-reconcile markers for a company."""

    company_id: int
    guid: str
    last_mst_alter_id: int
    last_vch_alter_id: int
    sheet_id: str
    last_synced_at_ist: str = ""
    last_reconcile_at: str = ""
    active_voucher_count: int = -1
    deleted_voucher_count: int = -1


class SyncStateStore:
    """JSON-backed checkpoint store with atomic file replacement."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._data: dict[str, Any] = {"version": 1, "companies": {}, "master": {}}
        self.load()

    def load(self) -> None:
        if not self.path.is_file():
            self._data = {"version": 1, "companies": {}, "master": {}}
            return
        try:
            loaded = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                self._data = {
                    "version": int(loaded.get("version", 1)),
                    "companies": dict(loaded.get("companies") or {}),
                    "master": dict(loaded.get("master") or {}),
                }
        except (OSError, json.JSONDecodeError):
            # Corrupt state file safely falls back to clean full sync
            self._data = {"version": 1, "companies": {}, "master": {}}

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = self.path.with_suffix(self.path.suffix + ".tmp")
        payload = json.dumps(self._data, indent=2, sort_keys=True)
        tmp_path.write_text(payload, encoding="utf-8")
        os.replace(tmp_path, self.path)

    @staticmethod
    def _reconcile_str(company: CompanyMetadata) -> str:
        return company.last_reconcile_at.isoformat() if company.last_reconcile_at is not None else ""

    def get_company(self, company_name: str) -> CompanyCheckpoint | None:
        raw = self._data["companies"].get(company_name)
        if not isinstance(raw, dict):
            return None
        return CompanyCheckpoint(
            company_id=int(raw.get("company_id", 0)),
            guid=str(raw.get("guid", "")),
            last_mst_alter_id=int(raw.get("last_mst_alter_id", -1)),
            last_vch_alter_id=int(raw.get("last_vch_alter_id", -1)),
            sheet_id=str(raw.get("sheet_id", "")),
            last_synced_at_ist=str(raw.get("last_synced_at_ist", "")),
            last_reconcile_at=str(raw.get("last_reconcile_at", "")),
            active_voucher_count=int(raw.get("active_voucher_count", -1)),
            deleted_voucher_count=int(raw.get("deleted_voucher_count", -1)),
        )

    def has_company_changed(self, company: CompanyMetadata, sheet_id: str) -> bool:
        """Return True if alter IDs, reconcile timestamp, voucher counts, or sheet_id changed."""
        prev = self.get_company(company.name)
        if prev is None:
            return True
        if prev.sheet_id != sheet_id:
            return True
        if prev.company_id != company.id or (company.guid and prev.guid != company.guid):
            return True
        if prev.last_mst_alter_id != company.last_mst_alter_id:
            return True
        if prev.last_vch_alter_id != company.last_vch_alter_id:
            return True
        if prev.last_reconcile_at != self._reconcile_str(company):
            return True
        if prev.active_voucher_count != company.active_voucher_count:
            return True
        if prev.deleted_voucher_count != company.deleted_voucher_count:
            return True
        return False

    def mark_company_synced(
        self,
        company: CompanyMetadata,
        sheet_id: str,
        synced_at_ist: str,
    ) -> None:
        self._data["companies"][company.name] = {
            "company_id": company.id,
            "guid": company.guid,
            "last_mst_alter_id": company.last_mst_alter_id,
            "last_vch_alter_id": company.last_vch_alter_id,
            "last_reconcile_at": self._reconcile_str(company),
            "active_voucher_count": company.active_voucher_count,
            "deleted_voucher_count": company.deleted_voucher_count,
            "sheet_id": sheet_id,
            "last_synced_at_ist": synced_at_ist,
        }
        self.save()

    @staticmethod
    def compute_master_fingerprint(
        companies: list[CompanyMetadata],
        master_sheet_id: str,
    ) -> str:
        parts = [f"master:{master_sheet_id}"]
        for c in sorted(companies, key=lambda x: x.name):
            rec = c.last_reconcile_at.isoformat() if c.last_reconcile_at is not None else ""
            parts.append(
                f"{c.name}|{c.id}|{c.last_mst_alter_id}|{c.last_vch_alter_id}|"
                f"{rec}|{c.active_voucher_count}|{c.deleted_voucher_count}"
            )
        return hashlib.sha256(";".join(parts).encode("utf-8")).hexdigest()

    def has_master_changed(
        self,
        companies: list[CompanyMetadata],
        master_sheet_id: str,
    ) -> bool:
        fp = self.compute_master_fingerprint(companies, master_sheet_id)
        prev_fp = str((self._data.get("master") or {}).get("fingerprint") or "")
        return fp != prev_fp

    def mark_master_synced(
        self,
        companies: list[CompanyMetadata],
        master_sheet_id: str,
        synced_at_ist: str,
    ) -> None:
        self._data["master"] = {
            "sheet_id": master_sheet_id,
            "fingerprint": self.compute_master_fingerprint(companies, master_sheet_id),
            "last_synced_at_ist": synced_at_ist,
        }
        self.save()
