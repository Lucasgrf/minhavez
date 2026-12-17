"""Offline schema-invariant tests validating PostgreSQL best practices and zero PII."""

from __future__ import annotations

import pytest
from sqlalchemy import DateTime, String, Text

from minhavez.adapters.db import Base, normalize_database_url


def test_normalize_database_url_rewrites_postgres_schemes_to_psycopg3() -> None:
    with pytest.raises(ValueError, match="non-empty"):
        normalize_database_url("   ")

    assert (
        normalize_database_url("postgres://u:p@host:5432/db")
        == "postgresql+psycopg://u:p@host:5432/db"
    )
    assert (
        normalize_database_url("postgresql://u:p@host:5432/db")
        == "postgresql+psycopg://u:p@host:5432/db"
    )
    assert (
        normalize_database_url("postgresql+psycopg://u:p@host:5432/db")
        == "postgresql+psycopg://u:p@host:5432/db"
    )


def test_sqlalchemy_schema_enforces_postgres_types_fk_indexes_and_zero_pii() -> None:
    expected_tables = {
        "sources",
        "editions",
        "acts",
        "extractions",
        "users",
        "reviews",
        "contests",
        "tracks",
        "queue_entries",
        "outbox_events",
        "subscriptions",
        "notifications",
        "pipeline_runs",
        "magic_link_tokens",
    }
    assert set(Base.metadata.tables.keys()) == expected_tables

    for table_name, table in Base.metadata.tables.items():
        # 1. No VARCHAR(n)/CHAR(n) and no naive TIMESTAMP without time zone
        for col in table.columns:
            if isinstance(col.type, String) and not isinstance(col.type, Text):
                raise AssertionError(f"{table_name}.{col.name} must use Text, not VARCHAR/CHAR.")
            if isinstance(col.type, DateTime) and not col.type.timezone:
                raise AssertionError(
                    f"{table_name}.{col.name} must use TIMESTAMPTZ (timezone=True)."
                )

        # 2. Every FK column must appear as leftmost column in at least one explicit index
        indexed_leading_cols: set[str] = set()
        for idx in table.indexes:
            cols = [expr.name for expr in idx.expressions if hasattr(expr, "name")]
            if cols:
                indexed_leading_cols.add(cols[0])
        for fk in table.foreign_keys:
            assert fk.parent.name in indexed_leading_cols, (
                f"Missing leftmost index on FK column {table_name}.{fk.parent.name}"
            )

    # 3. Zero candidate names or emails in public/queue/outbox/telemetry tables
    pii_forbidden_tables = ("contests", "tracks", "queue_entries", "outbox_events", "pipeline_runs")
    forbidden_cols = {"email", "nome", "candidate_name", "full_name", "cpf"}
    for tname in pii_forbidden_tables:
        col_names = set(Base.metadata.tables[tname].columns.keys())
        assert not (col_names & forbidden_cols), (
            f"Forbidden PII columns {col_names & forbidden_cols} in {tname}"
        )
