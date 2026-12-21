"""Peer comparison: access that similar people do not have."""

from __future__ import annotations

import pandas as pd

from vestige.features import PEER_GROUPS, Features
from vestige.policy import ScoringPolicy, TransferRule
from vestige.rules import Finding
from vestige.signals import Signal

CODE = "PEER-001"


def outlier_score(shares: pd.DataFrame, peers: pd.DataFrame, min_peers: int) -> pd.Series:
    """Score each assignment from 0 (every peer has this access) to 1 (no peer has it).

    Both tables have one column per peer group: job title, department and team.
    The group where the access is most common decides, because access only needs
    one good explanation. Groups smaller than `min_peers` are ignored, and the
    score is missing (NaN) when no group is large enough.
    """
    large_enough = peers.to_numpy() >= min_peers
    return 1 - shares.where(large_enough).max(axis=1)


def peer_outliers(features: Features, policy: ScoringPolicy) -> list[Signal]:
    context = features.context
    score = outlier_score(
        features.assignments[[f"{group}_share" for group in PEER_GROUPS]],
        context[[f"{group}_peers" for group in PEER_GROUPS]],
        policy.min_peers,
    )
    # Someone who has left is already reported by the rules, account by account.
    flagged = score[(score >= policy.min_peer_score) & context["current_employee"]]
    signals = []
    for assignment_id, value in flagged.items():
        row = context.loc[assignment_id]
        share = features.assignments.loc[assignment_id, "department_share"]
        others = row["department_peers"]
        having = round(share * others) if others else 0
        reason = (
            f"{having or 'None'} of the {others} other people in {row['department']} "
            f"{'has' if having == 1 else 'have'} {row['entitlement_id']}."
        )
        signals.append(Signal("peers", CODE, "assignment", assignment_id, float(value), reason))
    return signals


def transfer_leftovers(
    features: Features, rule: TransferRule, lifecycle_events: pd.DataFrame
) -> list[Finding]:
    """Access older than a department change that does not fit the new department."""
    rows = features.context.join(features.assignments[["granted_before_move", "department_share"]])
    rows = rows[
        rows["current_employee"]
        & (rows["granted_before_move"] == 1)
        & (rows["department_share"] <= rule.max_department_share)
    ]
    moves = lifecycle_events[lifecycle_events["event_type"] == "mover"]
    came_from = moves.sort_values("event_date").groupby("employee_id")["from_department"].last()
    return [
        Finding(
            rule.id,
            rule.severity,
            "assignment",
            assignment_id,
            f"{row.entitlement_id} was granted before the move from {came_from[row.person]} to "
            f"{row.department} on {row.moved_on:%Y-%m-%d}, and few people in {row.department} "
            "have it.",
        )
        for assignment_id, row in zip(rows.index, rows.itertuples(index=False), strict=True)
    ]
