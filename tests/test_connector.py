from __future__ import annotations

import pytest

from vestige.connectors import CsvConnector
from vestige.generator import generate, write_csv
from vestige.tables import IAM_TABLES, TRUTH_TABLES


def as_text(rows):
    return [tuple(None if v is None else str(v) for v in row) for row in rows]


def test_csv_round_trip(tmp_path):
    dataset = generate(employees=300)
    write_csv(dataset, tmp_path)
    connector = CsvConnector(tmp_path)
    assert connector.has_truth()
    for table in IAM_TABLES:
        assert list(connector.rows(table)) == as_text(dataset.iam[table])
    for table in TRUTH_TABLES:
        assert list(connector.truth_rows(table)) == as_text(dataset.truth[table])


def test_wrong_header_is_an_error(tmp_path):
    (tmp_path / "applications.csv").write_text("id,name\nX,Y\n")
    with pytest.raises(ValueError, match="expected columns"):
        list(CsvConnector(tmp_path).rows("applications"))


def test_short_row_is_an_error(tmp_path):
    (tmp_path / "applications.csv").write_text("application_id,name,criticality\nERP,Finance\n")
    with pytest.raises(ValueError, match=":2: expected 3 fields"):
        list(CsvConnector(tmp_path).rows("applications"))
