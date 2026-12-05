"""CSV reading and row rules."""

from __future__ import annotations

from pathlib import Path

import pytest
from helpers import row, write_csv

from certificates.rows import Attendance, InputFileError, read_csv


def check(tmp_path: Path, **fields) -> Attendance | str:
    valid, errors = read_csv(write_csv(tmp_path / "in.csv", [row(**fields)]))
    return valid[0] if valid else errors[0].message


def test_valid_row_is_normalised(tmp_path):
    result = check(tmp_path, name="  Zoe\N{COMBINING DIAERESIS}   Fischer-Nkosi ", title="Bicycle   Repair")
    assert isinstance(result, Attendance)
    assert result.attendee_name == "Zo\xeb Fischer-Nkosi"  # combining mark folded into one letter
    assert result.event_title == "Bicycle Repair"
    assert result.event_date.isoformat() == "2026-11-07"


@pytest.mark.parametrize(
    ("fields", "message"),
    [
        ({"name": ""}, "attendee_name is missing"),
        ({"name": "   "}, "attendee_name is missing"),
        ({"attendee_id": ""}, "attendee_id is missing"),
        ({"date": "2026-02-30"}, "event_date is not a real date"),
        ({"date": "7/11/2026"}, "event_date is not a real date"),
        ({"date": "20261107"}, "event_date is not a real date"),
        ({"date": "2026-W45-6"}, "event_date is not a real date"),
        ({"date": "2026-11-7"}, "event_date is not a real date"),
        ({"name": "Thandi\tMokoena"}, "control or invisible"),
        ({"title": "Bicycle\nRepair"}, "control or invisible"),
        ({"attendee_id": "a-0001"}, "attendee_id must be"),
        ({"attendee_id": "A--1"}, "attendee_id must be"),
        ({"event_id": "../WS"}, "event_id must be"),
        ({"event_id": "W" * 33}, "event_id must be"),
        ({"name": "=HYPERLINK(1)"}, "attendee_name may hold only"),
        ({"name": "Agent 007"}, "attendee_name may hold only"),
        ({"name": "Tab\N{ZERO WIDTH SPACE}Hidden"}, "control or invisible"),
        ({"name": "A" * 81}, "longer than 80"),
        ({"name": "\N{CJK UNIFIED IDEOGRAPH-674E}\N{CJK UNIFIED IDEOGRAPH-534E}"}, "font cannot show"),
        ({"title": "Workshop \N{LATIN CAPITAL LETTER O WITH MACRON}ta"}, "font cannot show"),
        ({"name": "W" * 70}, "does not fit"),
    ],
)
def test_bad_rows_are_rejected(tmp_path, fields, message):
    result = check(tmp_path, **fields)
    assert isinstance(result, str)
    assert message in result


def test_accented_and_punctuated_names_are_accepted(tmp_path):
    names = (
        "Jos\xe9 \xc1lvarez N\xfa\xf1ez",
        "Siobh\xe1n O'Connell",
        "\N{LATIN CAPITAL LETTER L WITH STROKE}ukasz \N{LATIN CAPITAL LETTER S WITH CARON}imek",
        "J. R. Smit",
    )
    for name in names:
        assert isinstance(check(tmp_path, name=name), Attendance), name


def test_error_lines_match_the_file(tmp_path):
    path = write_csv(tmp_path / "in.csv", [row(), row(attendee_id="A-0002", name="")])
    valid, errors = read_csv(path)
    assert [r.line for r in valid] == [2]
    assert [(e.line, e.attendee_id) for e in errors] == [(3, "A-0002")]


def test_extra_values_are_an_error(tmp_path):
    path = tmp_path / "in.csv"
    path.write_text(
        "event_id,event_title,event_date,attendee_id,attendee_name\n"
        "WS-1,Title,2026-11-07,A-1,Thandi Mokoena,extra\n",
        encoding="utf-8",
    )
    _, errors = read_csv(path)
    assert "more values" in errors[0].message


def test_byte_order_mark_and_extra_columns_are_accepted(tmp_path):
    path = tmp_path / "in.csv"
    path.write_text(
        "event_id,event_title,event_date,attendee_id,attendee_name,notes\n"
        "WS-1,Title,2026-11-07,A-1,Thandi Mokoena,anything\n",
        encoding="utf-8-sig",
    )
    valid, errors = read_csv(path)
    assert len(valid) == 1 and not errors


@pytest.mark.parametrize(
    ("content", "message"),
    [
        (b"event_id,event_title,event_date,attendee_id\nWS-1,T,2026-11-07,A-1\n", "missing column"),
        (
            b"event_id,event_title,event_date,attendee_id,attendee_name\nWS-1,T,2026-11-07,A-1,Jos\xe9\n",
            "UTF-8",
        ),
        (b"", "missing column"),
    ],
)
def test_unusable_files_are_refused(tmp_path, content, message):
    path = tmp_path / "in.csv"
    path.write_bytes(content)
    with pytest.raises(InputFileError, match=message):
        read_csv(path)


def test_missing_file_is_refused(tmp_path):
    with pytest.raises(InputFileError, match="cannot read"):
        read_csv(tmp_path / "nope.csv")
