from __future__ import annotations

from types import SimpleNamespace

import pytest

from vestige.generator import Dataset, generate
from vestige.tables import IAM_TABLES, TRUTH_TABLES


@pytest.fixture(scope="session", params=[7, 21])
def dataset(request) -> Dataset:
    return generate(employees=3000, seed=request.param)


@pytest.fixture(scope="session")
def data(dataset) -> SimpleNamespace:
    """The dataset with rows as dicts, so tests can use column names."""
    columns = IAM_TABLES | TRUTH_TABLES
    return SimpleNamespace(
        **{
            table: [dict(zip(columns[table], row, strict=True)) for row in rows]
            for table, rows in (dataset.iam | dataset.truth).items()
        }
    )
