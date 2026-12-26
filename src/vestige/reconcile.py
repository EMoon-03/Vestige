"""Load the extracts into PostgreSQL and reconcile them.

The matching itself is in reconcile.sql. What changed since the last run is in track.sql.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from importlib.resources import files
from pathlib import Path

import psycopg

TABLES = ("employees", "applications", "accounts")  # in the order they depend on each other
MIN_SIZE = 0.9  # refuse a file with less than this share of the rows it had last time


@dataclass(frozen=True)
class Issue:
    title: str
    severity: str
    action: str


ISSUES = {
    "leaver": Issue("Former employee still has access", "High", "Disable the account today"),
    "orphan": Issue("Account belongs to nobody", "High", "Find the owner or disable it"),
    "wrong_department": Issue(
        "Access from another department", "Medium", "Ask the manager if it is still needed"
    ),
    "unused": Issue("Not used for 180 days or more", "Medium", "Remove it if nobody objects"),
    "missing": Issue("Needed account is missing", "Low", "Create the account"),
}


class BadExtract(Exception):
    """A file has the right format, but a report made from it would be wrong."""


def _sql(name: str) -> str:
    return (files("vestige") / name).read_text("utf-8")


def _count_rows(cursor: psycopg.Cursor) -> dict[str, int]:
    return {
        table: cursor.execute(f"SELECT count(*) FROM recon.{table}").fetchone()[0]
        for table in TABLES
    }


def _applications(cursor: psycopg.Cursor) -> set[str]:
    """The applications that have at least one account."""
    return {name for (name,) in cursor.execute("SELECT DISTINCT application FROM recon.accounts")}


def _last_date(cursor: psycopg.Cursor) -> date | None:
    return cursor.execute("SELECT max(extracted_on) FROM recon.accounts").fetchone()[0]


def _check(
    cursor: psycopg.Cursor,
    before: dict[str, int],
    used: set[str],
    last_date: date | None,
    allow_smaller: bool,
) -> None:
    """Stop if the new files look wrong. The last run had `before` rows in each table,
    accounts for the `used` applications, and was for `last_date`."""
    for table, rows in _count_rows(cursor).items():
        if rows == 0:
            raise BadExtract(f"{table}.csv has no rows")
        if rows < before[table] * MIN_SIZE and not allow_smaller:
            raise BadExtract(
                f"{table}.csv has {rows:,} rows, but had {before[table]:,} last time. "
                "If that is right, use --allow-smaller"
            )
    # A small application can go missing without making the whole file much smaller.
    if (lost := used - _applications(cursor)) and not allow_smaller:
        raise BadExtract(
            f"accounts.csv has no accounts for {', '.join(sorted(lost))}, but had some last time. "
            "If that is right, use --allow-smaller"
        )
    # Accounts are matched to cleaned ids, so an unclean id in HR would match nobody.
    cursor.execute(
        "SELECT count(*) FROM recon.employees WHERE employee_id <> upper(trim(employee_id))"
    )
    if unclean := cursor.fetchone()[0]:
        raise BadExtract(f"employees.csv has {unclean:,} ids with spaces or lowercase letters")
    # The latest date counts as today, so one wrong date would make every account look unused.
    cursor.execute("SELECT count(DISTINCT extracted_on) FROM recon.accounts")
    if (dates := cursor.fetchone()[0]) > 1:
        raise BadExtract(f"accounts.csv has {dates:,} different dates in extracted_on")
    # The history only moves forward: an older file would close problems before they were found.
    if last_date and (new_date := _last_date(cursor)) < last_date:
        raise BadExtract(f"accounts.csv is from {new_date}, but the last run was for {last_date}")


def run(directory: Path, dsn: str, allow_smaller: bool = False) -> dict[str, int]:
    """Replace the stored data and results, and update the history. Returns how many
    results of each kind there are.

    Everything happens in one transaction: if a file is bad or incomplete, the
    previous report stays.
    """
    with psycopg.connect(dsn) as connection, connection.cursor() as cursor:
        cursor.execute(_sql("schema.sql"))
        before, used, last_date = _count_rows(cursor), _applications(cursor), _last_date(cursor)
        cursor.execute("TRUNCATE recon.employees, recon.applications, recon.accounts")
        for table in TABLES:
            # HEADER MATCH stops the load if the columns are not the ones we expect.
            with cursor.copy(
                f"COPY recon.{table} FROM STDIN WITH (FORMAT csv, HEADER MATCH)"
            ) as copy:
                copy.write((directory / f"{table}.csv").read_bytes())
        _check(cursor, before, used, last_date, allow_smaller)
        cursor.execute(_sql("reconcile.sql"))
        cursor.execute(_sql("track.sql"))
        cursor.execute("SELECT issue, count(*) FROM recon.results GROUP BY issue")
        return dict(cursor.fetchall())
