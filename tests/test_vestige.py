"""The tests that need PostgreSQL run only when VESTIGE_TEST_DSN names a scratch
database. They replace its `recon` schema."""

from __future__ import annotations

import os
from importlib.resources import files

import psycopg
import pytest
from streamlit.testing.v1 import AppTest

from vestige.cli import main
from vestige.mock_data import generate
from vestige.reconcile import BadExtract, run

DSN = os.environ.get("VESTIGE_TEST_DSN")
needs_database = pytest.mark.skipif(not DSN, reason="VESTIGE_TEST_DSN is not set")

EMPLOYEES = """employee_id,full_name,department,hire_date,termination_date
E1,Ann Lee,Finance,2020-01-01,
E2,Bo Ray,Finance,2020-01-01,2026-12-01
E3,Cy Fox,Sales,2020-01-01,2026-12-02
"""
APPLICATIONS = """application,department
Email,
Finance ERP,Finance
"""
ACCOUNTS = """account_id,application,username,employee_id,status,created_on,last_login_on,extracted_on
A1,Email,ann, e1 ,active,2020-01-01,2026-06-05,2026-12-01
A2,Finance ERP,ann,E1,active,2020-01-01,2026-06-04,2026-12-01
A3,Email,bo,E2,active,2020-01-01,2026-11-30,2026-12-01
A4,Finance ERP,bo,E2,disabled,2020-01-01,2026-11-30,2026-12-01
A5,Finance ERP,cy,E3,active,2020-01-01,2026-11-30,2026-12-01
A6,Email,ghost,E9,active,2020-01-01,2026-11-30,2026-12-01
A7,Email,nobody,,active,2020-01-01,,2026-12-01
"""


@pytest.fixture(autouse=True)
def start_empty():
    """A run is compared with the one before it, so no test may see another test's data."""
    if DSN:
        with psycopg.connect(DSN) as connection:
            connection.execute("DROP SCHEMA IF EXISTS recon CASCADE")


def write(directory, accounts=ACCOUNTS, employees=EMPLOYEES):
    for name, text in (
        ("employees", employees),
        ("applications", APPLICATIONS),
        ("accounts", accounts),
    ):
        (directory / f"{name}.csv").write_text(text)


def results(columns: str) -> list[tuple]:
    with psycopg.connect(DSN) as connection:
        return connection.execute(
            f"SELECT {columns} FROM recon.results ORDER BY result_id"
        ).fetchall()


def history(subject: str) -> list[tuple]:
    """Every problem this account or person had, and the days it was first seen and closed."""
    with psycopg.connect(DSN) as connection:
        return connection.execute(
            "SELECT issue, first_seen::text, closed_on::text FROM recon.history "
            "WHERE subject = %s ORDER BY first_seen",
            [subject],
        ).fetchall()


def test_same_seed_gives_the_same_files(tmp_path):
    for folder, seed in (("a", 1), ("b", 1), ("c", 2)):
        generate(tmp_path / folder, employees=300, seed=seed)
    first, same, other = ((tmp_path / f / "accounts.csv").read_text() for f in "abc")
    assert first == same != other


@needs_database
def test_every_kind_of_result_on_a_company_small_enough_to_check_by_hand(tmp_path):
    write(tmp_path)
    run(tmp_path, DSN)
    found = {(issue, app, user): detail for issue, app, user, detail in results(
        "issue, application, username, detail"
    )}  # fmt: skip
    assert found == {
        # The id is " e1 ", which is still Ann. Idle for 179 days, which is fine.
        ("matched", "Email", "ann"): "Matches HR",
        ("unused", "Finance ERP", "ann"): "Last used on 2026-06-04",  # 180 days
        ("leaver", "Email", "bo"): "Left on 2026-12-01",  # the last day has come
        # Cy leaves tomorrow, so Cy is still an employee today.
        ("wrong_department", "Finance ERP", "cy"): "Works in Sales, but this is for Finance",
        ("missing", "Email", None): "Needs this account, but has no active one",
        ("orphan", "Email", "ghost"): "Employee E9 is not in HR",
        ("orphan", "Email", "nobody"): "No employee is recorded",
    }


@needs_database
@pytest.mark.parametrize("seed", [1, 2, 3])
def test_finds_exactly_the_planted_problems(tmp_path, seed):
    for next_month in (False, True):
        planted = generate(tmp_path, seed=seed, next_month=next_month)
        counts = run(tmp_path, DSN)
        found = [
            (issue, *(value or "" for value in rest))
            for issue, *rest in results("issue, application, employee_id, username")
            if issue != "matched"
        ]
        # Lists, not sets: a set would hide an account that is reported twice.
        assert sorted(found) == sorted(planted)
        assert run(tmp_path, DSN) == counts  # running again replaces, never adds


