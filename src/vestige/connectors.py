"""Where identity data comes from.

A connector yields rows for the tables in `vestige.tables`. The loader only
knows this interface, so a new source (SCIM, a directory export) needs a new
connector and nothing else.
"""

from __future__ import annotations

import csv
from collections.abc import Iterator
from pathlib import Path
from typing import Protocol

from vestige.tables import IAM_TABLES, TRUTH_TABLES

Row = tuple[str | None, ...]


class Connector(Protocol):
    def rows(self, table: str) -> Iterator[Row]:
        """Yield rows of an `iam` table in the column order of IAM_TABLES."""
        ...


class CsvConnector:
    """Reads a directory of CSV files, one per table. Empty fields are NULL."""

    def __init__(self, directory: Path) -> None:
        self.directory = Path(directory)

    def rows(self, table: str) -> Iterator[Row]:
        return self._read(self.directory / f"{table}.csv", IAM_TABLES[table])

    def has_truth(self) -> bool:
        return (self.directory / "truth").is_dir()

    def truth_rows(self, table: str) -> Iterator[Row]:
        return self._read(self.directory / "truth" / f"{table}.csv", TRUTH_TABLES[table])

    @staticmethod
    def _read(path: Path, columns: tuple[str, ...]) -> Iterator[Row]:
        with path.open(newline="", encoding="utf-8") as handle:
            reader = csv.reader(handle)
            header = tuple(next(reader, ()))
            if header != columns:
                raise ValueError(f"{path}: expected columns {columns}, found {header}")
            for number, row in enumerate(reader, start=2):
                if len(row) != len(columns):
                    raise ValueError(
                        f"{path}:{number}: expected {len(columns)} fields, found {len(row)}"
                    )
                yield tuple(value or None for value in row)
