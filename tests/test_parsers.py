"""Parsers against the real committed samples."""
from datetime import date
from pathlib import Path

import pytest

from powerdata.config import load_config
from powerdata.sources import ParseError, cea, grid_india, identify_source, nrldc

RAW = Path(__file__).resolve().parents[1] / "data" / "raw"
cfg = load_config()


def by_state(report):
    return {cfg.state_code_for(r.raw_state_name): r for r in report.rows}


def test_grid_india_parses_states_and_dates():
    rep = grid_india.parse(RAW / "grid_india" / "26.11.26_NLDC_PSP.xls")
    assert rep.period_start == date(2026, 11, 26)
    assert rep.reported_on == date(2026, 11, 27)
    pb = by_state(rep)["PB"]
    assert (pb.energy_met_mu, pb.energy_shortage_mu, pb.energy_requirement_mu) == (159.62, 8.95, None)


def test_grid_india_day_comes_from_filename_not_publication_date(tmp_path):
    # A re-issue published later must still map to the day in its name.
    src = RAW / "grid_india" / "26.11.26_NLDC_PSP.xls"
    renamed = tmp_path / "abc123__26.11.26_NLDC_PSP_reissue.xls"  # bronze-style stored name
    renamed.write_bytes(src.read_bytes())
    assert grid_india.parse(renamed).period_start == date(2026, 11, 26)


def test_nrldc_parses_requirement_and_wrapped_names():
    rep = nrldc.parse(RAW / "nrldc" / "daily241126.pdf")
    assert rep.period_start == date(2026, 11, 24)
    rows = by_state(rep)
    pb = rows["PB"]
    assert (pb.energy_requirement_mu, pb.energy_shortage_mu, pb.energy_met_mu) == (155.96, 2.75, 153.21)
    assert "HP" in rows and "JK" in rows  # names split across two lines in the PDF


def test_cea_reads_status_and_ignores_commented_heading():
    rep = cea.parse(RAW / "cea" / "cea_psp_energy_2026-11_provisional.html")
    assert rep.doc_status == "provisional"
    assert rep.period_start == date(2026, 11, 1) and rep.period_end == date(2026, 11, 30)
    up = by_state(rep)["UP"]
    assert (up.energy_requirement_mu, up.energy_met_mu, up.energy_shortage_mu) == (10816, 10816, 0)


def test_sources_agree_for_scope_states():
    for d in range(24, 31):
        gi = by_state(grid_india.parse(RAW / "grid_india" / f"{d}.11.26_NLDC_PSP.xls"))
        nr = by_state(nrldc.parse(RAW / "nrldc" / f"daily{d}1126.pdf"))
        for st in ("PB", "RJ", "UP"):
            assert gi[st].energy_met_mu == nr[st].energy_met_mu
            assert gi[st].energy_shortage_mu == nr[st].energy_shortage_mu


def test_truncated_file_raises_parse_error(tmp_path):
    bad = tmp_path / "25.11.26_NLDC_PSP.xls"
    bad.write_bytes((RAW / "grid_india" / "25.11.26_NLDC_PSP.xls").read_bytes()[:5000])
    with pytest.raises(ParseError):
        grid_india.parse(bad)


def test_identify_source():
    assert identify_source(RAW / "nrldc" / "daily241126.pdf").source_id == "nrldc_psp"
    assert identify_source(RAW / "grid_india" / "notes.txt") is None


def test_region_totals_and_peaks_are_read():
    gi = grid_india.parse(RAW / "grid_india" / "26.11.26_NLDC_PSP.xls")
    assert gi.region_totals == {"NR": 1225.0, "WR": 1558.6, "SR": 1267.31, "ER": 490.04, "NER": 53.01}
    pb = next(r for r in gi.rows if r.raw_state_name == "Punjab")
    assert (pb.peak_demand_met_mw, pb.peak_shortage_mw) == (9189.0, 0.0)
    bulk = next(r for r in gi.rows if r.raw_state_name.startswith("Bulk Consumer_WR"))
    assert bulk.region == "WR"
    nr = nrldc.parse(RAW / "nrldc" / "daily261126.pdf")
    assert nr.region_totals == {"NR": 1225.09}
    assert round(sum(r.energy_met_mu for r in nr.rows), 2) == 1225.09


def test_every_committed_daily_file_parses():
    gi = sorted((RAW / "grid_india").glob("*.xls"))
    nr = sorted((RAW / "nrldc").glob("*.pdf"))
    assert len(gi) == 30 and len(nr) == 30
    for p in gi:
        assert len(grid_india.parse(p).rows) == 39, p.name
    for p in nr:
        assert len(nrldc.parse(p).rows) == 10, p.name
