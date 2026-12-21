"""Measure the newest run against the labels. Only this module reads `truth`.

Held-out anomaly types are left out completely: their rows count neither as
hits nor as mistakes. They are scored once, after all tuning has stopped.
"""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING

from vestige.store import fingerprint

if TYPE_CHECKING:
    from psycopg import Connection

Object = tuple[str, str]  # object type and id


@dataclass(frozen=True)
class Label:
    case_id: str
    kind: str
    object: Object


@dataclass(frozen=True)
class Count:
    found: int
    total: int

    @property
    def share(self) -> float:
        return self.found / self.total if self.total else math.nan


@dataclass(frozen=True)
class Evaluation:
    precision: Count  # flagged items that are real problems
    precision_by_code: dict[str, Count]
    precision_at: dict[int, Count]
    recall_by_case: dict[str, Count]  # a case is found when any of its rows is flagged
    recall_by_row: dict[str, Count]
    cases_in_top: Count  # cases found in the first 5% of the queue
    flagged_exceptions: dict[str, Count]  # legitimate access that was flagged


def evaluate(
    queue: Sequence[tuple[Object, set[str]]],
    anomalies: Sequence[Label],
    exceptions: Sequence[Label],
    held_out: set[Object],
    ks: Sequence[int] = (25, 50, 100),
) -> Evaluation:
    """`queue` holds each flagged object with the codes that flagged it, riskiest first."""
    queue = [entry for entry in queue if entry[0] not in held_out]
    order = [key for key, _ in queue]
    flagged = set(order)
    problems = {label.object for label in anomalies}

    def hits(objects: Sequence[Object]) -> Count:
        return Count(sum(key in problems for key in objects), len(objects))

    def cases_found(labels: Sequence[Label], within: set[Object]) -> Count:
        found = {label.case_id for label in labels if label.object in within}
        return Count(len(found), len({label.case_id for label in labels}))

    def by_kind(labels: Sequence[Label]) -> dict[str, list[Label]]:
        groups: defaultdict[str, list[Label]] = defaultdict(list)
        for label in labels:
            groups[label.kind].append(label)
        return dict(sorted(groups.items()))

    by_code: defaultdict[str, list[Object]] = defaultdict(list)
    for key, codes in queue:
        for code in codes:
            by_code[code].append(key)

    return Evaluation(
        precision=hits(order),
        precision_by_code={code: hits(keys) for code, keys in sorted(by_code.items())},
        precision_at={k: hits(order[:k]) for k in ks if k <= len(order)},
        recall_by_case={k: cases_found(v, flagged) for k, v in by_kind(anomalies).items()},
        recall_by_row={
            kind: Count(sum(label.object in flagged for label in labels), len(labels))
            for kind, labels in by_kind(anomalies).items()
        },
        cases_in_top=cases_found(anomalies, set(order[: math.ceil(len(order) * 0.05)])),
        flagged_exceptions={k: cases_found(v, flagged) for k, v in by_kind(exceptions).items()},
    )


def evaluate_latest_run(connection: Connection) -> Evaluation:
    run = connection.execute(
        "SELECT run_id, fingerprint FROM review.runs ORDER BY run_id DESC LIMIT 1"
    ).fetchone()
    if run is None:
        raise ValueError("there is no run to evaluate: run `vestige analyze` first")
    run_id, analyzed = run
    if analyzed != fingerprint(connection):
        raise ValueError("the data changed since the newest run: run `vestige analyze` again")

    queue = [
        ((kind, object_id), set(codes))
        for kind, object_id, codes in connection.execute(
            "SELECT i.object_type, i.object_id, array_agg(f.code) FROM review.items i "
            "JOIN review.findings f USING (run_id, object_type, object_id) "
            "WHERE run_id = %s GROUP BY i.object_type, i.object_id, i.position ORDER BY i.position",
            (run_id,),
        )
    ]
    labels = "SELECT case_id, anomaly_type, object_type, object_id FROM truth.anomalies"
    anomalies = connection.execute(f"{labels} WHERE NOT held_out").fetchall()
    held_out = connection.execute(f"{labels} WHERE held_out").fetchall()
    exceptions = connection.execute(
        "SELECT case_id, exception_type, object_type, object_id FROM truth.exceptions"
    ).fetchall()
    return evaluate(
        queue,
        [Label(case, kind, (t, i)) for case, kind, t, i in anomalies],
        [Label(case, kind, (t, i)) for case, kind, t, i in exceptions],
        {(t, i) for _, _, t, i in held_out},
    )
