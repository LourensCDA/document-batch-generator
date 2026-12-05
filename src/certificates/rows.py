"""Read the attendance CSV and check each row before anything is written."""

from __future__ import annotations

import csv
import datetime as dt
import io
import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path

from certificates import layout

REQUIRED_COLUMNS = ("event_id", "event_title", "event_date", "attendee_id", "attendee_name")
ID_PATTERN = re.compile(r"[A-Z0-9]+(?:-[A-Z0-9]+)*")
DATE_PATTERN = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
ID_MAX = 32
TEXT_MAX = 80
MAX_FILE_BYTES = 2_000_000
MAX_ROWS = 5_000
NAME_PUNCTUATION = frozenset(" '\N{RIGHT SINGLE QUOTATION MARK}-.")


class InputFileError(Exception):
    """The CSV as a whole cannot be used, so no row is processed."""


@dataclass(frozen=True)
class Attendance:
    """One valid CSV row, with its text already normalised."""

    line: int
    event_id: str
    event_title: str
    event_date: dt.date
    attendee_id: str
    attendee_name: str

    @property
    def pair(self) -> tuple[str, str]:
        return (self.event_id, self.attendee_id)

    @property
    def details(self) -> tuple[str, str, str]:
        """The values that must not change once a certificate exists for the pair."""
        return (self.attendee_name, self.event_title, self.event_date.isoformat())


@dataclass(frozen=True)
class RowError:
    """A row that cannot become a certificate, and why."""

    line: int
    event_id: str
    attendee_id: str
    message: str


def normalise_text(value: str) -> str:
    """Collapse runs of whitespace and use one Unicode form, so equal names compare equal."""
    return unicodedata.normalize("NFC", " ".join(value.split()))


def read_csv(path: Path) -> tuple[list[Attendance], list[RowError]]:
    """Read and check every row of an attendance CSV.

    Returns:
        The valid rows and the rejected rows, both in file order.

    Raises:
        InputFileError: If the file is missing, too big, not UTF-8, or lacks a required column.
    """
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise InputFileError(f"cannot read {path.name}: {exc.strerror or exc}") from exc
    if len(raw) > MAX_FILE_BYTES:
        raise InputFileError(f"{path.name} is larger than {MAX_FILE_BYTES} bytes")
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise InputFileError(f"{path.name} is not UTF-8 text (byte {exc.start})") from exc

    reader = csv.DictReader(io.StringIO(text, newline=""))
    header = [name.strip() for name in (reader.fieldnames or [])]
    missing = [col for col in REQUIRED_COLUMNS if col not in header]
    if missing:
        raise InputFileError(f"{path.name} is missing column(s): {', '.join(missing)}")
    if len(set(header)) != len(header):
        raise InputFileError(f"{path.name} has a column name more than once")
    reader.fieldnames = header

    valid: list[Attendance] = []
    errors: list[RowError] = []
    count = 0
    try:
        for record in reader:
            count += 1
            if count > MAX_ROWS:
                raise InputFileError(f"{path.name} has more than {MAX_ROWS} rows")
            result = check_row(reader.line_num, record)
            (valid if isinstance(result, Attendance) else errors).append(result)
    except csv.Error as exc:
        raise InputFileError(f"{path.name} line {reader.line_num}: {exc}") from exc
    return valid, errors


def check_row(line: int, record: dict) -> Attendance | RowError:
    """Check one CSV record; the first problem found is reported."""
    event_id = (record.get("event_id") or "").strip()
    attendee_id = (record.get("attendee_id") or "").strip()

    def fail(message: str) -> RowError:
        return RowError(line, event_id[:ID_MAX], attendee_id[:ID_MAX], message)

    if record.get(None):
        return fail("row has more values than the header has columns")
    for column in REQUIRED_COLUMNS:
        if record.get(column) is None or not record[column].strip():
            return fail(f"{column} is missing")

    for column, value in (("event_id", event_id), ("attendee_id", attendee_id)):
        if len(value) > ID_MAX or not ID_PATTERN.fullmatch(value):
            return fail(f"{column} must be 1-{ID_MAX} capital letters or digits, joined by single hyphens")

    raw_date = record["event_date"].strip()
    try:
        # fromisoformat also takes week dates such as 2026-W01-1, so check the shape first.
        if not DATE_PATTERN.fullmatch(raw_date):
            raise ValueError(raw_date)
        event_date = dt.date.fromisoformat(raw_date)
    except ValueError:
        return fail("event_date is not a real date in the form YYYY-MM-DD")

    for column in ("attendee_name", "event_title"):
        # Checked before normalising, which would quietly turn a tab or line break into a space.
        if any(unicodedata.category(ch).startswith("C") for ch in record[column]):
            return fail(f"{column} contains control or invisible characters")
    name = normalise_text(record["attendee_name"])
    title = normalise_text(record["event_title"])
    for column, value in (("attendee_name", name), ("event_title", title)):
        if len(value) > TEXT_MAX:
            return fail(f"{column} is longer than {TEXT_MAX} characters")
    if not any(unicodedata.category(ch).startswith("L") for ch in name) or not all(
        unicodedata.category(ch)[0] in "LM" or ch in NAME_PUNCTUATION for ch in name
    ):
        return fail("attendee_name may hold only letters, spaces, apostrophes, hyphens and full stops")
    for column, value in (("attendee_name", name), ("event_title", title)):
        unsupported = layout.unsupported_characters(value)
        if unsupported:
            return fail(f"{column} has characters the certificate font cannot show: {unsupported!a}")

    problem = layout.fit_problem(name, title)
    if problem:
        return fail(problem)
    return Attendance(line, event_id, title, event_date, attendee_id, name)
