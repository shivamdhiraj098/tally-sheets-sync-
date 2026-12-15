"""Read-only Supabase PostgreSQL connection layer with PgBouncer compatibility.

Safety guarantees:
1. Converts postgres:// and postgresql:// -> postgresql+psycopg:// (psycopg v3).
2. Strips ?pgbouncer=true and enforces sslmode=require for PostgreSQL URLs.
3. Passes prepare_threshold=None to psycopg3 for PgBouncer transaction-pooling safety.
4. Enforces strict READ-ONLY access at BOTH the SQLAlchemy event level (blocking any
   non-SELECT/DML/DDL statement before execution) AND PostgreSQL transaction level
   (SET TRANSACTION READ ONLY + rollback-only context manager).
"""

from __future__ import annotations

import re
from contextlib import contextmanager
from typing import Iterator
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from sqlalchemy import Engine, create_engine, event, text
from sqlalchemy.engine import Connection
from sqlalchemy.pool import NullPool

REQUIRED_TABLES: tuple[str, ...] = (
    "companies",
    "account_groups",
    "ledgers",
    "vouchers",
    "voucher_ledger_entries",
    "bill_allocations",
    "stock_items",
    "stock_snapshots",
    "voucher_inventory_entries",
)

_ALLOWED_LEADING_KEYWORDS = frozenset({"SELECT", "WITH", "EXPLAIN", "SHOW", "PRAGMA", "SET"})
_FORBIDDEN_KEYWORDS = frozenset(
    {
        "INSERT",
        "UPDATE",
        "DELETE",
        "DROP",
        "ALTER",
        "CREATE",
        "TRUNCATE",
        "GRANT",
        "REVOKE",
        "MERGE",
        "COPY",
        "CALL",
        "DO",
        "VACUUM",
        "REINDEX",
        "CLUSTER",
        "LOCK",
        "COMMENT",
        "REFRESH",
    }
)
_ALLOWED_SET_PATTERN = re.compile(
    r"^SET\s+(?:LOCAL\s+)?(?:TRANSACTION\s+READ\s+ONLY|SESSION\s+CHARACTERISTICS\s+AS\s+TRANSACTION\s+READ\s+ONLY)\s*;?$",
    re.IGNORECASE,
)


class ReadOnlyViolationError(RuntimeError):
    """Raised if any code attempts to execute a write/DDL statement against Supabase."""


def normalize_supabase_url(raw_url: str) -> str:
    """Normalize a Supabase/PostgreSQL URL for SQLAlchemy 2 + psycopg3 + PgBouncer.

    - Converts postgres://, postgresql://, or postgresql+psycopg2:// -> postgresql+psycopg://
    - Removes any pgbouncer query parameter (e.g. ?pgbouncer=true)
    - Enforces sslmode=require (preserves stricter verify-ca / verify-full)
    - Leaves non-PostgreSQL URLs (e.g. sqlite:///:memory: used in unit tests) unchanged.
    """
    url = raw_url.strip()
    if not url:
        raise ValueError("Database URL cannot be empty.")

    lower = url.lower()
    is_postgres = (
        lower.startswith("postgres://")
        or lower.startswith("postgresql://")
        or lower.startswith("postgresql+psycopg://")
        or lower.startswith("postgresql+psycopg2://")
    )
    if not is_postgres:
        return url

    if lower.startswith("postgres://"):
        url = "postgresql+psycopg://" + url[len("postgres://") :]
    elif lower.startswith("postgresql://"):
        url = "postgresql+psycopg://" + url[len("postgresql://") :]
    elif lower.startswith("postgresql+psycopg2://"):
        url = "postgresql+psycopg://" + url[len("postgresql+psycopg2://") :]

    parts = urlsplit(url)
    query_items = parse_qsl(parts.query, keep_blank_values=True)

    filtered_items: list[tuple[str, str]] = []
    sslmode_val: str | None = None
    for key, val in query_items:
        key_lower = key.lower()
        if key_lower == "pgbouncer":
            continue
        if key_lower == "sslmode":
            sslmode_val = val.lower().strip()
            if sslmode_val in ("verify-ca", "verify-full", "require"):
                filtered_items.append(("sslmode", sslmode_val))
            continue
        filtered_items.append((key, val))

    if sslmode_val not in ("verify-ca", "verify-full", "require"):
        filtered_items.append(("sslmode", "require"))

    new_query = urlencode(filtered_items)
    return urlunsplit((parts.scheme, parts.netloc, parts.path, new_query, parts.fragment))


