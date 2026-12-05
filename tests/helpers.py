"""Small helpers for building CSV files in tests."""

from __future__ import annotations

import csv
from pathlib import Path

from certificates.rows import REQUIRED_COLUMNS


def row(
    attendee_id: str = "A-0001",
    name: str = "Thandi Mokoena",
    event_id: str = "WS-1",
    title: str = "Introduction to Woodturning",
    date: str = "2026-11-07",
) -> dict[str, str]:
    return {
        "event_id": event_id,
        "event_title": title,
        "event_date": date,
        "attendee_id": attendee_id,
        "attendee_name": name,
    }


def write_csv(path: Path, rows: list[dict[str, str]], columns=REQUIRED_COLUMNS) -> Path:
    with open(path, "w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(columns))
        writer.writeheader()
        writer.writerows(rows)
    return path


def read_report(path: Path) -> list[dict[str, str]]:
    with open(path, encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))
