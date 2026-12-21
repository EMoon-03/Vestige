"""Access policies, loaded from TOML."""

from __future__ import annotations

import tomllib
from dataclasses import dataclass
from importlib.resources import files
from pathlib import Path

SEVERITIES = ("critical", "high", "medium", "low")  # most severe first


@dataclass(frozen=True)
class SodRule:
    id: str
    name: str
    severity: str
    left: str
    right: str


@dataclass(frozen=True)
class AccessRule:
    id: str
    name: str
    severity: str


@dataclass(frozen=True)
class DormantRule(AccessRule):
    days: int


@dataclass(frozen=True)
class AccessPolicy:
    orphan_account: AccessRule
    former_employee: AccessRule
    dormant_access: DormantRule


def _check_severity(rule: SodRule | AccessRule) -> None:
    if rule.severity not in SEVERITIES:
        raise ValueError(f"{rule.id}: unknown severity {rule.severity!r}")


def load_sod_rules(path: Path | None = None) -> list[SodRule]:
    source = path or files("vestige") / "policies" / "sod.toml"
    rules = [SodRule(**r) for r in tomllib.loads(source.read_text("utf-8")).get("rule", [])]
    if len({r.id for r in rules}) != len(rules):
        raise ValueError("SoD rule ids must be unique")
    for rule in rules:
        _check_severity(rule)
        if rule.left == rule.right:
            raise ValueError(f"{rule.id}: left and right are the same entitlement")
    return rules


def load_access_policy(path: Path | None = None) -> AccessPolicy:
    source = path or files("vestige") / "policies" / "access.toml"
    raw = tomllib.loads(source.read_text("utf-8"))
    policy = AccessPolicy(
        AccessRule(**raw["orphan_account"]),
        AccessRule(**raw["former_employee"]),
        DormantRule(**raw["dormant_access"]),
    )
    for rule in (policy.orphan_account, policy.former_employee, policy.dormant_access):
        _check_severity(rule)
    if policy.dormant_access.days < 1:
        raise ValueError(f"{policy.dormant_access.id}: days must be at least 1")
    return policy
