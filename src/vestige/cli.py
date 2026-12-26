"""The `vestige` command."""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from importlib.resources import files
from pathlib import Path

from vestige.mock_data import generate
from vestige.reconcile import ISSUES, BadExtract, run

DEFAULT_DSN = "postgresql:///vestige"


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="vestige", description="Reconcile accounts against HR.")
    commands = parser.add_subparsers(dest="command", required=True)

    command = commands.add_parser("generate", help="write a fictional company as CSV files")
    command.add_argument("--employees", type=int, default=1000)
    command.add_argument("--seed", type=int, default=7)
    command.add_argument("--next-month", action="store_true", help="the same company, 30 days on")
    command.add_argument("--out", type=Path, default=Path("data"))

    command = commands.add_parser("run", help="load the CSV files and reconcile them")
    command.add_argument("directory", type=Path, nargs="?", default=Path("data"))
    command.add_argument(
        "--allow-smaller",
        action="store_true",
        help="accept files with much less in them than last time",
    )

    commands.add_parser("dashboard", help="show the report in the browser")

    args = parser.parse_args(argv)
    dsn = os.environ.get("VESTIGE_DSN", DEFAULT_DSN)
    if args.command == "generate":
        planted = generate(args.out, args.employees, args.seed, args.next_month)
        print(f"Wrote {args.employees:,} employees to {args.out}, with {len(planted)} problems")
    elif args.command == "run":
        try:
            counts = run(args.directory, dsn, args.allow_smaller)
        except BadExtract as problem:
            sys.exit(f"Stopped: {problem}. The previous report is unchanged.")
        print(f"{counts.get('matched', 0):>7,}  Matches HR")
        for key, issue in ISSUES.items():
            print(f"{counts.get(key, 0):>7,}  {issue.title} ({issue.severity.lower()})")
    else:
        page = str(files("vestige") / "dashboard.py")
        options = ["--server.address", "127.0.0.1", "--browser.gatherUsageStats", "false"]
        options += ["--client.toolbarMode", "viewer"]
        command = [sys.executable, "-m", "streamlit", "run", page, *options]
        try:
            subprocess.run(command, check=False, env=os.environ | {"VESTIGE_DSN": dsn})
        except KeyboardInterrupt:
            pass  # Ctrl+C also stops Streamlit


if __name__ == "__main__":
    main()
