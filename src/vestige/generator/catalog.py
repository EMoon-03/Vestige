"""The fictional company's definition, read from catalog.toml."""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from importlib.resources import files
from pathlib import Path

ANOMALY_TYPES = {
    "orphan_account", "leaver_account", "transfer_leftover", "privilege_creep",
    "dormant_access", "sod_conflict", "peer_outlier", "grant_burst", "usage_spike",
}  # fmt: skip


@dataclass(frozen=True)
class Title:
    name: str
    always: tuple[str, ...]
    sometimes: tuple[str, ...]
    weight: float = 1.0


@dataclass(frozen=True)
class Department:
    name: str
    weight: float
    lead: Title
    titles: tuple[Title, ...]
    entitlements: frozenset[str]  # everything any title here can have, plus birthright


@dataclass
class Catalog:
    settings: dict
    applications: list[tuple[str, str, str]]
    entitlements: dict[str, bool] = field(default_factory=dict)  # id -> privileged
    seasonal: set[str] = field(default_factory=set)
    departments: list[Department] = field(default_factory=list)

    @property
    def birthright(self) -> list[str]:
        return self.settings["birthright"]

    @property
    def held_out(self) -> set[str]:
        return set(self.settings["evaluation"]["held_out"])


def _title(raw: dict) -> Title:
    return Title(raw["title"], tuple(raw["always"]), tuple(raw["sometimes"]), raw.get("weight", 1))


def load_catalog(path: Path | None = None) -> Catalog:
    source = path or files("vestige") / "generator" / "catalog.toml"
    raw = tomllib.loads(source.read_text("utf-8"))
    applications = raw.pop("application")
    departments = raw.pop("department")
    catalog = Catalog(raw, [(a["id"], a["name"], a["criticality"]) for a in applications])

    for app in applications:
        for kind in ("entitlements", "privileged", "seasonal"):
            for name in app.get(kind, []):
                catalog.entitlements[f"{app['id']}:{name}"] = kind == "privileged"
                if kind == "seasonal":
                    catalog.seasonal.add(f"{app['id']}:{name}")

    for dept in departments:
        lead = _title(dept["lead"])
        titles = tuple(_title(t) for t in dept["title"])
        used = {e for t in (lead, *titles) for e in (*t.always, *t.sometimes)}
        catalog.departments.append(
            Department(
                dept["name"], dept["weight"], lead, titles, frozenset(used | set(raw["birthright"]))
            )
        )

    used = {e for d in catalog.departments for e in d.entitlements}
    if unknown := used - catalog.entitlements.keys():
        raise ValueError(f"catalog uses undefined entitlements: {sorted(unknown)}")
    if unknown := (raw["anomalies"].keys() | catalog.held_out) - ANOMALY_TYPES:
        raise ValueError(f"unknown anomaly types: {sorted(unknown)}")
    return catalog
