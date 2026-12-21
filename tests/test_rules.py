"""Runs only when VESTIGE_TEST_DSN names a scratch database. It replaces that
database's iam and truth schemas."""

from __future__ import annotations

import csv
import os

import pytest

from vestige.cli import main
from vestige.connectors import CsvConnector
from vestige.database import connect
from vestige.generator import generate, write_csv
from vestige.loader import load
from vestige.policy import load_access_policy, load_sod_rules
from vestige.rules import run_checks

DSN = os.environ.get("VESTIGE_TEST_DSN")
pytestmark = pytest.mark.skipif(not DSN, reason="VESTIGE_TEST_DSN is not set")


class Rows:
    """A connector over rows written in the test. Tables left out are empty."""

    def __init__(self, **tables):
        self.tables = tables

    def rows(self, table):
        return iter(self.tables.get(table, []))


def small_company() -> Rows:
    """As of 2026-12-01, 180 days ago is 2026-06-04."""
    human, service = "human", "service"
    return Rows(
        snapshot=[("2026-12-01",)],
        employees=[
            ("E1", "Ann Lee", "a@example.com", "IT", "T", "X", None, "active", "2020-01-01", None),
            ("E2", "Bo Ray", "b@example.com", "IT", "T", "X", "E1", "terminated", "2020-01-01",
             "2026-11-01"),
        ],
        applications=[("ERP", "Finance", "critical"), ("ITSM", "Tickets", "high"),
                      ("CICD", "Builds", "high")],
        entitlements=[
            ("ERP:view", "ERP", "view", "false"),
            ("ERP:payment_create", "ERP", "payment_create", "true"),
            ("ERP:payment_approve", "ERP", "payment_approve", "true"),
            ("ITSM:change_approve", "ITSM", "change_approve", "true"),
            ("CICD:prod_deploy", "CICD", "prod_deploy", "true"),
        ],
        accounts=[
            ("A1", "ITSM", "alee", "E1", human, "active", "2020-01-01"),
            ("A2", "CICD", "alee", "E1", human, "active", "2020-01-01"),
            ("A3", "ERP", "bray", "E2", human, "active", "2020-01-01"),
            ("A4", "ITSM", "bray", "E2", human, "disabled", "2020-01-01"),
            ("A5", "ERP", "ghost", "E9", human, "active", "2020-01-01"),
            ("A6", "ERP", "nobody", None, human, "active", "2020-01-01"),
            ("A7", "ERP", "old", None, human, "disabled", "2020-01-01"),
            ("A8", "ERP", "svc", "E1", service, "active", "2020-01-01"),
        ],
        assignments=[
            # One person, two accounts: a conflict.
            ("G1", "A1", "ITSM:change_approve", "2020-01-01", "2026-12-01", "5"),
            ("G2", "A2", "CICD:prod_deploy", "2020-01-01", "2026-12-01", "5"),
            ("G3", "A3", "ERP:view", "2020-01-01", "2026-06-04", "0"),  # 180 days: dormant
            ("G4", "A5", "ERP:view", "2020-01-01", "2026-06-05", "0"),  # 179 days: not
            ("G5", "A6", "ERP:view", "2026-06-04", None, "0"),  # never used, 180 days
            ("G6", "A7", "ERP:view", "2020-01-01", None, "0"),  # disabled account
            # Service accounts are outside the separation-of-duties policy.
            ("G7", "A8", "ERP:payment_create", "2020-01-01", "2026-12-01", "5"),
            ("G8", "A8", "ERP:payment_approve", "2020-01-01", "2026-12-01", "5"),
        ],
    )  # fmt: skip


def check(connection):
    return run_checks(connection, load_access_policy(), load_sod_rules())


def test_each_rule_on_a_small_company():
    load(small_company(), DSN)
    with connect(DSN) as connection:
        findings = check(connection)
    assert [(f.rule_id, f.object_id) for f in findings] == [
        ("REC-002", "A3"),
        ("REC-001", "A5"),
        ("REC-001", "A6"),
        ("SOD-005", "G1"),
        ("SOD-005", "G2"),
        ("USE-001", "G3"),
        ("USE-001", "G5"),
    ]
    reasons = {f.object_id: f.reason for f in findings}
    assert reasons == {
        "A3": 'Finance account "bray" is still active, but Bo Ray left on 2026-11-01 '
        "(30 days ago).",
        "A5": 'Active Finance account "ghost" refers to employee E9, who is not in the HR records.',
        "A6": 'Active Finance account "nobody" is not linked to any employee.',
        "G1": 'The same person holds "change approve" in Tickets and "prod deploy" in Builds '
        "(approve a change and deploy it).",
        "G2": 'The same person holds "prod deploy" in Builds and "change approve" in Tickets '
        "(approve a change and deploy it).",
        "G3": '"view" in Finance was last used on 2026-06-04 (180 days ago).',
        "G5": '"view" in Finance was granted on 2026-06-04 (180 days ago) and never used.',
    }


def test_no_snapshot_is_an_error():
    load(Rows(), DSN)
    with connect(DSN) as connection, pytest.raises(ValueError, match="snapshot is empty"):
        check(connection)


def test_findings_match_the_labels_and_do_not_need_them(tmp_path):
    write_csv(generate(employees=1000), tmp_path)
    load(CsvConnector(tmp_path), DSN)
    with connect(DSN) as connection:
        findings = check(connection)
        labels = {}
        for kind, object_id in connection.execute(
            "SELECT anomaly_type, object_id FROM truth.anomalies "
            "UNION ALL SELECT exception_type, object_id FROM truth.exceptions"
        ):
            labels.setdefault(kind, set()).add(object_id)

        # The checks must work where the labels do not exist. Undone afterwards.
        connection.execute("DROP SCHEMA truth CASCADE")
        assert check(connection) == findings
        connection.rollback()

    def flagged(prefix):
        return {f.object_id for f in findings if f.rule_id.startswith(prefix)}

    # The exceptions flagged here are known false positives of the rules.
    assert flagged("REC-001") == labels["orphan_account"]
    assert flagged("REC-002") == labels["leaver_account"]
    assert flagged("USE-001") == labels["dormant_access"] | labels["seasonal_access"]
    assert flagged("SOD-") == labels["sod_conflict"] | labels["approved_sod"]


def test_check_command_writes_findings(tmp_path, capsys):
    load(small_company(), DSN)
    out = tmp_path / "new" / "findings.csv"
    main(["check", "--dsn", DSN, "--out", str(out)])
    assert "7 findings" in capsys.readouterr().out
    with out.open(newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    assert len(rows) == 7
    assert rows[0]["rule_id"] == "REC-002"
