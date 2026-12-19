"""Source registry: which files belong to which source and how to parse them.

Every parser returns a ParsedReport in the same shape, so the rest of the pipeline
does not care whether the data came from an XLS, a PDF or an HTML page.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Callable


class ParseError(Exception):
    """The file is not what we expected (layout changed, truncated, wrong report)."""


@dataclass
class ParsedRow:
    raw_state_name: str
    energy_met_mu: float | None
    energy_shortage_mu: float | None
    energy_requirement_mu: float | None  # None when the source does not report it
    peak_demand_met_mw: float | None = None  # maximum demand met during the day
    peak_shortage_mw: float | None = None    # shortage at the time of maximum demand
    region: str | None = None  # set by the parser for non-state rows it can place (e.g. bulk consumers)


@dataclass
class ParsedReport:
    source_id: str
    grain: str  # "day" or "month"
    period_start: date
    period_end: date
    reported_on: date | None  # publication date printed in the document, if any
    doc_status: str  # "final" | "provisional" | "revised" | "unknown"
    rows: list[ParsedRow] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    # Region totals printed in the report itself (energy met, MU), used to check that the
    # state rows we parsed add up: {"NR": 1225.0, ...}
    region_totals: dict[str, float] = field(default_factory=dict)


@dataclass(frozen=True)
class SourceSpec:
    source_id: str
    folder: str  # sub-folder of the landing zone
    filename_pattern: re.Pattern
    grain: str
    parser: Callable[[Path], ParsedReport]
    description: str
    # Regions whose every state must appear in a report from this source (coverage check)
    coverage_regions: tuple[str, ...] = ()


def _registry() -> dict[str, SourceSpec]:
    from . import cea, grid_india, nrldc

    specs = [
        SourceSpec(
            "grid_india_psp",
            "grid_india",
            re.compile(r"^\d{2}\.\d{2}\.\d{2}_NLDC_PSP.*\.xlsx?$", re.I),
            "day",
            grid_india.parse,
            "Grid-India (NLDC) Daily Power Supply Position report, XLS",
            ("NR", "WR", "SR", "ER", "NER"),
        ),
        SourceSpec(
            "nrldc_psp",
            "nrldc",
            re.compile(r"^daily\d{6}.*\.pdf$", re.I),
            "day",
            nrldc.parse,
            "NRLDC Daily Power Supply Position report (Northern Region), PDF",
            ("NR",),
        ),
        SourceSpec(
            "cea_monthly_psp",
            "cea",
            re.compile(r"^cea_psp_energy_\d{4}-\d{2}.*\.html?$", re.I),
            "month",
            cea.parse,
            "CEA monthly Power Supply Position - Energy, HTML",
        ),
    ]
    return {s.source_id: s for s in specs}



def identify_source(path: Path) -> SourceSpec | None:
    """Decide the source from the landing sub-folder and the file name."""
    for spec in SOURCES.values():
        if path.parent.name == spec.folder and spec.filename_pattern.match(path.name):
            return spec
    return None


def to_float(value) -> float | None:
    """Parse numbers like '1,25,282', '0.0', '-' or NaN. Returns None for blanks/dashes."""
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return None if value != value else float(value)  # NaN check
    s = str(value).strip().replace(",", "")
    if s in {"", "-", "--", "NA", "N/A", "nan"}:
        return None
    try:
        return float(s)
    except ValueError as exc:
        raise ParseError(f"Not a number: {value!r}") from exc


# Built last: the parser modules import ParseError/to_float from this module.
SOURCES = _registry()
