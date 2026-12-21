"""Model features, built only from the `iam` tables.

`build_features` returns two tables: one row per person and one row per
assignment held by a person. ASSIGNMENT_FEATURES and PERSON_FEATURES describe
every column. Rows are in id order, so the same data gives the same tables.

Three choices apply throughout:

* A missing value (NaN) means "cannot be known", for example the job title of
  someone HR has no record of. It is never replaced by 0, which would be a claim.
* Peers are current employees, and a person is never their own peer. Without
  that, unusual access in a team of two would look 50% common.
* Service accounts are left out, because they have no job or peers.

`uses_90d` is not a feature. Its main use would be finding a held-out anomaly
type, and features must not be chosen with those in mind.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING

import pandas as pd

from vestige.tables import IAM_TABLES
from vestige.wording import access_name

if TYPE_CHECKING:
    from psycopg import Connection

PEER_GROUPS = ("title", "department", "team")
CRITICALITY = {"low": 0, "medium": 1, "high": 2, "critical": 3}
DATES = {
    "as_of", "hire_date", "termination_date", "event_date", "created_on",
    "granted_on", "last_used_on",
}  # fmt: skip


@dataclass(frozen=True)
class Feature:
    meaning: str
    helps_find: str


ASSIGNMENT_FEATURES = {
    "title_share": Feature(
        "Share of other current employees with the same job title who hold this entitlement",
        "peer_outlier, privilege_creep",
    ),
    "department_share": Feature(
        "The same share within the department", "peer_outlier, transfer_leftover"
    ),
    "team_share": Feature(
        "The same share within the team. Explains access to team file shares, "
        "which is rare within a job title",
        "peer_outlier, transfer_leftover",
    ),
    "days_idle": Feature("Days since last use, or since the grant if never used", "dormant_access"),
    "never_used": Feature("1 if the access was never used", "dormant_access"),
    "days_since_grant": Feature("Days since the access was granted", "privilege_creep"),
    "privileged": Feature("1 if the entitlement is privileged", "peer_outlier, sod_conflict"),
    "criticality": Feature(
        "How critical the application is, from 0 (low) to 3 (critical)", "sod_conflict"
    ),
    "days_since_move": Feature(
        "Days since the person last changed department. Missing if they never did",
        "transfer_leftover",
    ),
    "granted_before_move": Feature(
        "1 if the access is older than the person's last move", "transfer_leftover"
    ),
}

PERSON_FEATURES = {
    "known_employee": Feature("1 if HR has a record of the person", "orphan_account"),
    "has_left": Feature("1 if HR says the person has left", "leaver_account"),
    "tenure_days": Feature("Days since the person was hired", "privilege_creep"),
    "days_since_move": Feature("As for assignments", "transfer_leftover"),
    "entitlement_count": Feature("Number of different entitlements held", "privilege_creep"),
    "privileged_count": Feature(
        "Number of different privileged entitlements held", "privilege_creep, sod_conflict"
    ),
    "mean_department_share": Feature(
        "Average department_share of the person's access. Low means much of it is "
        "unusual for the department",
        "privilege_creep, transfer_leftover",
    ),
}


@dataclass(frozen=True)
class Features:
    people: pd.DataFrame  # indexed by person
    assignments: pd.DataFrame  # indexed by assignment_id
    # Facts about each assignment for joining and explaining, not for models:
    # who holds it, their role, and how many peers each share is based on.
    context: pd.DataFrame


def to_frames(rows: Mapping[str, Iterable[tuple]]) -> dict[str, pd.DataFrame]:
    """Turn rows from PostgreSQL or a connector into typed tables."""
    frames = {}
    for table, columns in IAM_TABLES.items():
        frame = pd.DataFrame(list(rows[table]), columns=list(columns), dtype=object)
        for column in DATES & set(columns):
            frame[column] = pd.to_datetime(frame[column])
        frames[table] = frame
    privileged = frames["entitlements"]["privileged"]
    frames["entitlements"]["privileged"] = privileged.map(lambda v: str(v).lower() == "true")
    return frames


def read_iam(connection: Connection) -> dict[str, pd.DataFrame]:
    return to_frames(
        {
            table: connection.execute(f"SELECT {', '.join(columns)} FROM iam.{table}").fetchall()
            for table, columns in IAM_TABLES.items()
        }
    )


def _peer_share(
    held: pd.DataFrame, current: pd.DataFrame, group: str
) -> tuple[pd.Series, pd.Series]:
    """For each row, the share of the person's peers in `group` with the same
    entitlement, and how many peers there are."""
    is_current = held["person"].isin(current.index)
    # Count people, not rows: someone may hold an entitlement through two accounts.
    holders = held[is_current].drop_duplicates(["person", "entitlement_id"])
    holder_counts = holders.groupby([group, "entitlement_id"]).size()
    group_sizes = current.groupby(group).size()

    own = is_current.astype(int)
    keys = pd.MultiIndex.from_frame(held[[group, "entitlement_id"]])
    peers_holding = holder_counts.reindex(keys, fill_value=0).to_numpy() - own
    peers = held[group].map(group_sizes).astype(float) - own
    return peers_holding / peers.where(peers > 0), peers.fillna(0).astype(int)


def build_features(iam: Mapping[str, pd.DataFrame]) -> Features:
    if iam["snapshot"].empty:
        raise ValueError("iam.snapshot is empty: load data before building features")
    as_of = iam["snapshot"]["as_of"].iloc[0]
    employees = iam["employees"].set_index("employee_id")
    current = employees[employees["status"] == "active"]
    events = iam["lifecycle_events"]
    last_move = events[events["event_type"] == "mover"].groupby("employee_id")["event_date"].max()

    accounts = iam["accounts"]
    accounts = accounts[(accounts["status"] == "active") & (accounts["account_type"] == "human")]
    # An account without an employee reference is treated as a person of its own.
    accounts = accounts.assign(person=accounts["employee_ref"].fillna(accounts["account_id"]))

    held = (
        iam["assignments"]
        .merge(accounts[["account_id", "application_id", "person"]], on="account_id")
        .merge(iam["entitlements"][["entitlement_id", "privileged"]], on="entitlement_id")
        .merge(iam["applications"][["application_id", "criticality"]], on="application_id")
        .merge(
            employees[["title", "department", "team"]],
            left_on="person",
            right_index=True,
            how="left",
        )
        .sort_values("assignment_id")
        .set_index("assignment_id")
    )
    moved = pd.to_datetime(held["person"].map(last_move))
    shares, peers = {}, {}
    for group in PEER_GROUPS:
        shares[f"{group}_share"], peers[f"{group}_peers"] = _peer_share(held, current, group)
    assignments = pd.DataFrame(
        {
            **shares,
            "days_idle": (as_of - held["last_used_on"].fillna(held["granted_on"])).dt.days,
            "never_used": held["last_used_on"].isna(),
            "days_since_grant": (as_of - held["granted_on"]).dt.days,
            "privileged": held["privileged"],
            "criticality": held["criticality"].map(CRITICALITY),
            "days_since_move": (as_of - moved).dt.days,
            "granted_before_move": held["granted_on"] < moved,
        }
    ).astype(float)

    # Everyone employed now, plus anyone else who still has an active account.
    ids = pd.Index(sorted(set(current.index) | set(accounts["person"])), name="person")
    hr = employees.reindex(ids)
    different = held.drop_duplicates(["person", "entitlement_id"])
    people = pd.DataFrame(
        {
            "known_employee": ids.isin(employees.index),
            "has_left": (hr["status"] == "terminated").where(hr["status"].notna()),
            "tenure_days": (as_of - hr["hire_date"]).dt.days,
            "days_since_move": (as_of - pd.to_datetime(last_move.reindex(ids))).dt.days,
            "entitlement_count": different.groupby("person").size().reindex(ids, fill_value=0),
            "privileged_count": different[different["privileged"]]
            .groupby("person")
            .size()
            .reindex(ids, fill_value=0),
            "mean_department_share": assignments["department_share"]
            .groupby(held["person"])
            .mean()
            .reindex(ids),
        },
        index=ids,
    ).astype(float)
    entitlements = iam["entitlements"].set_index("entitlement_id")["name"]
    applications = iam["applications"].set_index("application_id")["name"]
    access = [
        access_name(entitlements[entitlement], applications[application])
        for entitlement, application in zip(
            held["entitlement_id"], held["application_id"], strict=True
        )
    ]
    context = held[["person", "entitlement_id", *PEER_GROUPS]].assign(
        access=access, current_employee=held["person"].isin(current.index), moved_on=moved, **peers
    )
    return Features(people, assignments, context)
