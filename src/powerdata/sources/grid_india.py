"""Parser for the Grid-India (NLDC) Daily PSP report (sheet MOP_E).

The covered day comes from the file name (see parse()), not from the sheet.

Layout (as of Nov-Dec 2026):
  row ~3 : 'Report for previous day' ... 'Date of Reporting:' <date>
  section 'C. Power Supply Position in States' with a two-row header; columns include
  'Energy Met (MU)' and 'Energy Shortage (MU)'. States are listed in column 1 until section 'D.'.

We find rows and columns by their labels, never by fixed positions, so a moved column
is handled and a removed column fails loudly with ParseError.
"""
from __future__ import annotations

import os
import re
from datetime import date, datetime, timedelta
from pathlib import Path

import pandas as pd

from . import ParsedReport, ParsedRow, ParseError, to_float

SHEET = "MOP_E"


def _cell_text(v) -> str:
    return "" if pd.isna(v) else re.sub(r"\s+", " ", str(v)).strip()


def _find_reporting_date(df: pd.DataFrame) -> date:
    for r in range(min(15, len(df))):
        row = [_cell_text(v) for v in df.iloc[r].tolist()]
        for c, text in enumerate(row):
            if text.lower().startswith("date of reporting"):
                for v in df.iloc[r, c + 1 :].tolist():
                    if isinstance(v, (datetime, pd.Timestamp)):
                        return v.date()
                    t = _cell_text(v)
                    if t:
                        for fmt in ("%d-%b-%Y", "%d-%m-%Y", "%d.%m.%Y", "%Y-%m-%d %H:%M:%S"):
                            try:
                                return datetime.strptime(t, fmt).date()
                            except ValueError:
                                pass
                raise ParseError("'Date of Reporting' label found but no readable date next to it")
    raise ParseError("'Date of Reporting' not found")


def parse(path: Path) -> ParsedReport:
    try:
        kwargs = {}
        if path.suffix.lower() == ".xls":  # silence xlrd's own warnings; failures still raise
            kwargs["engine_kwargs"] = {"logfile": open(os.devnull, "w")}
        df = pd.read_excel(path, sheet_name=SHEET, header=None, **kwargs)
    except ParseError:
        raise
    except Exception as exc:  # corrupt/truncated file, missing sheet, ...
        raise ParseError(f"Cannot read sheet {SHEET}: {exc}") from exc

    reported_on = _find_reporting_date(df)

    col0 = [_cell_text(v) for v in df[0].tolist()]
    try:
        sec_c = next(i for i, t in enumerate(col0) if t.startswith("C. Power Supply Position in St"))
    except StopIteration:
        raise ParseError("Section 'C. Power Supply Position in States' not found") from None
    sec_d = next((i for i, t in enumerate(col0) if i > sec_c and t.startswith("D.")), len(df))

    # Two header rows under the section title; join them per column.
    headers = {}
    for c in range(df.shape[1]):
        joined = " ".join(_cell_text(df.iat[r, c]) for r in (sec_c + 1, sec_c + 2)).lower()
        headers[c] = joined
    met_col = next((c for c, h in headers.items() if "energy met" in h), None)
    short_col = next((c for c, h in headers.items() if "energy" in h and "shortage (mu)" in h), None)
    state_col = next((c for c, h in headers.items() if "states" in h), None)
    if None in (met_col, short_col, state_col):
        raise ParseError(f"Expected columns not found in section C header: {headers}")

    rows: list[ParsedRow] = []
    for r in range(sec_c + 3, sec_d):
        name = _cell_text(df.iat[r, state_col])
        if not name:
            continue
        met = to_float(df.iat[r, met_col])
        short = to_float(df.iat[r, short_col])
        rows.append(ParsedRow(name, met, short, None))
    if not rows:
        raise ParseError("No state rows found in section C")

    # Which day does the report cover? The sheet only says "Report for previous day" next to
    # the publication date, and a corrected re-issue is published later for the SAME day.
    # So the day comes from Grid-India's file-name convention (DD.MM.YY_NLDC_PSP...), and the
    # publication date is kept separately as the version marker. Fallback: publication - 1 day.
    notes = []
    original_name = path.name.split("__", 1)[-1]  # bronze copies are stored as <sha>__<name>
    report_day = date_from_filename(original_name)
    if report_day is None:
        report_day = reported_on - timedelta(days=1)
        notes.append("day taken from 'Date of Reporting' minus one: file name has no date")
    return ParsedReport(
        notes=notes,
        source_id="grid_india_psp",
        grain="day",
        period_start=report_day,
        period_end=report_day,
        reported_on=reported_on,
        doc_status="final",
        rows=rows,
    )


def date_from_filename(name: str) -> date | None:
    m = re.match(r"^(\d{2})\.(\d{2})\.(\d{2})_", name)
    return date(2000 + int(m.group(3)), int(m.group(2)), int(m.group(1))) if m else None
