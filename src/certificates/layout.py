"""The certificate page: font, fitting rules and drawing, all in code."""

from __future__ import annotations

import datetime as dt
import io
from dataclasses import dataclass
from functools import cache
from pathlib import Path

import reportlab
from reportlab.lib.colors import HexColor
from reportlab.lib.pagesizes import A4, landscape
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas

# Bitstream Vera ships inside the reportlab package under a licence that allows embedding and
# redistribution, so the repository carries no font file of its own.
FONT = "CertificateSans"
FONT_BOLD = "CertificateSans-Bold"
_FONT_FILES = {FONT: "Vera.ttf", FONT_BOLD: "VeraBd.ttf"}

PAGE_WIDTH, PAGE_HEIGHT = landscape(A4)
TEXT_WIDTH = PAGE_WIDTH - 2 * 110

# Text shrinks from the largest size to the smallest readable one, then wraps onto a second line.
NAME_SIZES = (34, 18)
TITLE_SIZES = (20, 12)

INK = HexColor("#1F2933")
ACCENT = HexColor("#1F6F78")
MONTHS = (
    "January", "February", "March", "April", "May", "June",
    "July", "August", "September", "October", "November", "December",
)  # fmt: skip


@dataclass(frozen=True)
class CertificateData:
    """Everything printed on one certificate."""

    number: str
    event_id: str
    event_title: str
    event_date: dt.date
    attendee_id: str
    attendee_name: str


@cache
def _register_fonts() -> None:
    folder = Path(reportlab.__file__).parent / "fonts"
    for name, file_name in _FONT_FILES.items():
        pdfmetrics.registerFont(TTFont(name, str(folder / file_name)))


@cache
def _covered() -> frozenset[int]:
    _register_fonts()
    regular = set(pdfmetrics.getFont(FONT).face.charToGlyph)
    bold = set(pdfmetrics.getFont(FONT_BOLD).face.charToGlyph)
    return frozenset(regular & bold)


def unsupported_characters(text: str) -> str:
    """Return the characters of text that the certificate font has no letter for, in order."""
    covered = _covered()
    seen: list[str] = []
    for ch in text:
        if ord(ch) not in covered and ch not in seen:
            seen.append(ch)
    return "".join(seen)


def fit(text: str, font: str, sizes: tuple[int, int]) -> tuple[int, list[str]] | None:
    """Find the largest size at which text fits the text width on one line, or else on two.

    Returns:
        The font size and the lines, or None when the text does not fit at the smallest size.
    """
    _register_fonts()
    largest, smallest = sizes
    for size in range(largest, smallest - 1, -1):
        if pdfmetrics.stringWidth(text, font, size) <= TEXT_WIDTH:
            return size, [text]
    words = text.split(" ")
    splits = [(" ".join(words[:i]), " ".join(words[i:])) for i in range(1, len(words))]
    for size in range(largest, smallest - 1, -1):
        fitting = [
            pair for pair in splits if all(pdfmetrics.stringWidth(p, font, size) <= TEXT_WIDTH for p in pair)
        ]
        if fitting:
            best = min(fitting, key=lambda pair: max(pdfmetrics.stringWidth(p, font, size) for p in pair))
            return size, list(best)
    return None


def fit_problem(name: str, title: str) -> str | None:
    """Explain why a name or title cannot be printed readably, or return None if both fit."""
    if fit(name, FONT_BOLD, NAME_SIZES) is None:
        return f"attendee_name does not fit on two lines at {NAME_SIZES[1]} pt"
    if fit(title, FONT_BOLD, TITLE_SIZES) is None:
        return f"event_title does not fit on two lines at {TITLE_SIZES[1]} pt"
    return None


def format_date(day: dt.date) -> str:
    """Write a date as '7 November 2026', whatever the machine's locale."""
    return f"{day.day} {MONTHS[day.month - 1]} {day.year}"


def render(cert: CertificateData) -> bytes:
    """Draw one certificate and return the PDF bytes.

    The output is byte-for-byte the same for the same data and reportlab version, which lets a
    re-run recognise a file it placed before a crash.

    Raises:
        ValueError: If the name or title does not fit; rows are checked before this is reached.
    """
    _register_fonts()
    name_fit = fit(cert.attendee_name, FONT_BOLD, NAME_SIZES)
    title_fit = fit(cert.event_title, FONT_BOLD, TITLE_SIZES)
    if name_fit is None or title_fit is None:
        raise ValueError(fit_problem(cert.attendee_name, cert.event_title))

    buffer = io.BytesIO()
    pdf = canvas.Canvas(buffer, pagesize=(PAGE_WIDTH, PAGE_HEIGHT), invariant=1)
    pdf.setTitle(f"Certificate {cert.number}")
    pdf.setSubject(f"Attendance certificate for event {cert.event_id}")

    pdf.setStrokeColor(ACCENT)
    pdf.setLineWidth(3)
    pdf.rect(28, 28, PAGE_WIDTH - 56, PAGE_HEIGHT - 56)
    pdf.setLineWidth(0.75)
    pdf.rect(38, 38, PAGE_WIDTH - 76, PAGE_HEIGHT - 76)

    centre = PAGE_WIDTH / 2
    y = PAGE_HEIGHT - 105
    pdf.setFillColor(ACCENT)
    pdf.setFont(FONT_BOLD, 12)
    pdf.drawCentredString(centre, y, "C O M M U N I T Y   W O R K S H O P")
    y -= 52
    pdf.setFillColor(INK)
    pdf.setFont(FONT_BOLD, 30)
    pdf.drawCentredString(centre, y, "Certificate of Attendance")
    pdf.setStrokeColor(ACCENT)
    pdf.setLineWidth(1)
    pdf.line(centre - 60, y - 18, centre + 60, y - 18)

    y -= 66
    pdf.setFont(FONT, 13)
    pdf.drawCentredString(centre, y, "This certifies that")
    y = _draw_lines(pdf, centre, y - 18, name_fit)
    y -= 20 + 13
    pdf.setFont(FONT, 13)
    pdf.drawCentredString(centre, y, "attended")
    y = _draw_lines(pdf, centre, y - 14, title_fit)
    y -= 16 + 13
    pdf.setFont(FONT, 13)
    pdf.drawCentredString(centre, y, f"on {format_date(cert.event_date)}")

    pdf.setFont(FONT, 9)
    pdf.drawString(60, 56, f"Certificate {cert.number}")
    pdf.drawRightString(PAGE_WIDTH - 60, 56, f"Event {cert.event_id}  |  Attendee {cert.attendee_id}")
    pdf.showPage()
    pdf.save()
    return buffer.getvalue()


def _draw_lines(pdf: canvas.Canvas, centre: float, top: float, fitted: tuple[int, list[str]]) -> float:
    """Draw centred bold lines starting below top and return the lowest point of the text."""
    size, lines = fitted
    pdf.setFont(FONT_BOLD, size)
    baseline = top - size
    for index, line in enumerate(lines):
        pdf.drawCentredString(centre, baseline - index * size * 1.2, line)
    return baseline - (len(lines) - 1) * size * 1.2 - size * 0.25
