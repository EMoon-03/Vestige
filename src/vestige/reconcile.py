"""Load the extracts into PostgreSQL and reconcile them.

The matching itself is in reconcile.sql.
"""

from __future__ import annotations

from dataclasses import dataclass
from importlib.resources import files
from pathlib import Path

import psycopg

TABLES = ("employees", "applications", "accounts")  # in the order they depend on each other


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


def _sql(name: str) -> str:
    return (files("vestige") / name).read_text("utf-8")


def run(directory: Path, dsn: str) -> dict[str, int]:
    """Replace the stored data and results. Returns how many results of each kind there are.

    Everything happens in one transaction: if a file is bad, the previous report stays.
    """
    with psycopg.connect(dsn) as connection, connection.cursor() as cursor:
        cursor.execute(_sql("schema.sql"))
        cursor.execute("TRUNCATE recon.employees, recon.applications, recon.accounts")
        cursor.execute("TRUNCATE recon.results RESTART IDENTITY")
        for table in TABLES:
            # HEADER MATCH stops the load if the columns are not the ones we expect.
            with cursor.copy(
                f"COPY recon.{table} FROM STDIN WITH (FORMAT csv, HEADER MATCH)"
            ) as copy:
                copy.write((directory / f"{table}.csv").read_bytes())
        cursor.execute(_sql("reconcile.sql"))
        cursor.execute("SELECT issue, count(*) FROM recon.results GROUP BY issue")
        return dict(cursor.fetchall())
