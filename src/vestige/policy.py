"""Separation-of-duties policy, loaded from TOML."""

from __future__ import annotations

import tomllib
from dataclasses import dataclass
from importlib.resources import files
from pathlib import Path


@dataclass(frozen=True)
class SodRule:
    id: str
    name: str
    severity: str
    left: str
    right: str


def load_sod_rules(path: Path | None = None) -> list[SodRule]:
    source = path or files("vestige") / "policies" / "sod.toml"
    rules = [SodRule(**r) for r in tomllib.loads(source.read_text("utf-8")).get("rule", [])]
    if len({r.id for r in rules}) != len(rules):
        raise ValueError("SoD rule ids must be unique")
    for rule in rules:
        if rule.left == rule.right:
            raise ValueError(f"{rule.id}: left and right are the same entitlement")
    return rules
