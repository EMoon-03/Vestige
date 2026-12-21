"""The dashboard, driven through Streamlit's test runner. The tests that need a
review run only when VESTIGE_TEST_DSN names a scratch database."""

from __future__ import annotations

import os
from importlib.resources import files

import httpx
import pytest
from fastapi.testclient import TestClient
from streamlit.testing.v1 import AppTest

from vestige.api import create_app
from vestige.connectors import CsvConnector
from vestige.database import connect
from vestige.generator import generate, write_csv
from vestige.loader import load
from vestige.pipeline import Policies, analyze
from vestige.store import save

DSN = os.environ.get("VESTIGE_TEST_DSN")
needs_database = pytest.mark.skipif(not DSN, reason="VESTIGE_TEST_DSN is not set")


def open_dashboard() -> AppTest:
    app = AppTest.from_file(str(files("vestige") / "dashboard.py"), default_timeout=20).run()
    assert not app.exception
    return app


def run_analysis() -> None:
    policies = Policies()
    with connect(DSN) as connection:
        save(connection, analyze(connection, policies), policies)


@pytest.fixture
def api(tmp_path, monkeypatch) -> TestClient:
    """A fresh review, with the dashboard's requests sent straight to the API code."""
    write_csv(generate(employees=500), tmp_path)
    with connect(DSN) as connection:
        connection.execute("DROP SCHEMA IF EXISTS review CASCADE")
    load(CsvConnector(tmp_path), DSN)
    run_analysis()
    client = TestClient(create_app(DSN))

    def request(method, url, timeout=None, **options):
        return client.request(method, httpx.URL(url).raw_path.decode(), **options)

    monkeypatch.setattr(httpx, "request", request)
    return client


def button(app: AppTest, label: str):
    return next(b for b in app.button if b.label == label)


def review_as_first_reviewer(app: AppTest, api: TestClient) -> dict:
    """Choose whoever has the riskiest item, and return that item."""
    item = api.get("/items").json()["items"][0]
    app.sidebar.selectbox[0].select(item["reviewer_id"]).run()
    return item


@needs_database
def test_queue_shows_the_riskiest_item_first(api):
    app = open_dashboard()
    first = api.get("/items").json()["items"][0]
    assert app.markdown[0].value == f"### {first['score']:.0f}"
    assert sum(b.label == "Review" for b in app.button) == 10
    assert not [b for b in app.button if b.label == "Approve access"]


@needs_database
def test_deciding_saves_updates_the_queue_and_closes_the_item(api):
    app = open_dashboard()
    item = review_as_first_reviewer(app, api)
    before = sum(b.label == "Review" for b in app.button)
    button(app, "Review").click().run()
    app.text_area[0].input("Not needed")
    button(app, "Revoke access").click().run()
    assert not app.exception

    saved = api.get(f"/items/{item['object_type']}/{item['object_id']}").json()
    assert [(d["decision"], d["decided_by"], d["comment"]) for d in saved["decisions"]] == [
        ("revoke", item["reviewer"], "Not needed")
    ]
    assert app.success[0].value.startswith("Revoked")
    # Nothing is open now, so a second click cannot decide another item.
    assert not [b for b in app.button if b.label == "Revoke access"]
    pending = {"status": "pending", "reviewer_id": item["reviewer_id"], "limit": 10}
    remaining = len(api.get("/items", params=pending).json()["items"])
    assert sum(b.label == "Review" for b in app.button) == remaining <= before

    app.sidebar.radio[0].set_value("Revoked").run()
    button(app, "Review").click().run()
    assert any("Not needed" in m.value for m in app.markdown)


@needs_database
def test_only_the_assigned_reviewer_can_decide(api):
    app = open_dashboard()
    button(app, "Review").click().run()
    assert any("Reviewing as" in i.value for i in app.info)
    assert not [b for b in app.button if b.label == "Approve access"]


@needs_database
def test_empty_filter_and_paging(api):
    app = open_dashboard()
    button(app, "Next").click().run()
    assert any(c.value.startswith("11 to 20 of") for c in app.caption)
    app.sidebar.radio[0].set_value("Approved").run()
    assert any("Nothing to show here" in i.value for i in app.info)


@needs_database
def test_replaced_review_is_not_decided(api):
    app = open_dashboard()
    review_as_first_reviewer(app, api)
    button(app, "Review").click().run()
    run_analysis()
    button(app, "Approve access").click().run()
    assert "not saved" in app.error[0].value
    assert "newer review" in app.error[0].value
    assert api.get("/items", params={"status": "approve"}).json()["total"] == 0


@needs_database
def test_risk_types_have_names(api):
    types = {t["code"]: t for t in api.get("/risk-types").json()}
    assert types["REC-001"]["name"] == "Active account with no employee record"
    assert types["REC-001"]["count"] == 3
    assert types["PEER-001"]["name"] == "Rare among similar people"


@needs_database
def test_campaign_totals_match_the_audit_log(api):
    items = api.get("/items", params={"limit": 200}).json()["items"]
    # The second decision on the first item replaces the first one in the totals.
    for item, decision in ((items[0], "approve"), (items[0], "revoke"), (items[1], "approve")):
        body = {"run_id": item["run_id"], "decision": decision, "decided_by": "Ann"}
        path = f"/items/{item['object_type']}/{item['object_id']}/decisions"
        assert api.post(path, json=body).status_code == 201

    with connect(DSN) as connection:
        log = connection.execute(
            "SELECT object_type, object_id, decision FROM review.decisions ORDER BY decision_id"
        ).fetchall()
        total = connection.execute("SELECT count(*) FROM review.items").fetchone()[0]
    latest = list({(kind, key): decision for kind, key, decision in log}.values())

    progress = api.get("/progress").json()
    assert sum(p["revoked"] for p in progress) == latest.count("revoke") == 1
    assert sum(p["approved"] for p in progress) == latest.count("approve") == 1
    assert sum(p["total"] for p in progress) == total
    open_items = total - len(latest)
    risks = api.get("/open-risks").json()
    assert sum(p["pending"] for p in progress) == sum(risks.values()) == open_items

    app = open_dashboard()
    assert {m.label: int(m.value) for m in app.metric} == {
        "High risk": risks["high"],
        "Medium risk": risks["medium"],
        "Low risk": risks["low"],
    }
    reviewers, revoked = (table.value for table in app.dataframe)
    assert reviewers["Still to review"].sum() == open_items
    assert revoked["Person"].tolist() == [items[0]["person"]]


@needs_database
def test_risk_levels_follow_the_policy(api):
    items = api.get("/items", params={"limit": 200}).json()["items"]
    assert {i["level"] for i in items} == {"high", "medium", "low"}
    for item in items:
        expected = "high" if item["score"] >= 60 else "medium" if item["score"] >= 30 else "low"
        assert item["level"] == expected


def test_missing_api_is_explained(monkeypatch):
    def refuse(*args, **options):
        raise httpx.ConnectError("refused")

    monkeypatch.setattr(httpx, "request", refuse)
    app = open_dashboard()
    assert "vestige serve" in app.error[0].value
    assert button(app, "Try again")
