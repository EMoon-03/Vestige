"""The common shape for what every detector reports."""

from __future__ import annotations

from dataclasses import dataclass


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
