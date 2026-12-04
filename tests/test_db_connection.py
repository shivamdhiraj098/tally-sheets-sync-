"""Tests for Supabase Pooler URL normalization, PgBouncer args, and strict READ-ONLY enforcement."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest
from sqlalchemy import text

from tally_sheets_sync.db import (
    ReadOnlyViolationError,
    create_readonly_engine,
    normalize_supabase_url,
    readonly_connection,
    validate_read_only_sql,
)


class TestSupabaseUrlNormalization:
    def test_converts_postgres_scheme_and_strips_pgbouncer(self):
        raw = "postgres://user:pass@aws-0-ap-south-1.pooler.supabase.com:6543/postgres?pgbouncer=true"
        out = normalize_supabase_url(raw)
        assert out.startswith("postgresql+psycopg://")
        assert "pgbouncer" not in out.lower()
        assert "sslmode=require" in out

    def test_converts_postgresql_scheme_and_preserves_other_params(self):
        raw = "postgresql://user:pass@db.supabase.co:5432/postgres?pgbouncer=true&application_name=tally"
        out = normalize_supabase_url(raw)
        assert out.startswith("postgresql+psycopg://")
        assert "pgbouncer" not in out.lower()
        assert "application_name=tally" in out
        assert "sslmode=require" in out

    def test_upgrades_weak_sslmode_to_require(self):
        raw = "postgresql://u:p@host:6543/postgres?sslmode=prefer&pgbouncer=true"
        out = normalize_supabase_url(raw)
        assert "sslmode=require" in out
        assert "sslmode=prefer" not in out

    def test_preserves_stricter_sslmode(self):
        raw = "postgresql://u:p@host:5432/postgres?sslmode=verify-full"
        out = normalize_supabase_url(raw)
        assert "sslmode=verify-full" in out
        assert "sslmode=require" not in out

    def test_passes_prepare_threshold_none_for_pgbouncer(self):
        with patch("tally_sheets_sync.db.create_engine") as mock_ce, patch(
            "tally_sheets_sync.db.event.listens_for"
        ):
            mock_ce.return_value = MagicMock()
            create_readonly_engine(
                "postgres://u:p@aws-0-ap-south-1.pooler.supabase.com:6543/postgres?pgbouncer=true"
            )
            assert mock_ce.called
            args, kwargs = mock_ce.call_args
            assert args[0].startswith("postgresql+psycopg://")
            assert "pgbouncer" not in args[0]
            assert "sslmode=require" in args[0]
            assert kwargs["connect_args"]["prepare_threshold"] is None


class TestReadOnlySqlGuard:
    @pytest.mark.parametrize(
        "sql",
        [
            "SELECT * FROM companies",
            "  -- comment\nSELECT id, name FROM ledgers WHERE narration = 'DELETE old record'",
            "WITH cte AS (SELECT id FROM vouchers) SELECT * FROM cte",
            "SET TRANSACTION READ ONLY",
            "SET LOCAL TRANSACTION READ ONLY;",
            "EXPLAIN SELECT 1",
        ],
    )
    def test_allows_readonly_queries(self, sql: str):
        validate_read_only_sql(sql)

    @pytest.mark.parametrize(
        "sql",
        [
            "INSERT INTO companies (name) VALUES ('hack')",
            "UPDATE vouchers SET is_deleted = TRUE WHERE id = 1",
            "DELETE FROM voucher_ledger_entries WHERE company_id = 1",
            "DROP TABLE companies",
            "ALTER TABLE ledgers ADD COLUMN x TEXT",
            "CREATE TABLE sneaky (id INT)",
            "TRUNCATE TABLE vouchers",
            "WITH del AS (DELETE FROM vouchers RETURNING *) SELECT * FROM del",
            "SELECT 1; DELETE FROM companies",
            "SET TRANSACTION READ WRITE",
        ],
    )
    def test_blocks_all_write_and_ddl_statements(self, sql: str):
        with pytest.raises(ReadOnlyViolationError):
            validate_read_only_sql(sql)

    def test_readonly_engine_blocks_write_execution_at_runtime(self, tally_db):
        _, ro_engine = tally_db
        with readonly_connection(ro_engine) as conn:
            assert conn.execute(text("SELECT COUNT(*) FROM companies")).scalar_one() == 0
            with pytest.raises(ReadOnlyViolationError):
                conn.execute(text("INSERT INTO companies (id, name) VALUES (1, 'Illegal Write')"))
            with pytest.raises(ReadOnlyViolationError):
                conn.execute(text("DELETE FROM companies"))
            with pytest.raises(ReadOnlyViolationError):
                conn.execute(text("UPDATE companies SET name = 'Mutated'"))
