"""The SQLite ledger: one row per event and attendee pair, holding its certificate number."""

from __future__ import annotations

import datetime as dt
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from certificates.layout import CertificateData
from certificates.rows import Attendance, RowError

SCHEMA = """
CREATE TABLE IF NOT EXISTS certificate (
    -- AUTOINCREMENT: a number is never handed out twice, even if a row were deleted.
    number        INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id      TEXT NOT NULL,
    attendee_id   TEXT NOT NULL,
    attendee_name TEXT NOT NULL,
    event_title   TEXT NOT NULL,
    event_date    TEXT NOT NULL,
    file_name     TEXT NOT NULL UNIQUE,
    state         TEXT NOT NULL CHECK (state IN ('pending', 'written')),
    sha256        TEXT,
    issued_at     TEXT NOT NULL,
    UNIQUE (event_id, attendee_id),
    CHECK ((state = 'written') = (sha256 IS NOT NULL))
);
CREATE TABLE IF NOT EXISTS row_issue (
    line        INTEGER NOT NULL,
    event_id    TEXT NOT NULL,
    attendee_id TEXT NOT NULL,
    kind        TEXT NOT NULL CHECK (kind IN ('error', 'conflict')),
    message     TEXT NOT NULL
);
"""


class LockBusy(Exception):
    """Another run holds the ledger."""


@dataclass(frozen=True)
class Entry:
    """A ledger row."""

    number: int
    event_id: str
    attendee_id: str
    attendee_name: str
    event_title: str
    event_date: str
    file_name: str
    state: str
    sha256: str | None

    @property
    def certificate_number(self) -> str:
        return format_number(self.number)

    @property
    def details(self) -> tuple[str, str, str]:
        return (self.attendee_name, self.event_title, self.event_date)

    def certificate(self) -> CertificateData:
        return CertificateData(
            number=self.certificate_number,
            event_id=self.event_id,
            event_title=self.event_title,
            event_date=dt.date.fromisoformat(self.event_date),
            attendee_id=self.attendee_id,
            attendee_name=self.attendee_name,
        )


@dataclass(frozen=True)
class Issue:
    """A stored error or conflict from the latest run."""

    line: int
    event_id: str
    attendee_id: str
    kind: str
    message: str


def format_number(number: int) -> str:
    return f"CERT-{number:06d}"


def file_name_for(number: int, event_id: str, attendee_id: str) -> str:
    """Build the PDF name; the number alone makes it unique, the ids make it readable."""
    return f"{format_number(number)}_{event_id}_{attendee_id}.pdf"


def connect(path: Path) -> sqlite3.Connection:
    """Open the ledger for writing, creating it and its folder if needed."""
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, isolation_level=None)
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript(SCHEMA)
    return conn


def connect_read_only(path: Path) -> sqlite3.Connection | None:
    """Open an existing ledger without the ability to change it; None if there is no ledger yet."""
    if not path.is_file():
        return None
    return sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True, isolation_level=None)


@contextmanager
def run_lock(ledger_path: Path, wait_seconds: float) -> Iterator[None]:
    """Hold an exclusive lock for a whole run; the operating system releases it if the process dies."""
    ledger_path.parent.mkdir(parents=True, exist_ok=True)
    lock = sqlite3.connect(f"{ledger_path}.lock", timeout=wait_seconds, isolation_level=None)
    try:
        try:
            lock.execute("BEGIN EXCLUSIVE")
        except sqlite3.OperationalError as exc:
            raise LockBusy("another run is using this ledger; try again when it has finished") from exc
        yield
        lock.execute("ROLLBACK")
    finally:
        lock.close()


def entries(conn: sqlite3.Connection) -> list[Entry]:
    """All ledger rows, in certificate-number order."""
    try:
        rows = conn.execute(
            "SELECT number, event_id, attendee_id, attendee_name, event_title, event_date,"
            " file_name, state, sha256 FROM certificate ORDER BY number"
        ).fetchall()
    except sqlite3.OperationalError:
        return []  # a read-only ledger made by nothing but a lock file has no tables yet
    return [Entry(*row) for row in rows]


def issues(conn: sqlite3.Connection) -> list[Issue]:
    try:
        rows = conn.execute(
            "SELECT line, event_id, attendee_id, kind, message FROM row_issue ORDER BY line, kind"
        ).fetchall()
    except sqlite3.OperationalError:
        return []
    return [Issue(*row) for row in rows]


def add_pending(conn: sqlite3.Connection, row: Attendance) -> Entry:
    """Give the pair its number and record it as pending, in one committed transaction."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        cursor = conn.execute(
            "INSERT INTO certificate (event_id, attendee_id, attendee_name, event_title, event_date,"
            " file_name, state, issued_at) VALUES (?, ?, ?, ?, ?, '', 'pending', ?)",
            (
                row.event_id,
                row.attendee_id,
                row.attendee_name,
                row.event_title,
                row.event_date.isoformat(),
                dt.datetime.now(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
            ),
        )
        number = cursor.lastrowid
        file_name = file_name_for(number, row.event_id, row.attendee_id)
        conn.execute("UPDATE certificate SET file_name = ? WHERE number = ?", (file_name, number))
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    return Entry(
        number,
        row.event_id,
        row.attendee_id,
        row.attendee_name,
        row.event_title,
        row.event_date.isoformat(),
        file_name,
        "pending",
        None,
    )


def mark_written(conn: sqlite3.Connection, number: int, sha256: str) -> None:
    conn.execute("UPDATE certificate SET state = 'written', sha256 = ? WHERE number = ?", (sha256, number))


def replace_issues(conn: sqlite3.Connection, errors: list[RowError], conflicts: list[RowError]) -> None:
    """Store this run's errors and conflicts in place of the previous run's."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.execute("DELETE FROM row_issue")
        conn.executemany(
            "INSERT INTO row_issue (line, event_id, attendee_id, kind, message) VALUES (?, ?, ?, ?, ?)",
            [(e.line, e.event_id, e.attendee_id, "error", e.message) for e in errors]
            + [(c.line, c.event_id, c.attendee_id, "conflict", c.message) for c in conflicts],
        )
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise
