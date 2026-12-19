"""End-to-end pipeline behaviour: idempotency, fallback, late files, corrections, failures."""
import shutil
from datetime import date
from pathlib import Path

import duckdb
import pytest

from powerdata.config import load_config
from powerdata.pipeline import run

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "data" / "raw"
DEMO = ROOT / "data" / "demo"


@pytest.fixture
def ws(tmp_path):
    cfg = load_config(overrides={
        "landing": str(tmp_path / "landing"),
        "warehouse": str(tmp_path / "wh.duckdb"),
        "bronze_store": str(tmp_path / "bronze"),
        "outputs": str(tmp_path / "out"),
    })

    def land(src: Path, folder: str, name: str | None = None):
        d = cfg.landing / folder
        d.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, d / (name or src.name))

    def q(sql, params=None):
        con = duckdb.connect(str(cfg.warehouse), read_only=True)
        try:
            return con.execute(sql, params or []).fetchall()
        finally:
            con.close()

    return cfg, land, q


def land_all(land):
    for d in range(24, 31):
        land(RAW / "grid_india" / f"{d}.11.26_NLDC_PSP.xls", "grid_india")
        land(RAW / "nrldc" / f"daily{d}1126.pdf", "nrldc")
    land(RAW / "cea" / "cea_psp_energy_2026-11_provisional.html", "cea")


def gold(q):
    return q("SELECT state_code, date, energy_required_mu, energy_supplied_mu, energy_shortfall_mu, "
             "selected_source, quality_status FROM gold.state_daily_energy ORDER BY 1, 2")


def test_full_load_produces_21_ok_rows(ws):
    cfg, land, q = ws
    land_all(land)
    r = run(cfg, verbose=False)
    assert r.status == "success"
    rows = gold(q)
    assert len(rows) == 21
    assert all(row[6] == "OK" for row in rows)
    # required = supplied + shortfall everywhere
    assert all(abs(row[2] - (row[3] + row[4])) < 1e-9 for row in rows)
    assert (cfg.outputs / "gold_state_daily_energy.csv").exists()


def test_rerun_is_idempotent(ws):
    cfg, land, q = ws
    land_all(land)
    run(cfg, verbose=False)
    before = (gold(q), q("SELECT count(*) FROM silver.energy_observation"))
    csv_before = (cfg.outputs / "gold_state_daily_energy.csv").read_bytes()
    r = run(cfg, verbose=False)
    assert r.stats.new == 0 and r.stats.duplicate == 15 and r.gold_rows_changed == 0
    assert (gold(q), q("SELECT count(*) FROM silver.energy_observation")) == before
    assert (cfg.outputs / "gold_state_daily_energy.csv").read_bytes() == csv_before


def test_duplicate_under_new_name_is_skipped(ws):
    cfg, land, q = ws
    land_all(land)
    run(cfg, verbose=False)
    land(RAW / "grid_india" / "24.11.26_NLDC_PSP.xls", "grid_india", "24.11.26_NLDC_PSP (copy).xls")
    r = run(cfg, verbose=False)
    assert r.stats.new == 0 and r.gold_rows_changed == 0


def test_fallback_then_late_primary_file(ws):
    cfg, land, q = ws
    land(RAW / "nrldc" / "daily271126.pdf", "nrldc")
    run(cfg, verbose=False)
    row = q("SELECT selected_source, quality_status FROM gold.state_daily_energy "
            "WHERE state_code='PB' AND date = DATE '2026-11-27'")[0]
    assert row == ("nrldc_psp", "WARN")
    # a day with no file at all is MISSING, not filled
    assert q("SELECT quality_status, energy_supplied_mu FROM gold.state_daily_energy "
             "WHERE state_code='PB' AND date = DATE '2026-11-24'")[0] == ("MISSING", None)

    land(RAW / "grid_india" / "27.11.26_NLDC_PSP.xls", "grid_india")
    run(cfg, verbose=False)
    row = q("SELECT selected_source, quality_status FROM gold.state_daily_energy "
            "WHERE state_code='PB' AND date = DATE '2026-11-27'")[0]
    assert row == ("grid_india_psp", "OK")


def test_correction_replaces_value_and_keeps_history(ws):
    cfg, land, q = ws
    land_all(land)
    run(cfg, verbose=False)
    land(DEMO / "grid_india" / "26.11.26_NLDC_PSP_REVISED_SIMULATED.xlsx", "grid_india")
    r = run(cfg, verbose=False)
    pb26 = q("SELECT energy_supplied_mu, energy_shortfall_mu, quality_status FROM gold.state_daily_energy "
             "WHERE state_code='PB' AND date = DATE '2026-11-26'")[0]
    assert pb26 == (163.62, 4.95, "WARN")  # WARN: now disagrees with NRLDC
    # other days untouched
    assert q("SELECT energy_supplied_mu FROM gold.state_daily_energy "
             "WHERE state_code='PB' AND date = DATE '2026-11-28'")[0][0] == 168.12
    versions = q("SELECT count(*) FROM silver.energy_observation WHERE state_code='PB' "
                 "AND period_start = DATE '2026-11-26' AND source_id='grid_india_psp'")[0][0]
    assert versions == 2
    assert q("SELECT change_type FROM ops.gold_change_log WHERE run_id = ? AND state_code='PB'",
             [r.run_id]) == [("updated",)]


