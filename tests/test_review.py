"""The stored review and its API. Runs only when VESTIGE_TEST_DSN names a scratch
database. It replaces that database's iam and truth schemas and drops `review`."""

from __future__ import annotations

import os

import psycopg
import pytest
from fastapi.testclient import TestClient

from vestige.api import create_app
from vestige.cli import main
from vestige.connectors import CsvConnector
from vestige.database import connect
from vestige.evaluation import evaluate_latest_run
from vestige.generator import generate, write_csv
from vestige.loader import load
from vestige.pipeline import Policies, analyze
from vestige.store import save

DSN = os.environ.get("VESTIGE_TEST_DSN")
pytestmark = pytest.mark.skipif(not DSN, reason="VESTIGE_TEST_DSN is not set")


def run_analysis() -> int:
    policies = Policies()
    with connect(DSN) as connection:
        return save(connection, analyze(connection, policies), policies)


@pytest.fixture(scope="module")
def company(tmp_path_factory):
    directory = tmp_path_factory.mktemp("company")
    write_csv(generate(employees=500), directory)
    return directory


@pytest.fixture
def run_id(company):
    with connect(DSN) as connection:
        connection.execute("DROP SCHEMA IF EXISTS review CASCADE")
    load(CsvConnector(company), DSN)
    return run_analysis()


@pytest.fixture
def api(run_id):
    return TestClient(create_app(DSN))


def path(item):
    return f"/items/{item['object_type']}/{item['object_id']}"


def decide(api, item, decision, **extra):
    body = {"run_id": item["run_id"], "decision": decision, "decided_by": "Ann"} | extra
    return api.post(f"{path(item)}/decisions", json=body)


def test_analysis_works_for_a_role_that_cannot_read_the_labels(run_id):
    with connect(DSN) as connection:
        expected = analyze(connection, Policies()).items
        # Creating a role is undone by the rollback, like everything else here.
        connection.execute("CREATE ROLE vestige_test_reader")
        connection.execute("GRANT USAGE ON SCHEMA iam TO vestige_test_reader")
        connection.execute("GRANT SELECT ON ALL TABLES IN SCHEMA iam TO vestige_test_reader")
        connection.execute("SET LOCAL ROLE vestige_test_reader")
        assert analyze(connection, Policies()).items == expected
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            connection.execute("SELECT * FROM truth.anomalies")
        connection.rollback()


def test_running_twice_keeps_one_current_queue(api, run_id):
    before = api.get("/items").json()
    assert run_analysis() == run_id + 1
    after = api.get("/items").json()
    assert after["total"] == before["total"]
    assert {i["run_id"] for i in after["items"]} == {run_id + 1}


def test_queue_is_ranked_and_pages_do_not_overlap(api):
    everything = api.get("/items", params={"limit": 200}).json()
    items = everything["items"]
    scores = [i["score"] for i in items]
    assert scores == sorted(scores, reverse=True)
    pages = [api.get("/items", params={"limit": 5, "offset": n}).json() for n in (0, 5)]
    assert pages[0]["items"] + pages[1]["items"] == items[:10]
    for item in items:
        parts = ("rule_points", "peer_points", "anomaly_points", "sensitivity_points")
        assert sum(item[p] for p in parts) == pytest.approx(item["score"])
        assert item["main_reason"] and item["person"] and item["reviewer"]


def test_health(api):
    assert api.get("/health").json() == {"status": "ok"}


def test_filters(api):
    orphans = api.get("/items", params={"code": "REC-001"}).json()
    assert orphans["total"] == 3
    # Nobody manages an orphan account, so the security team reviews it.
    assert {i["reviewer_id"] for i in orphans["items"]} == {"SECURITY"}
    mine = api.get("/items", params={"reviewer_id": "SECURITY", "limit": 200}).json()
    assert {i["reviewer_id"] for i in mine["items"]} == {"SECURITY"}
    assert api.get("/items", params={"status": "approve"}).json()["total"] == 0


def test_decisions_are_kept_and_the_latest_counts(api):
    item = api.get("/items").json()["items"][0]
    assert decide(api, item, "approve").status_code == 201
    assert decide(api, item, "revoke", comment="Left the team").status_code == 201
    detail = api.get(path(item)).json()
    assert detail["status"] == "revoke"
    assert detail["findings"][0]["reason"] == item["main_reason"]
    assert [d["decision"] for d in detail["decisions"]] == ["approve", "revoke"]
    assert detail["decisions"][1]["comment"] == "Left the team"
    assert api.get("/items", params={"status": "revoke"}).json()["total"] == 1

    progress = api.get("/progress").json()
    assert sum(p["revoked"] for p in progress) == 1
    assert sum(p["approved"] for p in progress) == 0
    assert sum(p["total"] for p in progress) == api.get("/items").json()["total"]


def test_bad_requests_are_explained(api):
    item = api.get("/items").json()["items"][0]
    assert decide(api, item, "maybe").status_code == 422
    assert decide(api, item, "approve", decided_by="  ").status_code == 422
    assert api.get("/items", params={"limit": 0}).status_code == 422
    assert api.get("/items/account/nope").status_code == 404
    assert decide(api, item | {"object_id": "nope"}, "approve").status_code == 404
    run_analysis()
    stale = decide(api, item, "approve")
    assert stale.status_code == 409
    assert "newer review" in stale.json()["detail"]


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE review.decisions SET decision = 'approve'",
        "DELETE FROM review.decisions",
        "TRUNCATE review.decisions",
    ],
)
def test_the_audit_log_cannot_be_changed(api, statement):
    decide(api, api.get("/items").json()["items"][0], "revoke")
    with connect(DSN) as connection, pytest.raises(psycopg.errors.RaiseException, match="append"):
        connection.execute(statement)


def test_reloading_data_keeps_the_review(api, company):
    item = api.get("/items").json()["items"][0]
    decide(api, item, "revoke")
    before = api.get(path(item)).json()
    load(CsvConnector(company), DSN)
    assert api.get(path(item)).json() == before


def test_evaluation_needs_the_analyzed_data(run_id, tmp_path):
    with connect(DSN) as connection:
        result = evaluate_latest_run(connection)
    assert not {"grant_burst", "usage_spike"} & result.recall_by_case.keys()
    assert result.recall_by_case["orphan_account"].share == 1

    write_csv(generate(employees=500, seed=8), tmp_path)
    load(CsvConnector(tmp_path), DSN)
    with connect(DSN) as connection, pytest.raises(ValueError, match="data changed"):
        evaluate_latest_run(connection)


def test_commands(run_id, capsys):
    main(["analyze", "--dsn", DSN, "--top", "1"])
    output = capsys.readouterr().out
    assert f"Run {run_id + 1}:" in output
    assert "SOD-001" in output
    main(["evaluate", "--dsn", DSN])
    assert "Held-out anomaly types are left out" in capsys.readouterr().out


def test_api_explains_what_is_missing(run_id):
    with connect(DSN) as connection:
        connection.execute("DROP SCHEMA review CASCADE")
    response = TestClient(create_app(DSN)).get("/items")
    assert response.status_code == 503
    assert "vestige analyze" in response.json()["detail"]
    response = TestClient(create_app("host=/nonexistent dbname=x")).get("/health")
    assert response.status_code == 503
