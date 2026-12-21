"""Build a fictional company, then break it in known ways.

The generator first builds a clean company in which nobody has access they
should not have. It then injects anomalies, each recorded in the truth tables,
and legitimate exceptions that look similar but are fine.

Three properties matter for evaluation, and the tests check them:

* Every row that meets a rule's definition (no HR match, unused for 180 days,
  both sides of a SoD rule, ...) is labeled as an anomaly or an exception.
* Nothing outside the truth tables gives a label away. Ids are assigned after
  a shuffle, so injected rows are not simply the last ones.
* The same arguments always give the same data.

One person carries at most one injected case, which keeps labels unambiguous.
"""

from __future__ import annotations

import csv
import random
from collections import Counter
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path

from vestige.generator.catalog import Catalog, Department, Title, load_catalog
from vestige.generator.names import FIRST, LAST
from vestige.policy import SodRule, load_sod_rules
from vestige.tables import IAM_TABLES, TRUTH_TABLES

MIN_EMPLOYEES = 200
DORMANT_DAYS = 180
# Ordinary access was used within this many days, so it is never dormant.
MAX_IDLE_DAYS = 170


@dataclass(slots=True, eq=False)
class Grant:
    entitlement: str
    granted: date
    last_used: date | None
    uses_90d: int
    id: str = ""


@dataclass(slots=True, eq=False)
class Account:
    application: str
    username: str
    employee_ref: str | None
    type: str = "human"
    status: str = "active"
    grants: list[Grant] = field(default_factory=list)
    created: date | None = None
    id: str = ""


@dataclass(slots=True, eq=False)
class Person:
    id: str
    name: str
    username: str
    department: Department
    team: str
    title: Title
    hired: date
    role_start: date
    manager: Person | None = None
    terminated: date | None = None
    old_role: tuple[Department, str, Title] | None = None
    accounts: dict[str, Account] = field(default_factory=dict)
    has_case: bool = False

    def held(self) -> dict[str, Grant]:
        return {g.entitlement: g for a in self.accounts.values() for g in a.grants}


@dataclass
class Dataset:
    iam: dict[str, list[tuple]]
    truth: dict[str, list[tuple]]
    held_out: set[str]
    shortfalls: dict[str, tuple[int, int]]  # type -> (wanted, placed)


