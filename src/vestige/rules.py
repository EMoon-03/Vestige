"""Reconciliation and rule checks.

Each check is a query over the `iam` schema and returns findings. A finding
names one account or assignment and says in plain language why it was flagged.
Checks must never read the `truth` schema: it holds the answers.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import TYPE_CHECKING

from vestige.policy import SEVERITIES, AccessPolicy, AccessRule, DormantRule, SodRule
from vestige.wording import access_name

if TYPE_CHECKING:
    from psycopg import Connection


@dataclass(frozen=True)
class Finding:
    rule_id: str
    severity: str
    object_type: str  # "account" or "assignment"
    object_id: str
    reason: str


# LEFT JOIN keeps accounts that match no employee; WHERE then keeps only those.
ORPHAN_ACCOUNTS = """
    SELECT a.account_id, p.name, a.username, a.employee_ref
    FROM iam.accounts a
    JOIN iam.applications p USING (application_id)
    LEFT JOIN iam.employees e ON e.employee_id = a.employee_ref
    WHERE a.status = 'active' AND e.employee_id IS NULL
"""

FORMER_EMPLOYEES = """
    SELECT a.account_id, p.name, a.username, e.full_name, e.termination_date
    FROM iam.accounts a
    JOIN iam.applications p USING (application_id)
    JOIN iam.employees e ON e.employee_id = a.employee_ref
    WHERE a.status = 'active' AND e.status = 'terminated' AND e.termination_date <= %(as_of)s
"""

DORMANT_ACCESS = """
    SELECT g.assignment_id, g.entitlement_id, g.granted_on, g.last_used_on
    FROM iam.assignments g
    JOIN iam.accounts a USING (account_id)
    WHERE a.status = 'active'
      AND coalesce(g.last_used_on, g.granted_on) <= %(as_of)s::date - %(days)s::integer
"""

# Compares everything a person holds, across all of their accounts. An account
# without an employee reference is treated as a person of its own.
SOD_CONFLICTS = """
    WITH held AS (
        SELECT g.assignment_id, g.entitlement_id,
               coalesce(a.employee_ref, a.account_id) AS person
        FROM iam.assignments g
        JOIN iam.accounts a USING (account_id)
        WHERE a.status = 'active' AND a.account_type = 'human'
          AND g.entitlement_id IN (%(left)s, %(right)s)
    )
    SELECT h.assignment_id, h.entitlement_id
    FROM held h
    WHERE EXISTS (
        SELECT 1 FROM held other
        WHERE other.person = h.person AND other.entitlement_id <> h.entitlement_id
    )
"""


ACCESS_NAMES = """
    SELECT t.entitlement_id, t.name, p.name
    FROM iam.entitlements t JOIN iam.applications p USING (application_id)
"""


def orphan_accounts(connection: Connection, rule: AccessRule) -> list[Finding]:
    findings = []
    for account_id, app, username, employee in connection.execute(ORPHAN_ACCOUNTS):
        problem = (
            f"refers to employee {employee}, who is not in the HR records"
            if employee
            else "is not linked to any employee"
        )
        reason = f'Active {app} account "{username}" {problem}.'
        findings.append(Finding(rule.id, rule.severity, "account", account_id, reason))
    return findings


def former_employees(connection: Connection, rule: AccessRule, as_of: date) -> list[Finding]:
    findings = []
    rows = connection.execute(FORMER_EMPLOYEES, {"as_of": as_of})
    for account_id, app, username, name, left in rows:
        reason = (
            f'{app} account "{username}" is still active, but {name} left on {left} '
            f"({(as_of - left).days} days ago)."
        )
        findings.append(Finding(rule.id, rule.severity, "account", account_id, reason))
    return findings


def dormant_access(
    connection: Connection, rule: DormantRule, as_of: date, names: dict[str, str]
) -> list[Finding]:
    findings = []
    rows = connection.execute(DORMANT_ACCESS, {"as_of": as_of, "days": rule.days})
    for assignment_id, entitlement, granted, used in rows:
        idle = (as_of - (used or granted)).days
        reason = (
            f"{names[entitlement]} was last used on {used} ({idle} days ago)."
            if used
            else f"{names[entitlement]} was granted on {granted} ({idle} days ago) and never used."
        )
        findings.append(Finding(rule.id, rule.severity, "assignment", assignment_id, reason))
    return findings


def sod_conflicts(connection: Connection, rule: SodRule, names: dict[str, str]) -> list[Finding]:
    findings = []
    rows = connection.execute(SOD_CONFLICTS, {"left": rule.left, "right": rule.right})
    for assignment_id, entitlement in rows:
        other = rule.right if entitlement == rule.left else rule.left
        reason = (
            f"The same person holds {names[entitlement]} and {names[other]} ({rule.name.lower()})."
        )
        findings.append(Finding(rule.id, rule.severity, "assignment", assignment_id, reason))
    return findings


def run_checks(
    connection: Connection, policy: AccessPolicy, sod_rules: list[SodRule]
) -> list[Finding]:
    """Run every check. Findings come back most severe first, in a stable order."""
    snapshot = connection.execute("SELECT as_of FROM iam.snapshot").fetchone()
    if snapshot is None:
        raise ValueError("iam.snapshot is empty: load data before running the checks")
    as_of = snapshot[0]
    names = {
        entitlement_id: access_name(entitlement, application)
        for entitlement_id, entitlement, application in connection.execute(ACCESS_NAMES)
    }

    findings = [
        *orphan_accounts(connection, policy.orphan_account),
        *former_employees(connection, policy.former_employee, as_of),
        *dormant_access(connection, policy.dormant_access, as_of, names),
    ]
    for rule in sod_rules:
        findings += sod_conflicts(connection, rule, names)
    return sorted(findings, key=lambda f: (SEVERITIES.index(f.severity), f.rule_id, f.object_id))
