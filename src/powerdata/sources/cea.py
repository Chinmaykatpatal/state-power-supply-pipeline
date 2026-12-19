"""Parser for the CEA monthly 'Power Supply Position - Energy' report (HTML page).

The page has a heading saying whether the figures are Provisional or Revised, and a table
with one <tr> per state: name ('हिन्दी / English') followed by 8 numbers:
  month: Requirement, Supplied, Not Supplied, %   |   financial-year-to-date: same four.
HTML comments contain an inactive 'Revised' heading, so comments must be ignored.
"""
from __future__ import annotations

import calendar
import re
from datetime import date
from html.parser import HTMLParser
from pathlib import Path

from . import ParsedReport, ParsedRow, ParseError, to_float

MONTHS = {m.lower(): i for i, m in enumerate(calendar.month_name) if m}


class _TableReader(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.rows: list[list[str]] = []
        self.headings: list[str] = []
        self.title = ""
        self._row: list[str] | None = None
        self._cell: list[str] | None = None
        self._in = ""

    def handle_starttag(self, tag, attrs):
        if tag == "tr":
            self._row = []
        elif tag in ("td", "th") and self._row is not None:
            self._cell = []
        elif tag in ("h1", "h2", "title"):
            self._in = tag
            self._cell = []

    def handle_endtag(self, tag):
        if tag in ("td", "th") and self._row is not None and self._cell is not None:
            self._row.append(" ".join("".join(self._cell).split()))
            self._cell = None
        elif tag == "tr" and self._row is not None:
            self.rows.append(self._row)
            self._row = None
        elif tag in ("h1", "h2", "title") and self._in == tag:
            text = " ".join("".join(self._cell or []).split())
            if tag == "title":
                self.title = text
            else:
                self.headings.append(text)
            self._in = ""
            self._cell = None

    def handle_data(self, data):
        if self._cell is not None:
            self._cell.append(data)

    # handle_comment is intentionally not overridden: comment text is ignored.


def parse(path: Path) -> ParsedReport:
    try:
        html = path.read_text(encoding="utf-8")
    except Exception as exc:
        raise ParseError(f"Cannot read HTML: {exc}") from exc
    reader = _TableReader()
    reader.feed(html)

    m = re.search(r"Energy\s*-\s*([A-Za-z]+),\s*(\d{4})", reader.title)
    if not m or m.group(1).lower() not in MONTHS:
        raise ParseError(f"Month not found in page title: {reader.title!r}")
    year, month = int(m.group(2)), MONTHS[m.group(1).lower()]

    heading = " ".join(reader.headings).lower()
    status = "provisional" if "provisional" in heading else "revised" if "revised" in heading else "unknown"

    rows: list[ParsedRow] = []
    for cells in reader.rows:
        if len(cells) != 9 or not re.fullmatch(r"[\d,]+", cells[1] or "x"):
            continue
        name = cells[0].split("/")[-1].strip()
        name = re.sub(r"\(.*?\)", "", name).strip()  # drop footnote markers like (*) (#)
        req, sup, ens = to_float(cells[1]), to_float(cells[2]), to_float(cells[3])
        rows.append(ParsedRow(name, sup, ens, req))
    if not rows:
        raise ParseError("No state rows found in CEA table")

    return ParsedReport(
        source_id="cea_monthly_psp",
        grain="month",
        period_start=date(year, month, 1),
        period_end=date(year, month, calendar.monthrange(year, month)[1]),
        reported_on=None,
        doc_status=status,
        rows=rows,
    )
