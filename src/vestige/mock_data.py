"""Generate a fictional company as three CSV files, with known problems in it.

It starts with a company where HR and the applications agree, then breaks a few
accounts on purpose. It returns what it broke, so tests can check that the
reconciliation finds exactly that.
"""

from __future__ import annotations

import csv
import random
from datetime import date, timedelta
from pathlib import Path

from vestige.names import FIRST, LAST

TODAY = date(2026, 12, 1)
APPLICATIONS = {
    "Email": None,  # None = everyone needs it
    "VPN": None,
    "Finance ERP": "Finance",
    "Payroll": "Human Resources",
    "CRM": "Sales",
    "Code Repository": "Engineering",
    "Support Desk": "Support",
    "Campaign Manager": "Marketing",
}
DEPARTMENTS = [department for department in APPLICATIONS.values() if department]

# How many people per 1,000 get each problem.
RATES = {"leaver": 10, "orphan": 8, "wrong_department": 15, "unused": 20, "missing": 6}


def generate(
    directory: Path, employees: int = 1000, seed: int = 7, next_month: bool = False
) -> list[tuple[str, ...]]:
    """Write the files. Returns every planted problem, as
    (issue, application, employee id, username). A missing account has no username.

    With `next_month`, it is the same company 30 days later: half of the problems were
    dealt with, and some people have left whose accounts nobody disabled.

    The same arguments always give the same files.
    """
    rng = random.Random(seed)

    def days_ago(low: int, high: int) -> date:
        return TODAY - timedelta(days=rng.randint(low, high))

    people = []
    for number in range(employees):
        hired = days_ago(200, 4000)
        people.append(
            {
                "employee_id": f"E{10_000 + number}",
                "full_name": f"{rng.choice(FIRST)} {rng.choice(LAST)}",
                "department": rng.choice(DEPARTMENTS),
                "hire_date": hired,
                "termination_date": None,
            }
        )

    accounts = []

    def add_account(person: dict, application: str) -> dict:
        first, last = person["full_name"].lower().split()
        account = {
            "account_id": "",
            "application": application,
            "username": f"{first[0]}{last}{person['employee_id'][-3:]}",
            "employee_id": person["employee_id"],
            "status": "active",
            "created_on": person["hire_date"],
            "last_login_on": days_ago(0, 60),
            "extracted_on": TODAY,
        }
        accounts.append(account)
        return account

    # A company without problems: everyone has exactly what their department needs.
    owned = {
        person["employee_id"]: [
            add_account(person, application)
            for application, department in APPLICATIONS.items()
            if department in (None, person["department"])
        ]
        for person in people
    }

    # Pick different people for each problem, so that no account has two.
    shuffled = iter(rng.sample(people, len(people)))

    def pick(per_thousand: int) -> list[dict]:
        return [next(shuffled) for _ in range(max(1, employees * per_thousand // 1000))]

    planted = []

    def plant(issue: str, account: dict) -> None:
        planted.append((issue, account))

    for person in pick(RATES["leaver"]):
        person["termination_date"] = days_ago(5, 150)
        for account in owned[person["employee_id"]]:
            account["status"] = "disabled"
        forgotten = rng.choice(owned[person["employee_id"]])
        forgotten["status"] = "active"
        plant("leaver", forgotten)
    for number, person in enumerate(pick(RATES["orphan"])):
        account = add_account(person, rng.choice(list(APPLICATIONS)))
        account["username"] = f"unknown{number}"
        # Half have an id that comes after the last real one, and half have none.
        account["employee_id"] = f"E{10_000 + employees + number}" if number % 2 else None
        plant("orphan", account)
    for person in pick(RATES["wrong_department"]):
        old = rng.choice([d for d in DEPARTMENTS if d != person["department"]])
        application = next(name for name, serves in APPLICATIONS.items() if serves == old)
        plant("wrong_department", add_account(person, application))
    for person in pick(RATES["unused"]):
        account = rng.choice(owned[person["employee_id"]])
        # A quarter was never used at all. Everyone was hired at least 200 days ago.
        account["last_login_on"] = None if rng.random() < 0.25 else days_ago(180, 199)
        plant("unused", account)
    for person in pick(RATES["missing"]):
        account = rng.choice(owned[person["employee_id"]])
        accounts.remove(account)
        plant("missing", account)

    # Ordinary things that look like problems but are not.
    for person in pick(40):  # left, and every account was disabled in time
        person["termination_date"] = days_ago(5, 150)
        for account in owned[person["employee_id"]]:
            account["status"] = "disabled"
    resigned = pick(5)
    for person in resigned:  # resigned, but still works here
        person["termination_date"] = TODAY + timedelta(days=rng.randint(1, 60))
    for person in pick(10):  # just under the limit
        owned[person["employee_id"]][0]["last_login_on"] = days_ago(170, 179)
    for person in pick(20):  # the id was typed carelessly
        account = rng.choice(owned[person["employee_id"]])
        account["employee_id"] = rng.choice([" {}", "{} "]).format(person["employee_id"].lower())

    # Number the accounts last, in random order, so that ids do not give problems away.
    rng.shuffle(accounts)
    for number, account in enumerate(accounts, start=1):
        account["account_id"] = f"A{number:06d}"

    if next_month:
        today = TODAY + timedelta(days=30)
        idle = {account["account_id"] for issue, account in planted if issue == "unused"}
        for account in accounts:
            account["extracted_on"] = today
            if account["status"] == "active" and account["account_id"] not in idle:
                account["last_login_on"] += timedelta(days=30)
        for issue, account in planted[::2]:
            if issue == "missing":
                account |= {"account_id": f"A{len(accounts) + 1:06d}", "extracted_on": today}
                account |= {"created_on": today, "last_login_on": today}
                accounts.append(account)
            elif issue == "unused":
                account["last_login_on"] = today
            else:
                account["status"] = "disabled"
        planted = planted[1::2]
        for person in resigned:
            if person["termination_date"] <= today:
                for account in owned[person["employee_id"]]:
                    plant("leaver", account)

    applications = [{"application": a, "department": d} for a, d in APPLICATIONS.items()]
    directory.mkdir(parents=True, exist_ok=True)
    for name, rows in (
        ("employees", people),
        ("applications", applications),
        ("accounts", accounts),
    ):
        with (directory / f"{name}.csv").open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)
    return [
        (
            issue,
            account["application"],
            (account["employee_id"] or "").strip().upper(),
            "" if issue == "missing" else account["username"],
        )
        for issue, account in planted
    ]
