"""One batch run: recover from an earlier crash, issue new certificates, rewrite the reports."""

from __future__ import annotations

import csv
import hashlib
import os
import secrets
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path

from certificates import layout, ledger
from certificates.rows import Attendance, RowError, read_csv

EXIT_OK = 0
EXIT_FAILED = 1
EXIT_USAGE = 2
EXIT_ROW_PROBLEMS = 3

MANIFEST_COLUMNS = (
    "certificate_number", "event_id", "attendee_id", "attendee_name",
    "event_title", "event_date", "file", "sha256",
)  # fmt: skip
ERROR_COLUMNS = ("line", "kind", "event_id", "attendee_id", "message")
TEMP_PREFIX = ".tmp-"


class SimulatedCrash(Exception):
    """Raised by --simulate-crash-after once a certificate is in place but not yet recorded."""


@dataclass(frozen=True)
class OutputPaths:
    """Where a run reads and writes."""

    ledger: Path
    out: Path

    @property
    def certificates(self) -> Path:
        return self.out / "certificates"

    @property
    def manifest(self) -> Path:
        return self.out / "manifest.csv"

    @property
    def errors(self) -> Path:
        return self.out / "errors.csv"


@dataclass
class Totals:
    """What a run did, or for a dry run, what it would do."""

    rows: int = 0
    issued: int = 0
    unchanged: int = 0
    duplicates: int = 0
    conflicts: int = 0
    errors: int = 0
    recovered: int = 0
    restored: int = 0
    problems: list[str] = field(default_factory=list)

    def exit_code(self) -> int:
        if self.problems:
            return EXIT_FAILED
        if self.conflicts or self.errors:
            return EXIT_ROW_PROBLEMS
        return EXIT_OK


@dataclass
class _Plan:
    new: list[Attendance]
    unchanged: int
    duplicates: int
    conflicts: list[RowError]
    errors: list[RowError]


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def plan_rows(valid: list[Attendance], errors: list[RowError], known: dict) -> _Plan:
    """Sort the CSV's valid rows into new, unchanged, duplicate and conflicting, independent of row order.

    Args:
        valid: Checked rows from the CSV.
        errors: Rows already rejected; rows found invalid here are added to a copy of this list.
        known: Ledger entries keyed by (event_id, attendee_id).
    """
    errors = list(errors)
    by_pair: dict[tuple[str, str], list[Attendance]] = {}
    for row in valid:
        by_pair.setdefault(row.pair, []).append(row)

    plan = _Plan(new=[], unchanged=0, duplicates=0, conflicts=[], errors=errors)
    for pair in sorted(by_pair):
        rows = by_pair[pair]
        if len({row.details for row in rows}) > 1:
            lines = ", ".join(str(row.line) for row in rows)
            for row in rows:
                errors.append(
                    RowError(row.line, *pair, f"pair is listed on lines {lines} with different details")
                )
            continue
        row, plan.duplicates = rows[0], plan.duplicates + len(rows) - 1
        entry = known.get(pair)
        if entry is None:
            plan.new.append(row)
        elif entry.details == row.details:
            plan.unchanged += 1
        else:
            plan.conflicts.append(RowError(row.line, *pair, _conflict_message(entry, row)))
    errors.sort(key=lambda e: e.line)
    return plan


def _conflict_message(entry: ledger.Entry, row: Attendance) -> str:
    labels = ("attendee_name", "event_title", "event_date")
    changed = [
        f"{label} was {old!r}, CSV has {new!r}"
        for label, old, new in zip(labels, entry.details, row.details, strict=True)
        if old != new
    ]
    return f"{entry.certificate_number} already issued; " + "; ".join(changed)


def place_file(data: bytes, final: Path) -> None:
    """Write data to a temporary file, then link it to its final name.

    Raises:
        FileExistsError: If the final name is taken; nothing is ever overwritten.
    """
    temp = final.with_name(f"{TEMP_PREFIX}{secrets.token_hex(6)}.pdf")
    with open(temp, "xb") as handle:
        handle.write(data)
        handle.flush()
        os.fsync(handle.fileno())
    try:
        os.link(temp, final)
    finally:
        temp.unlink(missing_ok=True)


def _remove_temp_files(folder: Path) -> None:
    for temp in folder.glob(f"{TEMP_PREFIX}*.pdf"):
        temp.unlink(missing_ok=True)


def reconcile(conn: sqlite3.Connection, folder: Path, totals: Totals, *, check_only: bool = False) -> None:
    """Bring files and ledger back in line after a crash or a lost file.

    A pending row whose file is missing gets its file; one whose file matches what it would draw is
    marked written. A written row whose file is missing is drawn again. A file that differs is left
    alone and reported. With check_only, the same decisions are counted but nothing is written.
    """
    for entry in ledger.entries(conn):
        path = folder / entry.file_name
        existing = path.read_bytes() if path.is_file() else None
        if path.exists() and existing is None:
            totals.problems.append(f"{entry.file_name}: something other than a file has this name")
            continue
        if entry.state == "written" and existing is not None:
            if sha256(existing) != entry.sha256:
                totals.problems.append(f"{entry.file_name}: file has changed since it was issued; left alone")
            continue

        expected = layout.render(entry.certificate())
        if existing is not None and sha256(existing) != sha256(expected):
            totals.problems.append(f"{entry.file_name}: a different file has this name; left alone")
            continue
        if not check_only:
            if existing is None:
                place_file(expected, path)
            ledger.mark_written(conn, entry.number, sha256(expected))
        if entry.state == "pending":
            totals.recovered += 1
        else:
            totals.restored += 1


