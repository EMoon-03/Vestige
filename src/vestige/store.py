"""Save an analysis to the `review` schema."""

from __future__ import annotations

import json
from dataclasses import asdict
from importlib.resources import files
from typing import TYPE_CHECKING

from vestige.pipeline import Analysis, Policies

if TYPE_CHECKING:
    from psycopg import Connection

# Changes whenever the loaded people, accounts or access change.
FINGERPRINT = """
    SELECT md5(
        (SELECT coalesce(string_agg(e::text, '|' ORDER BY employee_id), '') FROM iam.employees e)
        || (SELECT coalesce(string_agg(a::text, '|' ORDER BY account_id), '') FROM iam.accounts a)
        || (SELECT coalesce(string_agg(g::text, '|' ORDER BY assignment_id), '')
            FROM iam.assignments g)
    )
"""

# What a reviewer needs to recognize an item. It goes to the person's manager,
# or to the security team when no current manager can be found.
DETAILS = """
    WITH objects AS (
        SELECT 'account' AS object_type, account_id AS object_id, account_id,
               'Whole account' AS access
        FROM iam.accounts WHERE account_id = ANY(%(accounts)s)
        UNION ALL
        SELECT 'assignment', g.assignment_id, g.account_id, replace(t.name, '_', ' ')
        FROM iam.assignments g JOIN iam.entitlements t USING (entitlement_id)
        WHERE g.assignment_id = ANY(%(assignments)s)
    )
    SELECT o.object_type, o.object_id,
           coalesce(e.full_name, 'Unknown (' || a.username || ')'), e.department,
           p.name, o.access,
           coalesce(m.employee_id, 'SECURITY'), coalesce(m.full_name, 'Security team')
    FROM objects o
    JOIN iam.accounts a USING (account_id)
    JOIN iam.applications p USING (application_id)
    LEFT JOIN iam.employees e ON e.employee_id = a.employee_ref
    LEFT JOIN iam.employees m ON m.employee_id = e.manager_id AND m.status = 'active'
"""


def fingerprint(connection: Connection) -> str:
    return connection.execute(FINGERPRINT).fetchone()[0]


def save(connection: Connection, analysis: Analysis, policies: Policies) -> int:
    """Store the analysis as a new run and return its id. The caller commits."""
    connection.execute((files("vestige") / "db" / "review.sql").read_text("utf-8"))
    run_id = connection.execute(
        "INSERT INTO review.runs (as_of, fingerprint, policies) "
        "SELECT as_of, %s, %s FROM iam.snapshot RETURNING run_id",
        (fingerprint(connection), json.dumps(asdict(policies))),
    ).fetchone()[0]

    ids = {
        kind: [i.object_id for i in analysis.items if i.object_type == kind]
        for kind in ("account", "assignment")
    }
    rows = connection.execute(
        DETAILS, {"accounts": ids["account"], "assignments": ids["assignment"]}
    )
    details = {(kind, object_id): rest for kind, object_id, *rest in rows}

    with connection.cursor() as cursor:
        with cursor.copy(
            "COPY review.items (run_id, object_type, object_id, position, score, rule_points, "
            "peer_points, anomaly_points, sensitivity_points, person, department, application, "
            "access, reviewer_id, reviewer) FROM STDIN"
        ) as copy:
            for position, item in enumerate(analysis.items, start=1):
                key = (item.object_type, item.object_id)
                points = [item.points[p] for p in ("rules", "peers", "anomaly", "sensitivity")]
                copy.write_row((run_id, *key, position, item.score, *points, *details[key]))
        with cursor.copy(
            "COPY review.findings (run_id, object_type, object_id, position, detector, code, "
            "strength, reason) FROM STDIN"
        ) as copy:
            for item in analysis.items:
                for position, s in enumerate(item.signals, start=1):
                    copy.write_row(
                        (run_id, *s.object, position, s.detector, s.code, s.strength, s.reason)
                    )
    return run_id
