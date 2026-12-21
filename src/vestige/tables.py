"""Table names and columns shared by the generator, connectors and loader.

Order matters: a table comes after the tables it references.
"""

IAM_TABLES: dict[str, tuple[str, ...]] = {
    "snapshot": ("as_of",),
    "employees": (
        "employee_id", "full_name", "email", "department", "team", "title",
        "manager_id", "status", "hire_date", "termination_date",
    ),
    "lifecycle_events": (
        "event_id", "employee_id", "event_type", "event_date",
        "from_department", "from_title", "to_department", "to_title",
    ),
    "applications": ("application_id", "name", "criticality"),
    "entitlements": ("entitlement_id", "application_id", "name", "privileged"),
    "accounts": (
        "account_id", "application_id", "username", "employee_ref",
        "account_type", "status", "created_on",
    ),
    "assignments": (
        "assignment_id", "account_id", "entitlement_id",
        "granted_on", "last_used_on", "uses_90d",
    ),
}  # fmt: skip

TRUTH_TABLES: dict[str, tuple[str, ...]] = {
    "anomalies": ("case_id", "anomaly_type", "object_type", "object_id", "held_out"),
    "exceptions": ("case_id", "exception_type", "object_type", "object_id", "reason"),
}
