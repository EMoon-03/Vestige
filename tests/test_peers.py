from __future__ import annotations

import pandas as pd

from vestige.features import build_features, to_frames
from vestige.generator import generate
from vestige.peers import outlier_score, peer_outliers, transfer_leftovers
from vestige.policy import load_access_policy, load_scoring_policy

UNKNOWN = float("nan")


def score(shares: list[float], peers: list[int]) -> float:
    """The score of one assignment, given its shares by title, department and team."""
    groups = ["title", "department", "team"]
    return outlier_score(
        pd.DataFrame([shares], columns=[f"{g}_share" for g in groups]),
        pd.DataFrame([peers], columns=[f"{g}_peers" for g in groups]),
        min_peers=5,
    )[0]


def test_rarer_access_scores_higher():
    assert score([1.0, 0.1, 0.1], [20, 20, 20]) == 0
    assert score([0.75, 0.1, 0.1], [20, 20, 20]) == 0.25
    assert score([0.0, 0.0, 0.0], [20, 20, 20]) == 1


def test_one_group_is_enough_to_explain_access():
    # A team file share is rare for the job title but normal for the team.
    assert score([0.05, 0.02, 1.0], [20, 60, 11]) == 0


def test_small_groups_are_ignored():
    assert score([1.0, 0.0, 0.0], [4, 5, 5]) == 1
    assert pd.isna(score([0.0, 0.0, 0.0], [4, 4, 4]))
    assert pd.isna(score([UNKNOWN, UNKNOWN, UNKNOWN], [0, 0, 0]))


def test_labeled_cases_are_found_with_a_reason():
    dataset = generate(employees=1000)
    iam = to_frames(dataset.iam)
    features = build_features(iam)
    labels = {}
    for _, kind, _, object_id, _ in dataset.truth["anomalies"]:
        labels.setdefault(kind, set()).add(object_id)

    outliers = {s.object_id: s for s in peer_outliers(features, load_scoring_policy())}
    assert labels["peer_outlier"] <= outliers.keys()
    assert "other people in" in next(iter(outliers.values())).reason

    rule = load_access_policy().transfer_leftover
    leftovers = {
        f.object_id: f for f in transfer_leftovers(features, rule, iam["lifecycle_events"])
    }
    assert leftovers.keys() == labels["transfer_leftover"]
    finding = next(iter(leftovers.values()))
    move = next(
        event
        for event in dataset.iam["lifecycle_events"]
        if event[2] == "mover" and event[1] == features.context.loc[finding.object_id, "person"]
    )
    assert f"the move from {move[4]} to {move[6]} on {move[3]}" in finding.reason
