"""Shared fixtures: an output folder and ledger per test, and the bundled sample CSV."""

from __future__ import annotations

from pathlib import Path

import pytest

from certificates.batch import OutputPaths

REPO = Path(__file__).resolve().parents[1]


@pytest.fixture
def paths(tmp_path: Path) -> OutputPaths:
    return OutputPaths(ledger=tmp_path / "data" / "ledger.db", out=tmp_path / "out")


@pytest.fixture
def sample_csv() -> Path:
    return REPO / "samples" / "attendees.csv"
