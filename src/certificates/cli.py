"""Command line: certificates run, certificates status."""

from __future__ import annotations

import argparse
import sqlite3
import sys
from pathlib import Path

from certificates import batch, ledger
from certificates.rows import InputFileError


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="certificates", description="Attendance certificates as PDFs from a CSV."
    )
    sub = parser.add_subparsers(dest="command", required=True)

    run = sub.add_parser("run", help="issue certificates for a CSV of attendees")
    run.add_argument("csv", type=Path, help="attendance CSV (UTF-8)")
    run.add_argument("--dry-run", action="store_true", help="report what would happen; change nothing")
    _common(run)
    run.add_argument("--out", type=Path, default=Path("out"), help="output folder (default: out)")
    run.add_argument("--wait", type=float, default=30.0, help="seconds to wait for another run (default 30)")
    run.add_argument("--simulate-crash-after", type=_positive, metavar="N", help=argparse.SUPPRESS)

    status = sub.add_parser("status", help="show what the ledger holds")
    _common(status)
    return parser


def _common(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--ledger", type=Path, default=Path("data/ledger.db"), help="ledger file (default: data/ledger.db)"
    )


def _positive(text: str) -> int:
    value = int(text)
    if value < 1:
        raise argparse.ArgumentTypeError("must be 1 or more")
    return value


def main(argv: list[str] | None = None) -> int:
    """Run the command line and return the exit code (see SPEC.md)."""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")  # accented names must not crash a cp1252 console
    args = build_parser().parse_args(argv)
    if args.command == "status":
        return _status(args.ledger)
    paths = batch.OutputPaths(ledger=args.ledger, out=args.out)
    try:
        if args.dry_run:
            totals = batch.dry_run(args.csv, paths)
        else:
            totals = batch.run(args.csv, paths, crash_after=args.simulate_crash_after, wait_seconds=args.wait)
    except InputFileError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return batch.EXIT_USAGE
    except batch.SimulatedCrash as exc:
        print(f"simulated crash: {exc}", file=sys.stderr)
        return batch.EXIT_FAILED
    except ledger.LockBusy as exc:
        print(f"error: {exc}", file=sys.stderr)
        return batch.EXIT_FAILED
    except (OSError, sqlite3.Error) as exc:
        print(f"error: {type(exc).__name__}: {exc}. Run again to recover.", file=sys.stderr)
        return batch.EXIT_FAILED
    _print_totals(totals, paths, args.dry_run)
    return totals.exit_code()


def _print_totals(totals: batch.Totals, paths: batch.OutputPaths, dry_run: bool) -> None:
    verb = "would issue" if dry_run else "issued"
    print(
        f"rows {totals.rows}: {verb} {totals.issued}, unchanged {totals.unchanged}, "
        f"duplicate rows {totals.duplicates}, conflicts {totals.conflicts}, errors {totals.errors}"
    )
    if totals.recovered or totals.restored:
        verb = "would recover" if dry_run else "recovered"
        print(f"{verb} {totals.recovered} unfinished and {totals.restored} missing certificate(s)")
    for problem in totals.problems:
        print(f"problem: {problem}", file=sys.stderr)
    if dry_run:
        print("dry run: nothing was written")
    else:
        print(f"certificates: {paths.certificates}")
        print(f"manifest: {paths.manifest}  errors: {paths.errors}")


def _status(ledger_path: Path) -> int:
    conn = ledger.connect_read_only(ledger_path)
    if conn is None:
        print(f"no ledger at {ledger_path}")
        return batch.EXIT_OK
    try:
        entries, issues = ledger.entries(conn), ledger.issues(conn)
    finally:
        conn.close()
    written = sum(e.state == "written" for e in entries)
    print(f"certificates: {written} written, {len(entries) - written} pending")
    print(
        f"last run: {sum(i.kind == 'error' for i in issues)} error(s), "
        f"{sum(i.kind == 'conflict' for i in issues)} conflict(s)"
    )
    return batch.EXIT_OK
