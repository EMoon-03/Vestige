"""Command line entry point."""

from __future__ import annotations

import argparse
import os
from collections import Counter
from datetime import date
from pathlib import Path

from vestige.connectors import CsvConnector
from vestige.generator import generate, write_csv
from vestige.loader import load


def _generate(args: argparse.Namespace) -> None:
    dataset = generate(
        employees=args.employees, seed=args.seed, as_of=args.as_of, catalog_path=args.catalog
    )
    write_csv(dataset, args.out)
    print(f"Wrote {args.out} (snapshot {args.as_of}, seed {args.seed})\n")
    for table, rows in dataset.iam.items():
        print(f"  {table:<18}{len(rows):>10,}")
    for title, table in (("Anomaly cases", "anomalies"), ("Legitimate exceptions", "exceptions")):
        cases = Counter(kind for _, kind in {(r[0], r[1]) for r in dataset.truth[table]})
        print(f"\n{title}")
        for kind, count in sorted(cases.items()):
            note = "  (held out)" if kind in dataset.held_out else ""
            print(f"  {kind:<18}{count:>10,}{note}")
    for kind, (wanted, placed) in dataset.shortfalls.items():
        print(f"\nwarning: placed {placed} of {wanted} {kind} cases (too few suitable people)")


def _load(args: argparse.Namespace) -> None:
    if not args.dsn:
        raise SystemExit("Pass --dsn or set VESTIGE_DSN, for example postgresql:///vestige")
    for table, count in load(CsvConnector(args.directory), args.dsn).items():
        print(f"  {table:<24}{count:>10,}")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="vestige", description=__doc__)
    commands = parser.add_subparsers(required=True)

    command = commands.add_parser("generate", help="write a synthetic company as CSV files")
    command.add_argument("--employees", type=int, default=1000)
    command.add_argument("--seed", type=int, default=7)
    command.add_argument("--as-of", type=date.fromisoformat, default=date(2026, 12, 1))
    command.add_argument("--catalog", type=Path, help="use another catalog.toml")
    command.add_argument("--out", type=Path, default=Path("data/sample"))
    command.set_defaults(run=_generate)

    command = commands.add_parser(
        "load", help="load CSV files into PostgreSQL, replacing what Vestige loaded before"
    )
    command.add_argument("directory", type=Path)
    command.add_argument("--dsn", default=os.environ.get("VESTIGE_DSN"))
    command.set_defaults(run=_load)

    args = parser.parse_args(argv)
    args.run(args)


if __name__ == "__main__":
    main()
