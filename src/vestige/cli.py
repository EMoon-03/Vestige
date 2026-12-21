"""Command line entry point."""

from __future__ import annotations

import argparse
import csv
import os
import subprocess
import sys
from collections import Counter
from dataclasses import asdict, astuple, fields
from datetime import date
from importlib.resources import files
from pathlib import Path
from typing import TYPE_CHECKING

from vestige.connectors import CsvConnector
from vestige.database import connect
from vestige.generator import generate, write_csv
from vestige.loader import load
from vestige.policy import load_access_policy, load_sod_rules
from vestige.rules import Finding, run_checks

if TYPE_CHECKING:
    from vestige.evaluation import Count

# The analysis libraries are optional, so commands that need them import them.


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


def _dsn(args: argparse.Namespace) -> str:
    if not args.dsn:
        raise SystemExit("Pass --dsn or set VESTIGE_DSN, for example postgresql:///vestige")
    return args.dsn


def _load(args: argparse.Namespace) -> None:
    for table, count in load(CsvConnector(args.directory), _dsn(args)).items():
        print(f"  {table:<24}{count:>10,}")


def _check(args: argparse.Namespace) -> None:
    policy, sod_rules = load_access_policy(args.policy), load_sod_rules(args.sod_policy)
    with connect(_dsn(args)) as connection:
        findings = run_checks(connection, policy, sod_rules)

    counts = Counter(f.rule_id for f in findings)
    for rule in (policy.orphan_account, policy.former_employee, policy.dormant_access, *sod_rules):
        print(f"  {rule.id:<9}{rule.severity:<10}{rule.name:<42}{counts[rule.id]:>8,}")
    print(f"\n{len(findings):,} findings")
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        with args.out.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.writer(handle, lineterminator="\n")
            writer.writerow(field.name for field in fields(Finding))
            writer.writerows(astuple(finding) for finding in findings)
        print(f"Wrote {args.out}")


def _analyze(args: argparse.Namespace) -> None:
    from vestige.pipeline import Policies, analyze
    from vestige.signals import code_names
    from vestige.store import save

    policies = Policies()
    with connect(_dsn(args)) as connection:
        analysis = analyze(connection, policies)
        run_id = save(connection, analysis, policies)
    print(f"Run {run_id}: {len(analysis.items):,} items to review\n")
    counts = Counter(signal.code for item in analysis.items for signal in item.signals)
    for code, name in code_names(asdict(policies)).items():
        print(f"  {code:<10}{name:<42}{counts[code]:>8,}")
    print("\nThe riskiest items\n")
    for item in analysis.items[: args.top]:
        print(f"  {item.score:>5}  {item.signals[0].reason}")


def _evaluate(args: argparse.Namespace) -> None:
    from vestige.evaluation import evaluate_latest_run

    with connect(_dsn(args)) as connection:
        try:
            result = evaluate_latest_run(connection)
        except ValueError as error:
            raise SystemExit(f"Cannot evaluate: {error}") from error

    def show(name: str, count: Count) -> None:
        print(f"  {name:<20}{count.found:>6,} of {count.total:<6,}{count.share:>7.1%}")

    print("Precision: flagged items that are real problems")
    show("whole queue", result.precision)
    for k, count in result.precision_at.items():
        show(f"first {k}", count)
    for code, count in result.precision_by_code.items():
        show(code, count)
    print("\nRecall by case: a case is found when any of its rows is flagged")
    for kind, count in result.recall_by_case.items():
        show(kind, count)
    show("in first 5% of queue", result.cases_in_top)
    print("\nRecall by row")
    for kind, count in result.recall_by_row.items():
        show(kind, count)
    print("\nLegitimate exceptions flagged by mistake")
    for kind, count in result.flagged_exceptions.items():
        show(kind, count)
    print("\nHeld-out anomaly types are left out. They are scored once, at the end.")


def _serve(args: argparse.Namespace) -> None:
    import uvicorn

    from vestige.api import create_app

    # Local only: the API has no sign-in.
    uvicorn.run(create_app(_dsn(args)), host="127.0.0.1", port=args.port)


def _dashboard(args: argparse.Namespace) -> None:
    command = [sys.executable, "-m", "streamlit", "run", str(files("vestige") / "dashboard.py")]
    command += ["--server.address", "127.0.0.1", "--server.port", str(args.port)]
    command += ["--browser.gatherUsageStats", "false"]
    command += ["--client.toolbarMode", "viewer"]  # hides the Deploy button
    if args.no_browser:
        command += ["--server.headless", "true"]
    environment = os.environ | {"VESTIGE_API_URL": args.api}
    try:
        raise SystemExit(subprocess.run(command, check=False, env=environment).returncode)
    except KeyboardInterrupt:
        pass  # Ctrl+C also stops Streamlit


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

    command = commands.add_parser("check", help="run reconciliation and rule checks on loaded data")
    command.add_argument("--dsn", default=os.environ.get("VESTIGE_DSN"))
    command.add_argument("--policy", type=Path, help="use another access.toml")
    command.add_argument("--sod-policy", type=Path, help="use another sod.toml")
    command.add_argument("--out", type=Path, help="also write the findings to this CSV file")
    command.set_defaults(run=_check)

    command = commands.add_parser("analyze", help="detect, score and store the review queue")
    command.add_argument("--dsn", default=os.environ.get("VESTIGE_DSN"))
    command.add_argument("--top", type=int, default=10, help="how many items to print")
    command.set_defaults(run=_analyze)

    command = commands.add_parser("evaluate", help="measure the newest run against the labels")
    command.add_argument("--dsn", default=os.environ.get("VESTIGE_DSN"))
    command.set_defaults(run=_evaluate)

    command = commands.add_parser("serve", help="run the review API on this computer")
    command.add_argument("--dsn", default=os.environ.get("VESTIGE_DSN"))
    command.add_argument("--port", type=int, default=8000)
    command.set_defaults(run=_serve)

    command = commands.add_parser("dashboard", help="open the review dashboard (needs the API)")
    command.add_argument("--api", default="http://127.0.0.1:8000", help="where the API runs")
    command.add_argument("--port", type=int, default=8501)
    command.add_argument("--no-browser", action="store_true", help="do not open a browser")
    command.set_defaults(run=_dashboard)

    args = parser.parse_args(argv)
    args.run(args)


if __name__ == "__main__":
    main()