def run(
    csv_path: Path,
    paths: OutputPaths,
    *,
    crash_after: int | None = None,
    wait_seconds: float = 30.0,
) -> Totals:
    """Run a batch for real, holding the run lock once the CSV has been read and checked.

    Raises:
        rows.InputFileError: If the CSV cannot be used; nothing is written.
        ledger.LockBusy: If another run holds the ledger.
        SimulatedCrash: When crash_after certificates have been placed.
        OSError, sqlite3.Error: On a file or database failure; the next run recovers.
    """
    valid, errors = read_csv(csv_path)
    with ledger.run_lock(paths.ledger, wait_seconds):
        return _run_locked(valid, errors, paths, crash_after)


def _run_locked(
    valid: list[Attendance], errors: list[RowError], paths: OutputPaths, crash_after: int | None
) -> Totals:
    totals = Totals(rows=len(valid) + len(errors))
    paths.certificates.mkdir(parents=True, exist_ok=True)
    _remove_temp_files(paths.certificates)

    conn = ledger.connect(paths.ledger)
    try:
        reconcile(conn, paths.certificates, totals)
        known = {(e.event_id, e.attendee_id): e for e in ledger.entries(conn)}
        plan = plan_rows(valid, errors, known)
        totals.unchanged, totals.duplicates = plan.unchanged, plan.duplicates

        for row in plan.new:
            entry = ledger.add_pending(conn, row)
            data = layout.render(entry.certificate())
            try:
                place_file(data, paths.certificates / entry.file_name)
            except FileExistsError:
                # The pair keeps its number and stays pending; once the file is moved away, a re-run
                # finishes it.
                totals.problems.append(f"{entry.file_name}: a different file has this name; left alone")
                continue
            if crash_after is not None and totals.issued + 1 >= crash_after:
                raise SimulatedCrash(f"stopped after placing {entry.file_name}, before recording it")
            ledger.mark_written(conn, entry.number, sha256(data))
            totals.issued += 1

        totals.conflicts, totals.errors = len(plan.conflicts), len(plan.errors)
        ledger.replace_issues(conn, plan.errors, plan.conflicts)
        write_reports(conn, paths)
    finally:
        conn.close()
    return totals


def dry_run(csv_path: Path, paths: OutputPaths) -> Totals:
    """Work out what a run would do without creating, changing or numbering anything."""
    valid, errors = read_csv(csv_path)
    totals = Totals(rows=len(valid) + len(errors))
    conn = ledger.connect_read_only(paths.ledger)
    entries = []
    if conn is not None:
        try:
            reconcile(conn, paths.certificates, totals, check_only=True)
            entries = ledger.entries(conn)
        finally:
            conn.close()
    plan = plan_rows(valid, errors, {(e.event_id, e.attendee_id): e for e in entries})
    totals.issued, totals.unchanged, totals.duplicates = len(plan.new), plan.unchanged, plan.duplicates
    totals.conflicts, totals.errors = len(plan.conflicts), len(plan.errors)
    return totals


def write_reports(conn: sqlite3.Connection, paths: OutputPaths) -> None:
    """Rebuild manifest.csv and errors.csv from the ledger, so a re-run never adds duplicate lines."""
    manifest = [
        (
            e.certificate_number,
            e.event_id,
            e.attendee_id,
            e.attendee_name,
            e.event_title,
            e.event_date,
            f"certificates/{e.file_name}",
            e.sha256,
        )  # fmt: skip
        for e in ledger.entries(conn)
        if e.state == "written"
    ]
    problems = [(i.line, i.kind, i.event_id, i.attendee_id, i.message) for i in ledger.issues(conn)]
    _write_csv(paths.manifest, MANIFEST_COLUMNS, manifest)
    _write_csv(paths.errors, ERROR_COLUMNS, problems)


def spreadsheet_safe(value: object) -> str:
    """Stop a spreadsheet from treating text as a formula when the CSV is opened."""
    text = str(value)
    return "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text


def _write_csv(path: Path, header: tuple[str, ...], rows: list[tuple]) -> None:
    temp = path.with_name(f"{TEMP_PREFIX}{path.name}")
    with open(temp, "w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(header)
        writer.writerows([[spreadsheet_safe(v) for v in row] for row in rows])
    try:
        os.replace(temp, path)
    except PermissionError as exc:
        temp.unlink(missing_ok=True)
        raise PermissionError(f"cannot replace {path.name}; close it if another program has it open") from exc
