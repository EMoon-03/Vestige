"""A small example with numbers that can be checked by hand."""

from __future__ import annotations

from vestige.evaluation import Count, Label, evaluate


def obj(object_id):
    return ("assignment", object_id)


def test_hand_checked_example():
    queue = [
        (obj("held out"), {"PEER"}),  # left out: neither a hit nor a mistake
        (obj("a1"), {"RULE", "PEER"}),
        (obj("exception"), {"RULE"}),
        (obj("b1"), {"PEER"}),
        (obj("ordinary"), {"PEER"}),
    ]
    anomalies = [
        Label("case-a", "sod", obj("a1")),
        Label("case-a", "sod", obj("a2")),  # missed, but the case is still found
        Label("case-b", "creep", obj("b1")),
        Label("case-c", "creep", obj("c1")),  # missed completely
    ]
    exceptions = [Label("fine", "loan", obj("exception")), Label("fine-2", "loan", obj("x"))]
    result = evaluate(queue, anomalies, exceptions, {obj("held out")}, ks=(1, 2, 100))

    assert result.precision == Count(2, 4)
    assert result.precision_by_code == {"PEER": Count(2, 3), "RULE": Count(1, 2)}
    assert result.precision_at == {1: Count(1, 1), 2: Count(1, 2)}
    assert result.recall_by_case == {"creep": Count(1, 2), "sod": Count(1, 1)}
    assert result.recall_by_row == {"creep": Count(1, 2), "sod": Count(1, 2)}
    assert result.cases_in_top == Count(1, 3)  # 5% of 4 items, rounded up, is 1 item
    assert result.flagged_exceptions == {"loan": Count(1, 2)}
    assert result.precision.share == 0.5
