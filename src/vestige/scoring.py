"""Combine every signal into one ranked list. The weights are in scoring.toml."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass

import pandas as pd

from vestige.features import CRITICALITY
from vestige.policy import ScoringPolicy
from vestige.rules import Finding
from vestige.signals import Signal

DETECTORS = ("rules", "peers", "anomaly")
Object = tuple[str, str]  # object type and id


@dataclass(frozen=True)
class ScoredItem:
    object_type: str
    object_id: str
    score: float
    points: dict[str, float]  # what each part added to the score
    signals: list[Signal]  # strongest first


def rule_signals(findings: Iterable[Finding], policy: ScoringPolicy) -> list[Signal]:
    return [
        Signal(
            "rules", f.rule_id, f.object_type, f.object_id, policy.severity[f.severity], f.reason
        )
        for f in findings
    ]


def sensitivity(iam: Mapping[str, pd.DataFrame]) -> dict[Object, float]:
    """From 0 to 1: half for privileged access, half for how critical the application is.

    An account is as sensitive as the most sensitive access it holds.
    """
    criticality = iam["applications"].set_index("application_id")["criticality"].map(CRITICALITY)
    accounts = iam["accounts"].set_index("account_id")["application_id"].map(criticality)
    privileged = iam["entitlements"].set_index("entitlement_id")["privileged"]

    grants = iam["assignments"].set_index("assignment_id")
    has_privilege = grants["entitlement_id"].map(privileged).astype(bool)
    highest = max(CRITICALITY.values())
    by_grant = 0.5 * has_privilege + 0.5 * grants["account_id"].map(accounts) / highest
    account_privilege = has_privilege.groupby(grants["account_id"]).any()
    by_account = 0.5 * accounts.index.isin(account_privilege.index[account_privilege]) + (
        0.5 * accounts / highest
    )
    return {("assignment", key): float(value) for key, value in by_grant.items()} | {
        ("account", key): float(value) for key, value in by_account.items()
    }


def rank_items(
    signals: Iterable[Signal], sensitivities: Mapping[Object, float], policy: ScoringPolicy
) -> list[ScoredItem]:
    """One item per flagged object, riskiest first. Ties are broken by id."""
    by_object: defaultdict[Object, list[Signal]] = defaultdict(list)
    for signal in signals:
        by_object[signal.object].append(signal)

    items = []
    for key, found in by_object.items():
        points = {
            detector: policy.points[detector]
            * max((s.strength for s in found if s.detector == detector), default=0.0)
            for detector in DETECTORS
        }
        points["sensitivity"] = policy.points["sensitivity"] * sensitivities[key]
        points = {part: round(value, 1) for part, value in points.items()}
        found.sort(key=lambda s: (-policy.points[s.detector] * s.strength, s.code))
        items.append(ScoredItem(*key, round(sum(points.values()), 1), points, found))
    return sorted(items, key=lambda i: (-i.score, i.object_type, i.object_id))