class _Generator:
    def __init__(
        self, employees: int, seed: int, as_of: date, catalog: Catalog, rules: list[SodRule]
    ) -> None:
        self.rng = random.Random(seed)
        self.size = employees
        self.as_of = as_of
        self.catalog = catalog
        self.settings = catalog.settings
        self.rules = rules
        self.people: list[Person] = []
        self.other_accounts: list[Account] = []  # service and orphan accounts
        self.team_entitlements: list[str] = []
        self.cases: list[tuple[str, list[Account | Grant]]] = []
        self.exceptions: list[tuple[str, str, list[Account | Grant]]] = []
        self.shortfalls: dict[str, tuple[int, int]] = {}
        self.conflicts: dict[str, set[str]] = {}
        for rule in rules:
            if missing := {rule.left, rule.right} - catalog.entitlements.keys():
                raise ValueError(f"{rule.id} uses undefined entitlements: {sorted(missing)}")
            self.conflicts.setdefault(rule.left, set()).add(rule.right)
            self.conflicts.setdefault(rule.right, set()).add(rule.left)

    # ------------------------------------------------------------ small helpers

    def days_ago(self, low: int, high: int) -> date:
        return self.as_of - timedelta(days=self.rng.randint(low, max(low, high)))

    def between(self, start: date, end: date) -> date:
        return start + timedelta(days=self.rng.randint(0, max(0, (end - start).days)))

    def usage(self, granted: date) -> tuple[date | None, int]:
        """Ordinary use: usually recent, sometimes idle for a few months."""
        if (self.as_of - granted).days < 30 and self.rng.random() < 0.3:
            return None, 0
        idle = min(int(self.rng.expovariate(1 / 14)), MAX_IDLE_DAYS)
        last = max(granted, self.as_of - timedelta(days=idle))
        if (self.as_of - last).days >= 90:
            return last, 0
        return last, max(1, min(600, int(self.rng.lognormvariate(3.3, 0.8))))

    def new_grant(self, entitlement: str, granted: date) -> Grant:
        if entitlement in self.catalog.seasonal:
            # Everyone uses seasonal access in the same yearly window.
            window = self.days_ago(300, 330)
            return Grant(entitlement, granted, window if window >= granted else None, 0)
        return Grant(entitlement, granted, *self.usage(granted))

    def give(self, person: Person, entitlement: str, granted: date) -> Grant:
        app = entitlement.split(":")[0]
        account = person.accounts.get(app)
        if account is None:
            account = person.accounts[app] = Account(app, person.username, person.id)
        grant = self.new_grant(entitlement, granted)
        account.grants.append(grant)
        return grant

    def pick_compatible(self, options: list[str], held: set[str], count: int) -> list[str]:
        """Choose entitlements not held yet that do not create a SoD conflict."""
        held = set(held)
        chosen: list[str] = []
        for option in self.rng.sample(options, len(options)):
            if len(chosen) == count:
                break
            if option not in held and not self.conflicts.get(option, set()) & held:
                chosen.append(option)
                held.add(option)
        return chosen

    # ------------------------------------------------------------ clean company

    def build_people(self) -> list[str]:
        """Create employees. Returns spare usernames for orphan accounts."""
        rng = self.rng
        spare = self.count("orphan_account")
        seen: Counter[str] = Counter()
        names = []
        for _ in range(self.size + spare):
            first, last = rng.choice(FIRST), rng.choice(LAST)
            base = f"{first[0]}{last}".lower()
            seen[base] += 1
            names.append((f"{first} {last}", base + (str(seen[base]) if seen[base] > 1 else "")))
        rng.shuffle(names)
        numbers = rng.sample(range(100_000, 100_000 + 20 * len(names)), len(names))
        self.unused_ids = [f"E{n}" for n in numbers[self.size :]]

        departments = self.catalog.departments
        total = sum(d.weight for d in departments)
        sizes = [max(2, round(self.size * d.weight / total)) for d in departments]
        sizes[sizes.index(max(sizes))] += self.size - sum(sizes)

        teams = {
            d.name: [
                f"{d.name} {n:03d}" for n in range(1, max(1, s // self.settings["team_size"]) + 1)
            ]
            for d, s in zip(departments, sizes, strict=True)
        }
        for team in (t for names_ in teams.values() for t in names_):
            self.team_entitlements += self.team_shares(team)

        index = 0
        for department, size in zip(departments, sizes, strict=True):
            leads: dict[str, Person] = {}
            for position in range(size):
                name, username = names[index]
                team = teams[department.name][position % len(teams[department.name])]
                is_lead = team not in leads
                title = (
                    department.lead
                    if is_lead
                    else rng.choices(department.titles, [t.weight for t in department.titles])[0]
                )
                hired = self.days_ago(14, 14 + int(rng.betavariate(1.2, 2.5) * 15 * 365))
                person = Person(
                    f"E{numbers[index]}", name, username, department, team, title, hired, hired
                )
                if is_lead:
                    head = next(iter(leads.values()), None)
                    person.manager = head
                    leads[team] = person
                else:
                    person.manager = leads[team]
                    if rng.random() < self.settings["terminated_rate"]:
                        person.terminated = self.days_ago(7, 730)
                        person.hired = person.role_start = person.terminated - timedelta(
                            days=rng.randint(60, 3000)
                        )
                tenure = (self.as_of - person.hired).days
                if (
                    person.terminated is None
                    and tenure > 200
                    and rng.random() < self.settings["mover_rate"]
                ):
                    old = rng.choice([d for d in departments if d is not department])
                    person.old_role = (
                        old,
                        rng.choice(teams[old.name]),
                        rng.choices(old.titles, [t.weight for t in old.titles])[0],
                    )
                    person.role_start = self.days_ago(20, min(tenure - 90, 1100))
                self.people.append(person)
                index += 1
        return [username for _, username in names[self.size :]]

    @staticmethod
    def team_shares(team: str) -> list[str]:
        slug = team.lower().replace(" ", "-")
        return [f"SHARE:{slug}-read", f"SHARE:{slug}-write"]

    def grant_roles(self) -> None:
        for person in self.people:
            end = person.terminated or self.as_of
            for entitlement in self.catalog.birthright:
                self.give(person, entitlement, person.hired)
            read, write = self.team_shares(person.team)
            for entitlement in (*person.title.always, read):
                self.give(person, entitlement, person.role_start)
            for entitlement in (*person.title.sometimes, write):
                if self.rng.random() < self.settings["optional_rate"]:
                    start = person.role_start
                    if self.rng.random() < 0.4:
                        start = self.between(start, end)
                    self.give(person, entitlement, start)

    def add_service_accounts(self) -> None:
        owners = [p for p in self.people if p.terminated is None]
        options = [e for e in self.catalog.entitlements if e not in self.catalog.seasonal]
        for number in range(1, round(self.size * self.settings["service_account_rate"]) + 1):
            entitlement = self.rng.choice(options)
            app = entitlement.split(":")[0]
            account = Account(
                app, f"svc-{app.lower()}-{number:04d}", self.rng.choice(owners).id, "service"
            )
            uses = min(20_000, int(self.rng.lognormvariate(7, 0.8)) + 1)
            account.grants.append(
                Grant(entitlement, self.days_ago(120, 2500), self.days_ago(0, 3), uses)
            )
            self.other_accounts.append(account)

    # ---------------------------------------------------------------- injection

    def count(self, kind: str) -> int:
        rate = self.settings["anomalies"].get(kind, self.settings["exceptions"].get(kind, 0))
        return max(1, round(self.size * rate)) if rate else 0

    def inject(
        self,
        kind: str,
        attempt: Callable[[Person], list[Account | Grant] | None],
        *,
        reason: str = "",
        terminated: bool = False,
    ) -> None:
        """Offer people without a case to `attempt` until enough cases exist.

        `attempt` returns the affected rows, or None (changing nothing) if the
        person is unsuitable.
        """
        wanted = placed = self.count(kind)
        for person in self.rng.sample(self.people, len(self.people)):
            if not placed:
                break
            if person.has_case or (person.terminated is not None) != terminated:
                continue
            if rows := attempt(person):
                person.has_case = True
                placed -= 1
                if reason:
                    self.exceptions.append((kind, reason, rows))
                else:
                    self.cases.append((kind, rows))
        if placed:
            self.shortfalls[kind] = (wanted, wanted - placed)

    def foreign(self, person: Person) -> list[str]:
        """Entitlements no title in the person's current or previous department has."""
        own = set(person.department.entitlements)
        if person.old_role:
            own |= person.old_role[0].entitlements
        return [
            e for e in self.catalog.entitlements if e not in own and e not in self.catalog.seasonal
        ]

    def tenure_in_role(self, person: Person) -> int:
        return (self.as_of - person.role_start).days

    def leaver_account(self, person: Person) -> list[Account | Grant] | None:
        apps = [a for a in person.accounts.values() if a.application != "SHARE"]
        apps = [
            a for a in apps if not any(g.entitlement in self.catalog.seasonal for g in a.grants)
        ]
        kept = self.rng.sample(apps, self.rng.randint(1, min(3, len(apps))))
        for account in kept:
            account.status = "kept"  # close_leavers turns this back into "active"
        return list(kept)

    def close_leavers(self) -> None:
        """Offboard everyone who left, except for the accounts injected above."""
        for person in self.people:
            if person.terminated is None:
                continue
            for account in person.accounts.values():
                account.created = min(g.granted for g in account.grants)
                if account.status == "kept":
                    account.status = "active"
                else:
                    account.status = "disabled"
                    account.grants.clear()

    def transfer_leftover(self, person: Person) -> list[Account | Grant] | None:
        if person.old_role is None:
            return None
        _, team, title = person.old_role
        options = [
            e
            for e in (*title.always, *title.sometimes, *self.team_shares(team))
            if e not in person.department.entitlements and e not in self.catalog.seasonal
        ]
        chosen = self.pick_compatible(options, set(person.held()), self.rng.randint(1, 4))
        last_day = person.role_start - timedelta(days=1)
        return [self.give(person, e, self.between(person.hired, last_day)) for e in chosen]

    def privilege_creep(self, person: Person) -> list[Account | Grant] | None:
        if self.tenure_in_role(person) < 3 * 365:
            return None
        chosen = self.pick_compatible(
            self.foreign(person), set(person.held()), self.rng.randint(4, 7)
        )
        start = person.role_start + timedelta(days=180)
        return [
            self.give(person, e, self.between(start, self.as_of - timedelta(days=30)))
            for e in chosen
        ]

    def dormant_access(self, person: Person) -> list[Account | Grant] | None:
        options = [
            g
            for e, g in person.held().items()
            if e not in self.catalog.birthright
            and e not in self.catalog.seasonal
            and (self.as_of - g.granted).days > DORMANT_DAYS + 60
        ]
        if not options:
            return None
        chosen = self.rng.sample(options, self.rng.randint(1, min(3, len(options))))
        for grant in chosen:
            age = (self.as_of - grant.granted).days
            never_used = self.rng.random() < 0.15
            grant.last_used = None if never_used else self.days_ago(DORMANT_DAYS + 1, min(age, 900))
            grant.uses_90d = 0
        return list(chosen)

    def sod_conflict(self, person: Person) -> list[Account | Grant] | None:
        held = person.held()
        pairs = [
            (r.left, r.right) if r.left in held else (r.right, r.left)
            for r in self.rules
            if (r.left in held) != (r.right in held)
        ]
        # Adding the second entitlement must complete one rule, not two.
        pairs = [(a, b) for a, b in pairs if len(self.conflicts[b] & held.keys()) == 1]
        if not pairs or self.tenure_in_role(person) < 60:
            return None
        existing, added = self.rng.choice(pairs)
        granted = self.between(person.role_start, self.as_of - timedelta(days=15))
        return [held[existing], self.give(person, added, granted)]

    def peer_outlier(self, person: Person) -> list[Account | Grant] | None:
        if self.tenure_in_role(person) < 60:
            return None
        want_privileged = self.rng.random() < 0.7
        options = [
            e for e in self.foreign(person) if self.catalog.entitlements[e] == want_privileged
        ]
        chosen = self.pick_compatible(options, set(person.held()), 1)
        end = self.as_of - timedelta(days=30)
        return [self.give(person, e, self.between(person.role_start, end)) for e in chosen]

    def grant_burst(self, person: Person) -> list[Account | Grant] | None:
        """Several grants at once, long after joining, all normal for the department."""
        if self.tenure_in_role(person) < 365:
            return None
        options = sorted(person.department.entitlements - self.catalog.seasonal)
        chosen = self.pick_compatible(options, set(person.held()), self.rng.randint(4, 6))
        if len(chosen) < 4:
            return None
        day = self.days_ago(10, 120)
        return [self.give(person, e, day + timedelta(days=self.rng.randint(0, 1))) for e in chosen]

    def usage_spike(self, person: Person) -> list[Account | Grant] | None:
        """One entitlement used far more than a person normally would."""
        options = [
            g
            for e, g in person.held().items()
            if e not in self.catalog.birthright and g.uses_90d > 0
        ]
        if not options:
            return None
        grant = self.rng.choice(options)
        grant.uses_90d = self.rng.randint(900, 4000)
        return [grant]

    def project_loan(self, person: Person) -> list[Account | Grant] | None:
        if self.tenure_in_role(person) < 120:
            return None
        want_privileged = self.rng.random() < 0.15
        options = [
            e for e in self.foreign(person) if self.catalog.entitlements[e] == want_privileged
        ]
        chosen = self.pick_compatible(options, set(person.held()), self.rng.randint(1, 2))
        day = self.days_ago(5, 100)
        return [self.give(person, e, day) for e in chosen]

    def label_seasonal(self) -> None:
        for person in self.people:
            rows = [
                g
                for e, g in person.held().items()
                if e in self.catalog.seasonal
                and (self.as_of - (g.last_used or g.granted)).days >= DORMANT_DAYS
            ]
            if rows:
                self.exceptions.append(("seasonal_access", "Used once a year", rows))

    def add_orphans(self, usernames: list[str]) -> None:
        apps = sorted(
            {e.split(":")[0] for e in self.catalog.entitlements if e not in self.catalog.seasonal}
        )
        for username, unused_id in zip(usernames, self.unused_ids, strict=True):
            app = self.rng.choice(apps)
            options = [
                e
                for e in self.catalog.entitlements
                if e.startswith(f"{app}:") and e not in self.catalog.seasonal
            ]
            # Half point at an employee id HR does not know, half at nobody.
            account = Account(app, username, unused_id if self.rng.random() < 0.5 else None)
            granted = self.days_ago(60, 2000)
            for entitlement in self.pick_compatible(options, set(), self.rng.randint(1, 3)):
                account.grants.append(self.new_grant(entitlement, granted))
            self.other_accounts.append(account)
            self.cases.append(("orphan_account", [account]))

    # ------------------------------------------------------------------- output

    def run(self) -> Dataset:
        orphan_usernames = self.build_people()
        self.grant_roles()
        self.add_service_accounts()

        self.inject("leaver_account", self.leaver_account, terminated=True)
        self.close_leavers()
        # Types that few people qualify for go first.
        self.inject("transfer_leftover", self.transfer_leftover)
        self.inject("sod_conflict", self.sod_conflict)
        self.inject("approved_sod", self.sod_conflict, reason="Small team, reviewed monthly")
        self.inject("privilege_creep", self.privilege_creep)
        self.inject("grant_burst", self.grant_burst)
        self.inject("dormant_access", self.dormant_access)
        self.inject("usage_spike", self.usage_spike)
        self.inject("peer_outlier", self.peer_outlier)
        self.inject("project_loan", self.project_loan, reason="Temporary cross-team project")
        self.label_seasonal()
        self.add_orphans(orphan_usernames)
        return self.export()

    def export(self) -> Dataset:
        catalog = self.catalog
        accounts = [a for p in self.people for a in p.accounts.values()] + self.other_accounts
        self.rng.shuffle(accounts)
        for number, account in enumerate(accounts, start=1):
            account.id = f"A{number:08d}"
            if account.created is None:
                account.created = min(g.granted for g in account.grants)
        grants = [(a, g) for a in accounts for g in a.grants]
        self.rng.shuffle(grants)
        for number, (_, grant) in enumerate(grants, start=1):
            grant.id = f"G{number:09d}"

        entitlements = {**catalog.entitlements, **dict.fromkeys(self.team_entitlements, False)}
        iam = {
            "snapshot": [(self.as_of,)],
            "employees": sorted(
                (
                    p.id, p.name, f"{p.username}@example.com", p.department.name, p.team,
                    p.title.name, p.manager.id if p.manager else None,
                    "terminated" if p.terminated else "active", p.hired, p.terminated,
                )
                for p in self.people
            ),
            "lifecycle_events": [
                (f"L{n:08d}", *event)
                for n, event in enumerate(sorted(self.events(), key=lambda e: (e[2], e[0])), 1)
            ],
            "applications": catalog.applications,
            "entitlements": [
                (e, *e.split(":", 1), str(privileged).lower())
                for e, privileged in entitlements.items()
            ],
            "accounts": [
                (a.id, a.application, a.username, a.employee_ref, a.type, a.status, a.created)
                for a in accounts
            ],
            "assignments": [
                (g.id, a.id, g.entitlement, g.granted, g.last_used, g.uses_90d) for a, g in grants
            ],
        }  # fmt: skip

        def labels(cases: list, extra: Callable) -> Iterator[tuple]:
            seen: Counter[str] = Counter()
            for kind, *rest, rows in cases:
                seen[kind] += 1
                for row in rows:
                    object_type = "account" if isinstance(row, Account) else "assignment"
                    yield (f"{kind}-{seen[kind]:05d}", kind, object_type, row.id, extra(kind, rest))

        held_out = catalog.held_out
        truth = {
            "anomalies": list(labels(self.cases, lambda kind, _: str(kind in held_out).lower())),
            "exceptions": list(labels(self.exceptions, lambda _, rest: rest[0])),
        }
        return Dataset(iam, truth, held_out, self.shortfalls)

    def events(self) -> Iterator[tuple]:
        for p in self.people:
            current = (p.department.name, p.title.name)
            first = (p.old_role[0].name, p.old_role[2].name) if p.old_role else current
            yield (p.id, "joiner", p.hired, None, None, *first)
            if p.old_role:
                yield (p.id, "mover", p.role_start, *first, *current)
            if p.terminated:
                yield (p.id, "leaver", p.terminated, *current, None, None)


def generate(
    employees: int = 1000,
    seed: int = 7,
    as_of: date = date(2026, 12, 1),
    catalog_path: Path | None = None,
    policy_path: Path | None = None,
) -> Dataset:
    if employees < MIN_EMPLOYEES:
        raise ValueError(f"employees must be at least {MIN_EMPLOYEES}")
    catalog, rules = load_catalog(catalog_path), load_sod_rules(policy_path)
    return _Generator(employees, seed, as_of, catalog, rules).run()


def write_csv(dataset: Dataset, directory: Path) -> None:
    for folder, tables, columns in (
        (directory, dataset.iam, IAM_TABLES),
        (directory / "truth", dataset.truth, TRUTH_TABLES),
    ):
        folder.mkdir(parents=True, exist_ok=True)
        for table, rows in tables.items():
            with (folder / f"{table}.csv").open("w", newline="", encoding="utf-8") as handle:
                writer = csv.writer(handle, lineterminator="\n")
                writer.writerow(columns[table])
                writer.writerows(rows)
