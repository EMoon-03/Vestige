"""Labels must be complete, unambiguous, and impossible to guess from ids."""

from __future__ import annotations

from collections import Counter, defaultdict
from datetime import date

import pytest

from vestige.generator import generate
from vestige.generator.catalog import ANOMALY_TYPES, load_catalog
from vestige.policy import load_sod_rules

AS_OF = date(2026, 12, 1)


def labeled(rows, kind_column, *kinds):
    return {r["object_id"] for r in rows if r[kind_column] in kinds}


def test_same_seed_same_data_and_different_seed_different_data():
    first, second, other = (generate(employees=300, seed=s) for s in (1, 1, 2))
    assert (first.iam, first.truth) == (second.iam, second.truth)
    assert first.iam != other.iam


def test_employee_count_and_every_anomaly_type(dataset, data):
    assert len(data.employees) == 3000
    assert {r["anomaly_type"] for r in data.anomalies} == ANOMALY_TYPES
    assert {r["exception_type"] for r in data.exceptions} == {
        "project_loan", "approved_sod", "seasonal_access",
    }  # fmt: skip
    assert not dataset.shortfalls


def test_ids_are_unique_and_references_resolve(data):
    for table, key in (
        ("employees", "employee_id"),
        ("employees", "email"),
        ("accounts", "account_id"),
        ("assignments", "assignment_id"),
        ("entitlements", "entitlement_id"),
    ):
        values = [r[key] for r in getattr(data, table)]
        assert len(values) == len(set(values)), (table, key)
    accounts = {r["account_id"]: r for r in data.accounts}
    for row in data.assignments:
        account = accounts[row["account_id"]]
        assert row["entitlement_id"].split(":")[0] == account["application_id"]
        assert account["status"] == "active"
    objects = accounts.keys() | {r["assignment_id"] for r in data.assignments}
    assert {r["object_id"] for r in data.anomalies + data.exceptions} <= objects


def test_dates_are_consistent(data):
    accounts = {r["account_id"]: r for r in data.accounts}
    hired = {r["employee_id"]: r["hire_date"] for r in data.employees}
    for row in data.assignments:
        account = accounts[row["account_id"]]
        assert account["created_on"] <= row["granted_on"] <= AS_OF
        if account["employee_ref"] in hired and account["account_type"] == "human":
            assert row["granted_on"] >= hired[account["employee_ref"]]
        if row["last_used_on"] is None:
            assert row["uses_90d"] == 0
        else:
            assert row["granted_on"] <= row["last_used_on"] <= AS_OF
            assert (row["uses_90d"] > 0) == ((AS_OF - row["last_used_on"]).days < 90)


def test_accounts_without_an_active_employee_are_exactly_the_labeled_ones(data):
    status = {r["employee_id"]: r["status"] for r in data.employees}
    active = [a for a in data.accounts if a["status"] == "active"]
    orphans = {a["account_id"] for a in active if a["employee_ref"] not in status}
    leavers = {a["account_id"] for a in active if status.get(a["employee_ref"]) == "terminated"}
    assert orphans == labeled(data.anomalies, "anomaly_type", "orphan_account")
    assert leavers == labeled(data.anomalies, "anomaly_type", "leaver_account")


def test_dormant_rows_are_exactly_the_labeled_ones(data):
    dormant = {
        r["assignment_id"]
        for r in data.assignments
        if (AS_OF - (r["last_used_on"] or r["granted_on"])).days >= 180
    }
    assert dormant == labeled(data.anomalies, "anomaly_type", "dormant_access") | labeled(
        data.exceptions, "exception_type", "seasonal_access"
    )


def test_sod_conflicts_are_exactly_the_labeled_ones(data):
    people = {a["account_id"]: a for a in data.accounts if a["account_type"] == "human"}
    held = defaultdict(dict)
    for row in data.assignments:
        if account := people.get(row["account_id"]):
            owner = account["employee_ref"] or account["account_id"]
            held[owner][row["entitlement_id"]] = row["assignment_id"]
    found = {
        rows[side]
        for rows in held.values()
        for rule in load_sod_rules()
        if rule.left in rows and rule.right in rows
        for side in (rule.left, rule.right)
    }
    assert found == labeled(data.anomalies, "anomaly_type", "sod_conflict") | labeled(
        data.exceptions, "exception_type", "approved_sod"
    )


def test_access_from_outside_the_department_is_always_labeled(data):
    allowed = {d.name: d.entitlements for d in load_catalog().departments}
    employees = {e["employee_id"]: e for e in data.employees if e["status"] == "active"}
    people = {a["account_id"]: a for a in data.accounts if a["account_type"] == "human"}
    known = {r["object_id"] for r in data.anomalies + data.exceptions}
    for row in data.assignments:
        employee = employees.get(people.get(row["account_id"], {}).get("employee_ref"))
        if employee is None:
            continue
        own_team = f"SHARE:{employee['team'].lower().replace(' ', '-')}-"
        if row["entitlement_id"] not in allowed[employee["department"]] and not row[
            "entitlement_id"
        ].startswith(own_team):
            assert row["assignment_id"] in known


def test_one_case_per_person_except_seasonal_access(data):
    owner = {a["account_id"]: a["employee_ref"] or a["account_id"] for a in data.accounts}
    owner |= {r["assignment_id"]: owner[r["account_id"]] for r in data.assignments}
    cases = defaultdict(set)
    for row in data.anomalies + [
        r for r in data.exceptions if r["exception_type"] != "seasonal_access"
    ]:
        cases[owner[row["object_id"]]].add(row["case_id"])
    assert max(Counter({k: len(v) for k, v in cases.items()}).values()) == 1


def test_ids_do_not_reveal_labels(data):
    """Injected rows should be spread evenly over the id range."""
    for rows, key, kind in (
        (data.accounts, "account_id", "account"),
        (data.assignments, "assignment_id", "assignment"),
    ):
        order = {r[key]: n / len(rows) for n, r in enumerate(sorted(rows, key=lambda r: r[key]))}
        places = [order[r["object_id"]] for r in data.anomalies if r["object_type"] == kind]
        assert 0.35 < sum(places) / len(places) < 0.65


def test_held_out_flag_matches_the_catalog(dataset, data):
    assert dataset.held_out == {"grant_burst", "usage_spike"}
    for row in data.anomalies:
        assert row["held_out"] == str(row["anomaly_type"] in dataset.held_out).lower()


def test_too_few_employees_is_an_error():
    with pytest.raises(ValueError, match="at least"):
        generate(employees=10)
