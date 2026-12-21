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
class TransferRule(AccessRule):
    max_department_share: float


@dataclass(frozen=True)
class AccessPolicy:
    orphan_account: AccessRule
    former_employee: AccessRule
    dormant_access: DormantRule
    transfer_leftover: TransferRule

    @property
    def rules(self) -> list[AccessRule]:
        return [
            self.orphan_account,
            self.former_employee,
            self.dormant_access,
            self.transfer_leftover,
        ]


@dataclass(frozen=True)
class ScoringPolicy:
    """See policies/scoring.toml for what each number means."""

    points: dict[str, float]
    levels: dict[str, float]
    severity: dict[str, float]
    min_peers: int
    min_peer_score: float
    anomaly_flag_share: float
    anomaly_trees: int
    anomaly_seed: int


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
        TransferRule(**raw["transfer_leftover"]),
    )
    for rule in policy.rules:
        _check_severity(rule)
    if policy.dormant_access.days < 1:
        raise ValueError(f"{policy.dormant_access.id}: days must be at least 1")
    return policy


def load_scoring_policy(path: Path | None = None) -> ScoringPolicy:
    source = path or files("vestige") / "policies" / "scoring.toml"
    raw = tomllib.loads(source.read_text("utf-8"))
    policy = ScoringPolicy(
        points=raw["points"],
        levels=raw["levels"],
        severity=raw["severity"],
        min_peers=raw["peers"]["min_peers"],
        min_peer_score=raw["peers"]["min_score"],
        anomaly_flag_share=raw["anomaly"]["flag_share"],
        anomaly_trees=raw["anomaly"]["trees"],
        anomaly_seed=raw["anomaly"]["seed"],
    )
    if policy.points.keys() != {"rules", "peers", "anomaly", "sensitivity"}:
        raise ValueError("points must be set for rules, peers, anomaly and sensitivity")
    if sum(policy.points.values()) != 100 or min(policy.points.values()) < 0:
        raise ValueError("points must not be negative and must add up to 100")
    if policy.levels.keys() != {"high", "medium"}:
        raise ValueError("levels must be set for exactly high and medium")
    if not 0 < policy.levels["medium"] < policy.levels["high"] <= 100:
        raise ValueError("levels must satisfy 0 < medium < high <= 100")
    if policy.severity.keys() != set(SEVERITIES):
        raise ValueError(f"severity must be set for exactly {', '.join(SEVERITIES)}")
    if policy.min_peers < 1:
        raise ValueError("min_peers must be at least 1")
    if not 0 < policy.anomaly_flag_share < 1:
        raise ValueError("flag_share must be between 0 and 1")
    return policy