def _strip_sql_comments_and_strings(sql: str) -> str:
    """Remove SQL comments and replace string literals with empty placeholders for safe inspection."""
    # Remove /* ... */ block comments
    cleaned = re.sub(r"/\*.*?\*/", " ", sql, flags=re.DOTALL)
    # Remove -- single-line comments
    cleaned = re.sub(r"--[^\n]*", " ", cleaned)
    # Replace single-quoted string literals (including escaped '') so text like 'UPDATE' inside a filter is ignored
    cleaned = re.sub(r"'(?:''|[^'])*'", "''", cleaned)
    return cleaned.strip()


def validate_read_only_sql(statement: str) -> None:
    """Reject any SQL statement that is not strictly read-only."""
    sanitized = _strip_sql_comments_and_strings(statement)
    if not sanitized:
        return

    # Disallow stacked multi-statements (ignore optional trailing semicolon)
    body_without_trailing_semi = sanitized.rstrip().rstrip(";").strip()
    if ";" in body_without_trailing_semi:
        raise ReadOnlyViolationError(
            f"Multi-statement SQL is blocked in read-only mode: {statement[:120]}"
        )

    tokens = re.findall(r"\b[A-Za-z_]+\b", body_without_trailing_semi)
    if not tokens:
        return

    first = tokens[0].upper()
    if first not in _ALLOWED_LEADING_KEYWORDS:
        raise ReadOnlyViolationError(
            f"Blocked non-read-only SQL statement starting with '{first}': {statement[:120]}"
        )

    if first == "SET":
        if not _ALLOWED_SET_PATTERN.match(sanitized):
            raise ReadOnlyViolationError(
                f"Only 'SET TRANSACTION READ ONLY' is permitted in read-only mode: {statement[:120]}"
            )
        return

    # Catch write CTEs like WITH x AS (DELETE FROM ...) SELECT * FROM x
    upper_tokens = {t.upper() for t in tokens}
    forbidden_found = upper_tokens.intersection(_FORBIDDEN_KEYWORDS)
    if forbidden_found:
        raise ReadOnlyViolationError(
            f"Blocked forbidden SQL keyword(s) {sorted(forbidden_found)} in read-only mode: {statement[:120]}"
        )


def create_readonly_engine(database_url: str, *, connect_timeout: int = 15) -> Engine:
    """Create a strictly read-only SQLAlchemy Engine configured for Supabase PgBouncer."""
    normalized = normalize_supabase_url(database_url)
    is_postgres = normalized.lower().startswith("postgresql+psycopg://")

    if is_postgres:
        engine = create_engine(
            normalized,
            poolclass=NullPool,
            connect_args={
                "prepare_threshold": None,
                "connect_timeout": connect_timeout,
                "keepalives": 1,
                "keepalives_idle": 30,
                "keepalives_interval": 10,
                "keepalives_count": 3,
            },
            future=True,
        )
    else:
        # Primarily for local SQLite unit tests
        engine = create_engine(normalized, future=True)

    @event.listens_for(engine, "before_cursor_execute")
    def _enforce_readonly(conn, cursor, statement, parameters, context, executemany):
        validate_read_only_sql(statement)

    return engine


@contextmanager
def readonly_connection(engine: Engine) -> Iterator[Connection]:
    """Yield a read-only database connection that ALWAYS rolls back and never commits."""
    with engine.connect() as conn:
        if engine.dialect.name == "postgresql":
            conn.execute(text("SET TRANSACTION READ ONLY"))
        try:
            yield conn
        finally:
            if conn.in_transaction():
                conn.rollback()


def verify_readonly_database(engine: Engine) -> dict[str, object]:
    """Pre-flight verification: test SELECT access across all 9 required Supabase tables."""
    with readonly_connection(engine) as conn:
        # Confirm connectivity
        conn.execute(text("SELECT 1")).scalar_one()

        table_counts: dict[str, int] = {}
        for table in REQUIRED_TABLES:
            count = conn.execute(text(f"SELECT COUNT(*) FROM {table}")).scalar_one()
            table_counts[table] = int(count)

        companies = conn.execute(
            text(
                """
                SELECT id, name, formal_name, books_from, last_mst_alter_id,
                       last_vch_alter_id, last_sync_at, is_active
                FROM companies
                ORDER BY name
                """
            )
        ).mappings().all()

        return {
            "dialect": engine.dialect.name,
            "table_counts": table_counts,
            "companies": [dict(row) for row in companies],
        }
