"""The drawn certificate: it opens, shows the right text, and is reproducible."""

from __future__ import annotations

import datetime as dt
import io

from pypdf import PdfReader

from certificates import layout


def cert(**changes) -> layout.CertificateData:
    base = dict(
        number="CERT-000001",
        event_id="WS-1",
        event_title="Introduction to Woodturning",
        event_date=dt.date(2026, 11, 7),
        attendee_id="A-0001",
        attendee_name="Zo\xeb Fischer-Nkosi",
    )
    base.update(changes)
    return layout.CertificateData(**base)


def text_of(data: bytes) -> str:
    reader = PdfReader(io.BytesIO(data))
    assert len(reader.pages) == 1
    return reader.pages[0].extract_text()


def test_certificate_opens_and_shows_its_details():
    text = text_of(layout.render(cert()))
    expected = (
        "Certificate of Attendance",
        "Zo\xeb Fischer-Nkosi",
        "Introduction to Woodturning",
        "7 November 2026",
        "CERT-000001",
        "A-0001",
    )
    for part in expected:
        assert part in text


def test_accented_letters_survive_in_the_pdf_text():
    name = "\N{LATIN CAPITAL LETTER L WITH STROKE}ukasz \N{LATIN CAPITAL LETTER S WITH CARON}imek N\xfa\xf1ez"
    assert name in text_of(layout.render(cert(attendee_name=name)))


def test_font_is_embedded():
    assert b"/FontFile2" in layout.render(cert())


def test_output_is_reproducible():
    assert layout.render(cert()) == layout.render(cert())
    assert layout.render(cert()) != layout.render(cert(attendee_name="Thandi Mokoena"))


def test_long_name_shrinks_then_wraps_but_never_goes_below_the_minimum():
    short = layout.fit("Thandi Mokoena", layout.FONT_BOLD, layout.NAME_SIZES)
    assert short == (layout.NAME_SIZES[0], ["Thandi Mokoena"])

    long_name = "Maximiliana Wilhelmina Theodora Konstantinopoulou-Abernathy van der Westhuizen"
    size, lines = layout.fit(long_name, layout.FONT_BOLD, layout.NAME_SIZES)
    assert len(lines) == 2 and " ".join(lines) == long_name
    assert size >= layout.NAME_SIZES[1]
    text = text_of(layout.render(cert(attendee_name=long_name)))
    assert all(line in text for line in lines)

    assert layout.fit("W" * 70, layout.FONT_BOLD, layout.NAME_SIZES) is None
    assert layout.fit_problem("W" * 70, "Title") is not None


def test_date_does_not_depend_on_locale():
    assert layout.format_date(dt.date(2026, 1, 2)) == "2 January 2026"
