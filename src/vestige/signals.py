"""The common shape for what every detector reports."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

MODEL_NAMES = {"PEER-001": "Rare among similar people", "ANOM-001": "Unusual overall"}


@dataclass(frozen=True)
class Signal:
    detector: str  # "rules", "peers" or "anomaly"
    code: str  # which rule or model, for example "SOD-001"
    object_type: str  # "account" or "assignment"
    object_id: str
    strength: float  # from 0 to 1
    reason: str  # plain language, for the reviewer

    @property
    def object(self) -> tuple[str, str]:
        return self.object_type, self.object_id


def code_names(policies: dict[str, Any]) -> dict[str, str]:
    """The name of every rule and model, from policies as stored with a run."""
    rules = [*policies["access"].values(), *policies["sod"]]
    return {rule["id"]: rule["name"] for rule in rules} | MODEL_NAMES
