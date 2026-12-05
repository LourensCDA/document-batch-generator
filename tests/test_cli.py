"""The command line, its exit codes and the documented sample results."""

from __future__ import annotations

import json
import sqlite3

from conftest import REPO
from helpers import read_report

from certificates import ledger
from certificates.cli import main


def args(paths, *extra):
    return ["--ledger", str(paths.ledger), *extra]


def run_cli(paths, csv_path, *extra):
    return main(["run", str(csv_path), *args(paths), "--out", str(paths.out), *extra])


def test_sample_matches_expected_results(paths, sample_csv, capsys):
    expected = json.loads((REPO / "expected" / "first_run.json").read_text(encoding="utf-8"))
    assert run_cli(paths, sample_csv) == expected["exit_code"]
    assert expected["summary"] in capsys.readouterr().out

    manifest = [{k: v for k, v in m.items() if k != "sha256"} for m in read_report(paths.manifest)]
    assert manifest == read_report(REPO / "expected" / "manifest_first_run.csv")
    assert read_report(paths.errors) == read_report(REPO / "expected" / "errors_first_run.csv")


def test_changed_sample_reports_one_conflict(paths, sample_csv, capsys):
    run_cli(paths, sample_csv)
    assert run_cli(paths, REPO / "samples" / "attendees_changed.csv") == 3
    assert "issued 0, unchanged 7, duplicate rows 0, conflicts 1, errors 0" in capsys.readouterr().out


def test_clean_csv_exits_zero(paths, tmp_path):
    clean = tmp_path / "clean.csv"
    clean.write_text(
        "event_id,event_title,event_date,attendee_id,attendee_name\n"
        "WS-1,Title,2026-11-07,A-1,Thandi Mokoena\n",
        encoding="utf-8",
    )
    assert run_cli(paths, clean) == 0


def test_dry_run_flag(paths, sample_csv, capsys):
    assert run_cli(paths, sample_csv, "--dry-run") == 3
    out = capsys.readouterr().out
    assert "would issue 8" in out and "nothing was written" in out
    assert not paths.out.exists()


def test_simulated_crash_then_recovery(paths, sample_csv, capsys):
    assert run_cli(paths, sample_csv, "--simulate-crash-after", "3") == 1
    assert "simulated crash" in capsys.readouterr().err
    assert run_cli(paths, sample_csv) == 3
    assert "recovered 1 unfinished" in capsys.readouterr().out


def test_unusable_csv_exits_two(paths, tmp_path, capsys):
    assert run_cli(paths, tmp_path / "missing.csv") == 2
    assert "cannot read" in capsys.readouterr().err
    assert not paths.out.exists() and not paths.ledger.parent.exists()


def test_bad_arguments_exit_two(paths, sample_csv):
    try:
        main(["run", str(sample_csv), "--simulate-crash-after", "0"])
    except SystemExit as exc:
        assert exc.code == 2
    else:
        raise AssertionError("expected a usage error")


def test_busy_ledger_exits_one(paths, sample_csv, capsys):
    paths.ledger.parent.mkdir(parents=True)
    holder = sqlite3.connect(f"{paths.ledger}.lock", isolation_level=None)
    holder.execute("BEGIN EXCLUSIVE")
    try:
        assert run_cli(paths, sample_csv, "--wait", "0.1") == 1
    finally:
        holder.close()
    assert "another run" in capsys.readouterr().err


def test_status(paths, sample_csv, capsys):
    assert main(["status", *args(paths)]) == 0
    assert "no ledger" in capsys.readouterr().out
    run_cli(paths, sample_csv, "--simulate-crash-after", "2")
    capsys.readouterr()
    main(["status", *args(paths)])
    out = capsys.readouterr().out
    assert "1 written, 1 pending" in out
    assert ledger.connect_read_only(paths.ledger) is not None
