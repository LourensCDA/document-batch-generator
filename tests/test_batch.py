"""Batch runs: numbering, re-runs, conflicts, crash recovery and dry runs."""

from __future__ import annotations

import io
import random
import sqlite3

import pytest
from helpers import read_report, row, write_csv
from pypdf import PdfReader

from certificates import batch, ledger
from certificates.batch import SimulatedCrash, dry_run, run


def quiet_run(csv_path, paths, **kwargs):
    return run(csv_path, paths, **kwargs)


def snapshot(paths):
    """Every file under the output folder and the ledger, with its bytes."""
    files = {}
    for root in (paths.out, paths.ledger.parent):
        if root.exists():
            files.update({p: p.read_bytes() for p in root.rglob("*") if p.is_file()})
    return files


def pdfs(paths):
    return sorted(p.name for p in paths.certificates.glob("*.pdf"))


def test_each_valid_row_gets_one_pdf_that_opens(tmp_path, paths, sample_csv):
    totals = quiet_run(sample_csv, paths)
    assert (totals.issued, totals.duplicates, totals.errors, totals.conflicts) == (8, 1, 3, 0)
    assert totals.exit_code() == batch.EXIT_ROW_PROBLEMS
    manifest = read_report(paths.manifest)
    assert len(manifest) == 8 == len(pdfs(paths))
    for entry in manifest:
        data = (paths.out / entry["file"]).read_bytes()
        assert batch.sha256(data) == entry["sha256"]
        text = PdfReader(io.BytesIO(data)).pages[0].extract_text()
        assert entry["certificate_number"] in text


def test_same_name_different_ids_get_separate_certificates(tmp_path, paths):
    csv_path = write_csv(tmp_path / "in.csv", [row("A-1"), row("A-2")])
    quiet_run(csv_path, paths)
    manifest = read_report(paths.manifest)
    assert [m["attendee_id"] for m in manifest] == ["A-1", "A-2"]
    assert manifest[0]["certificate_number"] != manifest[1]["certificate_number"]
    assert len(pdfs(paths)) == 2


def test_rerun_and_reordered_csv_make_no_duplicates(tmp_path, paths, sample_csv):
    quiet_run(sample_csv, paths)
    first = (paths.manifest.read_bytes(), paths.errors.read_bytes(), pdfs(paths))

    again = quiet_run(sample_csv, paths)
    assert (again.issued, again.unchanged) == (0, 8)

    lines = sample_csv.read_text(encoding="utf-8").splitlines()
    shuffled = lines[1:]
    random.Random(7).shuffle(shuffled)
    reordered = tmp_path / "reordered.csv"
    reordered.write_text("\n".join([lines[0], *shuffled]) + "\n", encoding="utf-8")
    third = quiet_run(reordered, paths)
    assert (third.issued, third.unchanged) == (0, 8)
    assert (paths.manifest.read_bytes(), pdfs(paths)) == (first[0], first[2])
    assert len(read_report(paths.errors)) == 3  # same problems, new line numbers, no duplicates


def test_numbers_do_not_depend_on_row_order(tmp_path):
    rows = [row(f"A-{i}") for i in range(1, 6)]
    numbers = []
    for name, order in (("a", rows), ("b", list(reversed(rows)))):
        paths = batch.OutputPaths(ledger=tmp_path / name / "l.db", out=tmp_path / name / "out")
        quiet_run(write_csv(tmp_path / f"{name}.csv", order), paths)
        numbers.append([(m["attendee_id"], m["certificate_number"]) for m in read_report(paths.manifest)])
    assert numbers[0] == numbers[1]


@pytest.mark.parametrize(
    "change",
    [{"name": "Thandi Mokoena-Smit"}, {"date": "2026-11-08"}, {"title": "Advanced Woodturning"}],
)
def test_changed_details_are_a_conflict_and_nothing_is_replaced(tmp_path, paths, change):
    quiet_run(write_csv(tmp_path / "in.csv", [row()]), paths)
    before = snapshot(paths)
    totals = quiet_run(write_csv(tmp_path / "in2.csv", [row(**change)]), paths)
    assert (totals.issued, totals.conflicts) == (0, 1)
    assert totals.exit_code() == batch.EXIT_ROW_PROBLEMS
    issues = read_report(paths.errors)
    assert issues[0]["kind"] == "conflict" and "CERT-000001 already issued" in issues[0]["message"]
    after = snapshot(paths)
    assert {p: d for p, d in after.items() if p.suffix == ".pdf"} == {
        p: d for p, d in before.items() if p.suffix == ".pdf"
    }
    assert paths.manifest.read_bytes() == before[paths.manifest]


