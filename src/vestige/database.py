"""PostgreSQL connection. psycopg is optional, so it is imported on first use."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from psycopg import Connection


def connect(dsn: str) -> Connection:
    try:
        import psycopg
    except ImportError as error:
        raise SystemExit('This needs psycopg: pip install -e ".[db]"') from error
    return psycopg.connect(dsn)