def test_older_version_arriving_late_does_not_override(ws):
    cfg, land, q = ws
    # the corrected (newer) publication arrives first, the original (older) one afterwards
    land(DEMO / "grid_india" / "26.11.26_NLDC_PSP_REVISED_SIMULATED.xlsx", "grid_india")
    run(cfg, verbose=False)
    land(RAW / "grid_india" / "26.11.26_NLDC_PSP.xls", "grid_india")
    run(cfg, verbose=False)
    assert q("SELECT energy_supplied_mu FROM gold.state_daily_energy "
             "WHERE state_code='PB' AND date = DATE '2026-11-26'")[0][0] == 163.62


def test_corrupt_file_fails_without_breaking_gold(ws):
    cfg, land, q = ws
    land_all(land)
    run(cfg, verbose=False)
    before = gold(q)
    land(DEMO / "grid_india" / "25.11.26_NLDC_PSP_CORRUPT_SIMULATED.xls", "grid_india")
    statuses = [run(cfg, verbose=False).status for _ in range(4)]
    assert statuses == ["partial", "partial", "partial", "success"]  # quarantined after 3 attempts
    assert gold(q) == before
    assert q("SELECT status, attempts FROM bronze.file_manifest WHERE original_name LIKE '%CORRUPT%'")[0] == (
        "quarantined", 3)


def test_scope_change_needs_no_new_downloads(ws):
    cfg, land, q = ws
    land_all(land)
    run(cfg, verbose=False)
    cfg.states.append("HR")  # requirement change: add Haryana
    run(cfg, verbose=False)
    assert q("SELECT count(*) FROM gold.state_daily_energy WHERE state_code='HR'")[0][0] == 7
    # CEA lists every state, so the monthly reference appears too
    assert q("SELECT count(*) FROM gold.state_monthly_reference WHERE state_code='HR'")[0][0] == 1


def test_agent_offline_answers_and_refuses_out_of_scope(ws):
    from powerdata.agent import answer_offline

    cfg, land, q = ws
    land_all(land)
    run(cfg, verbose=False)
    a = answer_offline("What was Punjab's total shortfall?", cfg)
    assert "30.57" in a and "quality" in a.lower()
    assert "Not in this dataset" in answer_offline("shortfall in Gujarat", cfg)
    assert "Outside the covered period" in answer_offline("Punjab shortfall on 2026-12-05", cfg)


def test_stale_draft_after_correction_changes_nothing(ws):
    cfg, land, q = ws
    land_all(land)
    land(DEMO / "grid_india" / "26.11.26_NLDC_PSP_REVISED_SIMULATED.xlsx", "grid_india")
    run(cfg, verbose=False)
    before = gold(q)
    land(DEMO / "grid_india" / "26.11.26_NLDC_PSP_DRAFT_SIMULATED.xlsx", "grid_india")  # older, arrives last
    run(cfg, verbose=False)
    assert gold(q) == before
    assert q("SELECT built_from_simulated FROM gold.state_daily_energy "
             "WHERE state_code='PB' AND date = DATE '2026-11-26'")[0][0] is True
    assert q("SELECT count(*) FROM gold.state_daily_energy WHERE built_from_simulated")[0][0] == 3


def test_full_month_reconciles_with_cea_and_finds_real_source_errors(ws):
    cfg, land, q = ws
    for p in (RAW / "grid_india").glob("*.xls"):
        land(p, "grid_india")
    for p in (RAW / "nrldc").glob("*.pdf"):
        land(p, "nrldc")
    land(RAW / "cea" / "cea_psp_energy_2026-11_provisional.html", "cea")
    run(cfg, verbose=False)
    rec = q("SELECT state_code, daily_days_covered, supplied_diff_pct, daily_sum_shortfall_mu "
            "FROM gold.state_monthly_reference ORDER BY 1")
    assert [r[1] for r in rec] == [30, 30, 30]
    assert all(abs(r[2]) < 1.0 for r in rec)
    assert round(rec[0][3], 2) == 49.37  # Punjab; CEA says 49.0
    # Grid-India's own WR totals disagree with its state rows on 3 and 9 Nov (Madhya Pradesh figure)
    found = q("SELECT period_start FROM ops.dq_result WHERE check_name = 'region_total_mismatch' ORDER BY 1")
    assert found == [(date(2026, 11, 3),), (date(2026, 11, 9),)]
    # product stays 21 rows, all OK
    assert q("SELECT count(*), count(*) FILTER (WHERE quality_status = 'OK') FROM gold.state_daily_energy")[0] == (21, 21)
