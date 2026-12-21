from __future__ import annotations

from importlib.resources import files

import pytest

from vestige.features import to_frames
from vestige.generator import generate
from vestige.policy import load_scoring_policy
from vestige.scoring import rank_items, sensitivity
from vestige.signals import Signal

SCORING = (files("vestige") / "policies" / "scoring.toml").read_text("utf-8")


def signal(detector, object_id, strength, code="X"):
    return Signal(detector, code, "assignment", object_id, strength, f"{detector} {strength}")


def rank(*signals, sensitivity=0.0):
    keys = {s.object for s in signals}
    return rank_items(signals, dict.fromkeys(keys, sensitivity), load_scoring_policy())


def test_points_add_up_and_each_object_appears_once():
    (item,) = rank(
        signal("anomaly", "G1", 1.0),
        signal("rules", "G1", 0.5),
        signal("rules", "G1", 0.8),
        signal("peers", "G1", 1.0),
        sensitivity=0.5,
    )
    # Two rules matched. Only the more severe one counts: 60 * 0.8.
    assert item.points == {"rules": 48, "peers": 25, "anomaly": 5, "sensitivity": 5}
    assert item.score == 83
    assert [s.reason for s in item.signals] == [
        "rules 0.8",
        "rules 0.5",
        "peers 1.0",
        "anomaly 1.0",
    ]


def test_missing_detectors_earn_nothing():
    (item,) = rank(signal("peers", "G1", 1.0))
    assert item.score == 25


def test_ties_are_broken_by_id():
    signals = [signal("rules", object_id, 1.0) for object_id in ("G3", "G1", "G2")]
    assert [i.object_id for i in rank(*signals)] == ["G1", "G2", "G3"]


def test_sensitivity_covers_every_object():
    iam = to_frames(generate(employees=300).iam)
    values = sensitivity(iam)
    assert len(values) == len(iam["accounts"]) + len(iam["assignments"])
    assert min(values.values()) >= 0 and max(values.values()) <= 1
    critical = iam["assignments"].set_index("assignment_id")["entitlement_id"]
    example = critical.index[critical == "ERP:payment_create"][0]
    assert values["assignment", example] == 1  # privileged, in a critical application


@pytest.mark.parametrize(
    ("old", "new", "message"),
    [
        ("rules = 60", "rules = 61", "add up to 100"),
        ("rules = 60", "rule = 60", "must be set for"),
        ("low = 0.25\n", "", "severity must be set"),
        ("high = 60", "high = 20", "medium < high"),
        ("medium = 30\n", "", "levels must be set"),
        ("flag_share = 0.01", "flag_share = 1", "between 0 and 1"),
        ("min_peers = 5", "min_peers = 0", "at least 1"),
    ],
)
def test_bad_scoring_policy_is_an_error(tmp_path, old, new, message):
    assert old in SCORING
    path = tmp_path / "scoring.toml"
    path.write_text(SCORING.replace(old, new))
    with pytest.raises(ValueError, match=message):
        load_scoring_policy(path)