@needs_database
def test_history_keeps_when_each_problem_was_open(tmp_path):
    def run_on(day: str, bo: str) -> None:
        """Bo has left. The status of Bo's Email account (A3) is the only thing we change."""
        accounts = ACCOUNTS.replace(",2026-12-01\n", f",{day}\n")
        accounts = accounts.replace("A3,Email,bo,E2,active", f"A3,Email,bo,E2,{bo}")
        write(tmp_path, accounts=accounts)
        run(tmp_path, DSN)

    run_on("2026-12-01", "active")
    run_on("2026-12-02", "active")
    assert history("A3") == [("leaver", "2026-12-01", None)]  # still the same problem
    run_on("2026-12-03", "disabled")
    assert history("A3") == [("leaver", "2026-12-01", "2026-12-03")]
    run_on("2026-12-03", "active")  # that file was wrong: a corrected one, for the same day
    assert history("A3") == [("leaver", "2026-12-01", None)]
    run_on("2026-12-03", "disabled")
    run_on("2026-12-04", "active")  # somebody enabled it again
    assert history("A3") == [
        ("leaver", "2026-12-01", "2026-12-03"),
        ("leaver", "2026-12-04", None),
    ]
    run_on("2026-12-04", "disabled")  # wrong again: the account was never enabled
    assert history("A3") == [("leaver", "2026-12-01", "2026-12-03")]
    assert history("E3 needs Email") == [("missing", "2026-12-01", "2026-12-02")]  # Cy has left


@needs_database
def test_a_bad_file_keeps_the_previous_report(tmp_path):
    write(tmp_path)
    run(tmp_path, DSN)
    before = results("*")
    write(tmp_path, accounts=ACCOUNTS.replace("username", "login", 1))
    with pytest.raises(psycopg.Error, match="login"):
        run(tmp_path, DSN)
    assert results("*") == before


@needs_database
@pytest.mark.parametrize(
    ("files", "message"),
    [
        ({"accounts": ACCOUNTS.splitlines()[0]}, "accounts.csv has no rows"),
        ({"accounts": ACCOUNTS.replace("A7,Email,nobody,,active,2020-01-01,,2026-12-01\n", "")},
         "has 6 rows, but had 7 last time"),
        ({"accounts": ACCOUNTS.replace("Finance ERP", "Email")}, "no accounts for Finance ERP"),
        ({"employees": EMPLOYEES.replace("E3,Cy Fox,Sales,2020-01-01,2026-12-02\n", "")},
         "has 2 rows, but had 3 last time"),
        ({"employees": EMPLOYEES.replace("E1", "e1")}, "1 ids with spaces or lowercase"),
        ({"accounts": ACCOUNTS.replace(",,2026-12-01", ",,2027-12-01")}, "2 different dates"),
        ({"accounts": ACCOUNTS.replace(",2026-12-01\n", ",2026-11-30\n")}, "the last run was for"),
    ],
)  # fmt: skip
def test_an_incomplete_file_keeps_the_previous_report(tmp_path, monkeypatch, files, message):
    write(tmp_path)
    run(tmp_path, DSN)
    before = results("*"), history("A3")
    write(tmp_path, **files)
    monkeypatch.setenv("VESTIGE_DSN", DSN)
    with pytest.raises(SystemExit, match=message):  # a message here means exit code 1
        main(["run", str(tmp_path)])
    assert (results("*"), history("A3")) == before


@needs_database
def test_a_smaller_file_can_be_allowed(tmp_path):
    write(tmp_path)
    run(tmp_path, DSN)
    write(tmp_path, accounts="\n".join(ACCOUNTS.splitlines()[:3]))
    with pytest.raises(BadExtract):
        run(tmp_path, DSN)
    assert run(tmp_path, DSN, allow_smaller=True)["matched"] == 1


def open_dashboard(monkeypatch, dsn: str) -> AppTest:
    monkeypatch.setenv("VESTIGE_DSN", dsn)
    app = AppTest.from_file(str(files("vestige") / "dashboard.py"), default_timeout=20).run()
    assert not app.exception
    return app


@needs_database
def test_dashboard_shows_and_filters_the_report(tmp_path, monkeypatch):
    write(tmp_path)
    run(tmp_path, DSN)
    app = open_dashboard(monkeypatch, DSN)
    assert [m.value for m in app.metric] == ["6", "16.7%", "6", "3"]
    details = app.dataframe[1].value
    assert details["Severity"].tolist() == ["High"] * 3 + ["Medium"] * 2 + ["Low"]
    assert app.dataframe[0].value["New"].tolist() == [1, 2, 1, 1, 1]  # the first run
    app.multiselect[0].select("orphan").run()
    assert app.dataframe[1].value["Username"].tolist() == ["ghost", "nobody"]

    # The next day, Bo's account is disabled.
    accounts = ACCOUNTS.replace(",2026-12-01\n", ",2026-12-02\n").replace(
        "bo,E2,active", "bo,E2,disabled"
    )
    write(tmp_path, accounts=accounts)
    run(tmp_path, DSN)
    kinds = open_dashboard(monkeypatch, DSN).dataframe[0].value
    assert kinds["Closed"].tolist()[0] == 1


def test_dashboard_explains_a_missing_report(monkeypatch):
    app = open_dashboard(monkeypatch, "host=/nonexistent dbname=x")
    assert "vestige run" in app.error[0].value
