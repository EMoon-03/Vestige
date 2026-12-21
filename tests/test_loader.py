"""Runs only when VESTIGE_TEST_DSN names a scratch database. It replaces that
database's iam and truth schemas."""

from __future__ import annotations

import os

import pytest

from vestige.connectors import CsvConnector
from vestige.generator import generate, write_csv
from vestige.loader import load

DSN = os.environ.get("VESTIGE_TEST_DSN")
pytestmark = pytest.mark.skipif(not DSN, reason="VESTIGE_TEST_DSN is not set")

ORPHANS = """
    SELECT a.account_id FROM iam.accounts a
    LEFT JOIN iam.employees e ON e.employee_id = a.employee_ref
    WHERE a.status = 'active' AND e.employee_id IS NULL
"""
DORMANT = """
    SELECT g.assignment_id FROM iam.assignments g CROSS JOIN iam.snapshot s
    WHERE coalesce(g.last_used_on, g.granted_on) <= s.as_of - 180
"""


def test_load_twice_then_query(tmp_path):
    import psycopg

    dataset = generate(employees=1000)
    write_csv(dataset, tmp_path)
    load(CsvConnector(tmp_path), DSN)
    counts = load(CsvConnector(tmp_path), DSN)  # a reload replaces, not appends

    with psycopg.connect(DSN) as connection:

        def ids(query: str) -> set[str]:
            return {row[0] for row in connection.execute(query)}

        for name, count in counts.items():
            assert connection.execute(f"SELECT count(*) FROM {name}").fetchone()[0] == count
        assert counts["iam.assignments"] == len(dataset.iam["assignments"])
        assert ids(ORPHANS) == ids(
            "SELECT object_id FROM truth.anomalies WHERE anomaly_type = 'orphan_account'"
        )
        assert ids(DORMANT) == ids(
            "SELECT object_id FROM truth.anomalies WHERE anomaly_type = 'dormant_access' "
            "UNION SELECT object_id FROM truth.exceptions WHERE exception_type = 'seasonal_access'"
        )
