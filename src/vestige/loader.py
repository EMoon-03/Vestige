"""Load a connector's data into PostgreSQL."""

from __future__ import annotations

from collections.abc import Iterable
from importlib.resources import files

from vestige.connectors import Connector, CsvConnector, Row
from vestige.tables import IAM_TABLES, TRUTH_TABLES


def load(connector: Connector, dsn: str) -> dict[str, int]:
    """Replace everything in the iam and truth schemas, in one transaction."""
    try:
        import psycopg
    except ImportError as error:
        raise SystemExit('Loading needs psycopg: pip install -e ".[db]"') from error

    counts: dict[str, int] = {}
    with psycopg.connect(dsn) as connection, connection.cursor() as cursor:
        cursor.execute((files("vestige") / "db" / "schema.sql").read_text("utf-8"))
        names = [f"iam.{t}" for t in IAM_TABLES] + [f"truth.{t}" for t in TRUTH_TABLES]
        cursor.execute(f"TRUNCATE {', '.join(names)}")

        def copy(name: str, columns: tuple[str, ...], rows: Iterable[Row]) -> None:
            counts[name] = 0
            with cursor.copy(f"COPY {name} ({', '.join(columns)}) FROM STDIN") as stream:
                for row in rows:
                    stream.write_row(row)
                    counts[name] += 1

        for table, columns in IAM_TABLES.items():
            copy(f"iam.{table}", columns, connector.rows(table))
        if isinstance(connector, CsvConnector) and connector.has_truth():
            for table, columns in TRUTH_TABLES.items():
                copy(f"truth.{table}", columns, connector.truth_rows(table))

        connection.commit()
        connection.autocommit = True
        cursor.execute(f"ANALYZE {', '.join(names)}")
    return counts