def test_same_pair_twice_with_different_details_issues_nothing(tmp_path, paths):
    csv_path = write_csv(tmp_path / "in.csv", [row(), row(name="Thandi Mokoena-Smit"), row("A-2")])
    totals = quiet_run(csv_path, paths)
    assert (totals.issued, totals.errors) == (1, 2)
    assert {i["line"] for i in read_report(paths.errors)} == {"2", "3"}


def test_bad_rows_are_in_the_errors_file_and_make_no_pdf(tmp_path, paths):
    csv_path = write_csv(
        tmp_path / "in.csv", [row("A-1"), row("A-2", name=""), row("A-3", date="2026-13-01")]
    )
    quiet_run(csv_path, paths)
    assert [(i["attendee_id"], i["kind"]) for i in read_report(paths.errors)] == [
        ("A-2", "error"),
        ("A-3", "error"),
    ]
    assert pdfs(paths) == ["CERT-000001_WS-1_A-1.pdf"]


def test_errors_file_is_spreadsheet_safe(tmp_path, paths):
    write_csv(tmp_path / "in.csv", [row("A-1", title="=cmd stuff", name="")])
    quiet_run(tmp_path / "in.csv", paths)
    assert batch.spreadsheet_safe("=cmd") == "'=cmd"
    assert batch.spreadsheet_safe("-1") == "'-1"
    assert batch.spreadsheet_safe("Thandi") == "Thandi"


def test_crash_after_file_placed_is_recovered(tmp_path, paths, sample_csv):
    with pytest.raises(SimulatedCrash):
        quiet_run(sample_csv, paths, crash_after=3)
    assert len(pdfs(paths)) == 3
    assert not paths.manifest.exists()
    with sqlite3.connect(paths.ledger) as conn:
        states = [s for (s,) in conn.execute("SELECT state FROM certificate ORDER BY number")]
    assert states == ["written", "written", "pending"]

    totals = quiet_run(sample_csv, paths)
    assert (totals.recovered, totals.issued, totals.unchanged) == (1, 5, 3)
    assert not totals.problems
    assert _consistent(paths) == 8


def test_crash_before_file_placed_is_recovered(tmp_path, paths, sample_csv, monkeypatch):
    real_place = batch.place_file
    calls = {"n": 0}

    def failing_place(data, final):
        calls["n"] += 1
        if calls["n"] == 2:
            raise OSError("disk full (simulated)")
        real_place(data, final)

    monkeypatch.setattr(batch, "place_file", failing_place)
    with pytest.raises(OSError):
        quiet_run(sample_csv, paths)
    monkeypatch.setattr(batch, "place_file", real_place)
    assert len(pdfs(paths)) == 1

    totals = quiet_run(sample_csv, paths)
    assert (totals.recovered, totals.issued) == (1, 6)
    assert _consistent(paths) == 8


def test_leftover_temp_files_are_removed(tmp_path, paths, sample_csv):
    paths.certificates.mkdir(parents=True)
    (paths.certificates / ".tmp-abc.pdf").write_bytes(b"half")
    quiet_run(sample_csv, paths)
    assert not list(paths.certificates.glob(".tmp-*"))


def test_missing_certificate_is_drawn_again(tmp_path, paths, sample_csv):
    quiet_run(sample_csv, paths)
    victim = sorted(paths.certificates.glob("*.pdf"))[0]
    original = victim.read_bytes()
    victim.unlink()
    totals = quiet_run(sample_csv, paths)
    assert totals.restored == 1 and not totals.problems
    assert victim.read_bytes() == original


