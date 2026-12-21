"""The whole analysis in one place: read, detect, score."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

import pandas as pd

from vestige.anomaly import anomalies
from vestige.features import build_features, read_iam
from vestige.peers import peer_outliers, transfer_leftovers
from vestige.policy import (
    AccessPolicy,
    ScoringPolicy,
    SodRule,
    load_access_policy,
    load_scoring_policy,
    load_sod_rules,
)
from vestige.rules import run_checks
from vestige.scoring import ScoredItem, rank_items, rule_signals, sensitivity

if TYPE_CHECKING:
    from psycopg import Connection


@dataclass(frozen=True)
class Policies:
    access: AccessPolicy = field(default_factory=load_access_policy)
    sod: list[SodRule] = field(default_factory=load_sod_rules)
    scoring: ScoringPolicy = field(default_factory=load_scoring_policy)


@dataclass(frozen=True)
class Analysis:
    iam: Mapping[str, pd.DataFrame]
    items: list[ScoredItem]  # riskiest first


def analyze(connection: Connection, policies: Policies) -> Analysis:
    """Read the iam schema and return the ranked review queue. Changes nothing."""
    iam = read_iam(connection)
    features = build_features(iam)
    findings = [
        *run_checks(connection, policies.access, policies.sod),
        *transfer_leftovers(features, policies.access.transfer_leftover, iam["lifecycle_events"]),
    ]
    signals = [
        *rule_signals(findings, policies.scoring),
        *peer_outliers(features, policies.scoring),
        *anomalies(features, policies.scoring),
    ]
    return Analysis(iam, rank_items(signals, sensitivity(iam), policies.scoring))
