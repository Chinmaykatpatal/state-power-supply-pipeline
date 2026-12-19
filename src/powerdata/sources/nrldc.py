"""Parser for the NRLDC Daily Operation Report (PDF), section 2(A) on page 1.

Header line:  'Power Supply Position in Northern Region For 24-Nov-2026  Date of Reporting: 25-Nov-2026'
Section 2(A) "State's Load Details (At State Periphery) in MU" has 13 numbers per state:
  Thermal Hydro Gas Solar Wind Others Total | DrawalSch ActDrawal UI | Requirement Shortage Consumption
We use the last three. Some state names wrap onto two lines ('HIMACHAL' / '<numbers>' / 'PRADESH').
The final 'Region' row is the report's own Northern Region total; we keep it to check the state rows add up.
"""
from __future__ import annotations

import re
from datetime import date, datetime
from pathlib import Path

import pdfplumber

from . import ParsedReport, ParsedRow, ParseError, to_float

NUM = r"-?[\d,]+(?:\.\d+)?"
ROW_RE = re.compile(rf"^(?P<name>[A-Za-z&().\s]*?)\s*(?P<nums>(?:{NUM}\s+){{12}}{NUM})\s*$")


def _text(path: Path) -> str:
    try:
        with pdfplumber.open(path) as pdf:
            if not pdf.pages:
                raise ParseError("PDF has no pages")
            return pdf.pages[0].extract_text() or ""
    except ParseError:
        raise
    except Exception as exc:
        raise ParseError(f"Cannot read PDF: {exc}") from exc


def parse(path: Path) -> ParsedReport:
    text = _text(path)
    compact = text.replace(" ", "")
    m = re.search(r"For(\d{2}-[A-Za-z]{3}-\d{4})DateofReporting:(\d{2}-[A-Za-z]{3}-\d{4})", compact)
    if not m:
        raise ParseError("Report date header not found")
    day = datetime.strptime(m.group(1), "%d-%b-%Y").date()
    reported_on = datetime.strptime(m.group(2), "%d-%b-%Y").date()

    lines = text.splitlines()
    try:
        start = next(i for i, l in enumerate(lines) if l.replace(" ", "").startswith("2(A)"))
        end = next(i for i, l in enumerate(lines) if i > start and l.replace(" ", "").startswith("2(B)"))
    except StopIteration:
        raise ParseError("Section 2(A) not found") from None

    rows: list[ParsedRow] = []
    region_totals: dict[str, float] = {}
    section = lines[start:end]
    for i, line in enumerate(section):
        mm = ROW_RE.match(line.strip())
        if not mm:
            continue
        name = mm.group("name").strip()
        if not name:  # wrapped name: previous line + next line
            prev = section[i - 1].strip() if i > 0 else ""
            nxt = section[i + 1].strip() if i + 1 < len(section) else ""
            name = f"{prev} {nxt}".strip()
        nums = mm.group("nums").split()
        req, short, cons = (to_float(n) for n in nums[-3:])
        if name.lower().startswith("region"):
            if cons is not None:
                region_totals["NR"] = cons
            continue
        rows.append(ParsedRow(name, cons, short, req, region="NR"))
    if not rows:
        raise ParseError("No state rows parsed from section 2(A)")

    return ParsedReport(
        source_id="nrldc_psp",
        grain="day",
        period_start=day,
        period_end=day,
        reported_on=reported_on,
        doc_status="final",
        rows=rows,
        region_totals=region_totals,
    )


def date_from_filename(name: str) -> date | None:
    m = re.match(r"^daily(\d{2})(\d{2})(\d{2})", name)
    return date(2000 + int(m.group(3)), int(m.group(2)), int(m.group(1))) if m else None