def test_changed_certificate_is_left_alone_and_reported(tmp_path, paths, sample_csv):
    quiet_run(sample_csv, paths)
    victim = sorted(paths.certificates.glob("*.pdf"))[0]
    victim.write_bytes(b"edited by hand")
    totals = quiet_run(sample_csv, paths)
    assert totals.exit_code() == batch.EXIT_FAILED
    assert "has changed" in totals.problems[0]
    assert victim.read_bytes() == b"edited by hand"


def test_a_file_in_the_way_is_never_overwritten(tmp_path, paths):
    csv_path = write_csv(tmp_path / "in.csv", [row("A-1")])
    paths.certificates.mkdir(parents=True)
    in_the_way = paths.certificates / ledger.file_name_for(1, "WS-1", "A-1")
    in_the_way.write_bytes(b"someone else's file")

    totals = quiet_run(csv_path, paths)
    assert totals.exit_code() == batch.EXIT_FAILED and "different file" in totals.problems[0]
    assert read_report(paths.manifest) == []  # reports are still rewritten
    totals = quiet_run(csv_path, paths)
    assert "different file" in totals.problems[0]
    assert dry_run(csv_path, paths).problems
    assert in_the_way.read_bytes() == b"someone else's file"

    in_the_way.unlink()
    totals = quiet_run(csv_path, paths)
    assert totals.recovered == 1 and not totals.problems
    assert _consistent(paths) == 1


def test_dry_run_writes_nothing_and_matches_the_real_run(tmp_path, paths, sample_csv):
    planned = dry_run(sample_csv, paths)
    assert not paths.out.exists() and not paths.ledger.parent.exists()
    real = quiet_run(sample_csv, paths)
    fields = ("rows", "issued", "unchanged", "duplicates", "conflicts", "errors")
    assert [getattr(planned, f) for f in fields] == [getattr(real, f) for f in fields]


def test_dry_run_on_an_existing_ledger_changes_nothing(tmp_path, paths, sample_csv):
    with pytest.raises(SimulatedCrash):
        quiet_run(sample_csv, paths, crash_after=2)
    before = snapshot(paths)
    changed = write_csv(tmp_path / "in.csv", [row("A-0001", event_id="WS-2611-07", name="Someone Else")])
    planned = dry_run(changed, paths)
    assert (planned.conflicts, planned.recovered) == (1, 1)
    assert snapshot(paths) == before


def test_dry_run_reports_a_changed_certificate(tmp_path, paths, sample_csv):
    quiet_run(sample_csv, paths)
    victim = sorted(paths.certificates.glob("*.pdf"))[0]
    victim.write_bytes(b"edited by hand")
    planned = dry_run(sample_csv, paths)
    assert planned.exit_code() == batch.EXIT_FAILED and "has changed" in planned.problems[0]
    missing = sorted(paths.certificates.glob("*.pdf"))[1]
    missing.unlink()
    assert dry_run(sample_csv, paths).restored == 1
    assert not missing.exists()


def test_open_report_file_gives_a_clear_message(tmp_path, paths, sample_csv, monkeypatch):
    quiet_run(sample_csv, paths)
    real_replace = batch.os.replace

    def locked(src, dst):
        if str(dst).endswith("manifest.csv"):
            raise PermissionError(13, "in use")
        real_replace(src, dst)

    monkeypatch.setattr(batch.os, "replace", locked)
    with pytest.raises(PermissionError, match="close it"):
        quiet_run(sample_csv, paths)
    assert not list(paths.out.glob(".tmp-*"))


def _consistent(paths) -> int:
    """Check that ledger, files and manifest agree, and return the number of certificates."""
    with sqlite3.connect(paths.ledger) as conn:
        rows = conn.execute("SELECT file_name, state, sha256 FROM certificate").fetchall()
    assert all(state == "written" for _, state, _ in rows)
    on_disk = {p.name: batch.sha256(p.read_bytes()) for p in paths.certificates.glob("*.pdf")}
    assert on_disk == {name: digest for name, _, digest in rows}
    manifest = {m["file"].removeprefix("certificates/"): m["sha256"] for m in read_report(paths.manifest)}
    assert manifest == on_disk
    return len(rows)
