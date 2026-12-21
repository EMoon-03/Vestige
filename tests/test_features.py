from __future__ import annotations

import os

import pandas as pd
import pytest

from vestige.connectors import CsvConnector
from vestige.features import (
    ASSIGNMENT_FEATURES,
    PERSON_FEATURES,
    build_features,
    read_iam,
    to_frames,
)
from vestige.generator import generate, write_csv
from vestige.tables import IAM_TABLES

DSN = os.environ.get("VESTIGE_TEST_DSN")


def employee(id, title="Clerk", status="active", hired="2020-01-01", left=None):
    return (id, id, f"{id}@example.com", "Finance", "Team 1", title, None, status, hired, left)


def account(id, person, kind="human", status="active"):
    return (id, "ERP", id, person, kind, status, "2020-01-01")


@pytest.fixture
def small():
    """Three current clerks, one new manager, one former clerk and two unknown people."""
    return {
        "snapshot": [("2026-12-01",)],
        "employees": [
            employee("E1"),
            employee("E2"),
            employee("E3"),
            employee("E4", title="Manager", hired="2026-11-21"),
            employee("E5", status="terminated", left="2026-11-01"),
        ],
        "lifecycle_events": [
            ("L1", "E1", "mover", "2022-01-01", "IT", "Dev", "Sales", "Rep"),
            ("L2", "E1", "mover", "2026-11-01", "Sales", "Rep", "Finance", "Clerk"),
        ],
        "applications": [("ERP", "Finance", "critical")],
        "entitlements": [("ERP:view", "ERP", "view", "false"), ("ERP:pay", "ERP", "pay", "true")],
        "accounts": [
            account("A1", "E1"),
            account("A2", "E2"),
            account("A2b", "E2"),
            account("A4", "E4"),
            account("A5", "E5"),
            account("A6", "E99"),  # an id HR does not know
            account("A7", None),
            account("A8", "E1", kind="service"),
            account("A9", "E3", status="disabled"),
        ],
        "assignments": [
            ("G1", "A1", "ERP:view", "2020-01-01", "2026-11-21", "3"),
            ("G2", "A1", "ERP:pay", "2026-11-11", None, "0"),
            ("G3", "A2", "ERP:view", "2020-01-01", "2026-12-01", "3"),
            ("G3b", "A2b", "ERP:view", "2020-01-01", "2026-12-01", "3"),
            ("G4", "A4", "ERP:view", "2026-11-21", "2026-12-01", "3"),
            ("G5", "A5", "ERP:view", "2020-01-01", "2026-10-01", "3"),
            ("G6", "A6", "ERP:view", "2020-01-01", "2026-12-01", "3"),
            ("G7", "A7", "ERP:pay", "2020-01-01", "2026-12-01", "3"),
            ("G8", "A8", "ERP:pay", "2020-01-01", "2026-12-01", "3"),
            ("G9", "A9", "ERP:pay", "2020-01-01", "2026-12-01", "3"),
        ],
    }


def test_every_feature_is_documented(small):
    features = build_features(to_frames(small))
    assert list(features.assignments) == list(ASSIGNMENT_FEATURES)
    assert list(features.people) == list(PERSON_FEATURES)


def test_service_and_disabled_accounts_are_left_out(small):
    features = build_features(to_frames(small))
    assert not {"G8", "G9"} & set(features.assignments.index)
    assert features.people.loc["E3", "entitlement_count"] == 0


def test_peer_share_counts_other_current_people(small):
    rows = build_features(to_frames(small)).assignments
    # E1's fellow clerks are E2 and E3. E2 has it, through two accounts, and E3 does not.
    assert rows.loc["G1", "title_share"] == 1 / 2
    # Nobody else in the department has it, although a service account and an orphan do.
    assert rows.loc["G2", "department_share"] == 0
    # E5 has left, so all three current clerks are peers. E1 and E2 have it.
    assert rows.loc["G5", "title_share"] == 2 / 3


def test_peer_counts(small):
    context = build_features(to_frames(small)).context
    # Two other clerks for E1, three for E5 who has left, none for the only manager.
    assert context.loc[["G1", "G5", "G4", "G6"], "title_peers"].tolist() == [2, 3, 0, 0]


def test_never_used_access_counts_from_the_grant(small):
    rows = build_features(to_frames(small)).assignments
    assert rows.loc["G2", ["never_used", "days_idle"]].tolist() == [1, 20]
    assert rows.loc["G1", ["never_used", "days_idle"]].tolist() == [0, 10]


def test_new_employee(small):
    features = build_features(to_frames(small))
    assert features.people.loc["E4", "tenure_days"] == 10
    assert pd.isna(features.people.loc["E4", "days_since_move"])
    # The only manager has no peers with that title, which is not the same as 0%.
    assert pd.isna(features.assignments.loc["G4", "title_share"])
    assert features.assignments.loc["G4", "granted_before_move"] == 0


def test_last_move_is_used(small):
    features = build_features(to_frames(small))
    assert features.people.loc["E1", "days_since_move"] == 30
    assert features.assignments.loc[["G1", "G2"], "granted_before_move"].tolist() == [1, 0]


def test_accounts_without_a_matching_employee(small):
    features = build_features(to_frames(small))
    assert features.context.loc[["G6", "G7"], "person"].tolist() == ["E99", "A7"]
    for person, row in (("E99", "G6"), ("A7", "G7")):
        assert features.people.loc[person, "known_employee"] == 0
        assert features.people.loc[person, ["has_left", "tenure_days"]].isna().all()
        shares = ["title_share", "department_share", "team_share"]
        assert features.assignments.loc[row, shares].isna().all()
    assert features.people.loc["E5", ["known_employee", "has_left"]].tolist() == [1, 1]


def test_empty_snapshot_is_an_error(small):
    with pytest.raises(ValueError, match="snapshot is empty"):
        build_features(to_frames(small | {"snapshot": []}))


def assert_same(first, second):
    pd.testing.assert_frame_equal(first.people, second.people)
    pd.testing.assert_frame_equal(first.assignments, second.assignments)


def test_row_order_does_not_matter_and_values_are_sane():
    iam = generate(employees=1000).iam
    features = build_features(to_frames(iam))
    assert_same(features, build_features(to_frames({t: rows[::-1] for t, rows in iam.items()})))

    shares = features.assignments[["title_share", "department_share", "team_share"]]
    assert ((shares >= 0) & (shares <= 1) | shares.isna()).all(axis=None)
    assert (features.assignments[["days_idle", "days_since_grant"]] >= 0).all(axis=None)
    assert features.assignments.index.is_unique


@pytest.mark.skipif(not DSN, reason="VESTIGE_TEST_DSN is not set")
def test_database_gives_the_same_features_without_the_labels(tmp_path):
    from vestige.database import connect
    from vestige.loader import load

    write_csv(generate(employees=300), tmp_path)
    connector = CsvConnector(tmp_path)
    load(connector, DSN)
    with connect(DSN) as connection:
        connection.execute("DROP SCHEMA truth CASCADE")  # undone by the rollback
        from_database = build_features(read_iam(connection))
        connection.rollback()
    from_files = build_features(to_frames({t: connector.rows(t) for t in IAM_TABLES}))
    assert_same(from_database, from_files)
