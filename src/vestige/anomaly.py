"""Isolation Forest: access that is unusual overall, for reasons no rule names.

The model splits the data at random. Unusual rows end up alone after few
splits, so a short path means a high score.
"""

from __future__ import annotations

import pandas as pd
from sklearn.ensemble import IsolationForest

from vestige.features import Features
from vestige.policy import ScoringPolicy
from vestige.signals import Signal

CODE = "ANOM-001"


def anomalies(features: Features, policy: ScoringPolicy) -> list[Signal]:
    rows = features.assignments[features.context["current_employee"]]
    if rows.empty:
        return []
    model = IsolationForest(n_estimators=policy.anomaly_trees, random_state=policy.anomaly_seed)
    # No feature is ever negative, so -1 keeps "unknown" apart from every real value.
    inputs = rows.fillna(-1)
    normality = pd.Series(model.fit(inputs).score_samples(inputs), index=rows.index)
    rank = normality.rank(ascending=False, pct=True)  # 1.0 is the most unusual row
    cutoff = 1 - policy.anomaly_flag_share
    return [
        Signal(
            "anomaly",
            CODE,
            "assignment",
            assignment_id,
            min(1.0, (value - cutoff) / policy.anomaly_flag_share),
            _explain(rows.loc[assignment_id], features.context.loc[assignment_id]),
        )
        for assignment_id, value in rank[rank > cutoff].items()
    ]


def _explain(row: pd.Series, context: pd.Series) -> str:
    """The model gives no reasons of its own, so state the facts it was shown."""
    facts = [f"granted {row['days_since_grant']:.0f} days ago"]
    facts.append(
        "never used" if row["never_used"] else f"last used {row['days_idle']:.0f} days ago"
    )
    if pd.notna(row["department_share"]):
        facts.append(f"held by {row['department_share']:.0%} of others in {context['department']}")
    if row["privileged"]:
        facts.append("privileged")
    return (
        f"{context['entitlement_id']} is among the most unusual access overall: {', '.join(facts)}."
    )
