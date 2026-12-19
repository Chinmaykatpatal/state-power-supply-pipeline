"""Unit tests for individual quality checks."""
from datetime import date

import pandas as pd

from powerdata import quality as q

TOL = {"identity_tolerance_mu": 0.05, "late_file_days": 2}


def obs(**kw):
    base = dict(source_id="nrldc_psp", state_code="PB", period_start=date(2026, 11, 24),
                energy_met_mu=153.21, energy_shortage_mu=2.75, energy_requirement_mu=155.96,
                reported_on=date(2026, 11, 25))
    base.update(kw)
    return pd.DataFrame([base])


def names(results):
    return {(r.check_name, r.severity) for r in results}


def test_clean_observation_passes():
    assert q.observation_checks(obs(), TOL) == []


def test_identity_violation_is_fail():
    assert ("identity_required_eq_met_plus_shortage", "FAIL") in names(
        q.observation_checks(obs(energy_requirement_mu=170.0), TOL))


def test_missing_and_negative_values_fail():
    assert ("missing_value", "FAIL") in names(q.observation_checks(obs(energy_met_mu=None), TOL))
    assert ("negative_value", "FAIL") in names(q.observation_checks(obs(energy_shortage_mu=-1.0), TOL))


def test_publication_timing():
    assert ("published_before_period_end", "WARN") in names(
        q.observation_checks(obs(reported_on=date(2026, 11, 24)), TOL))
    assert ("late_publication", "INFO") in names(
        q.observation_checks(obs(reported_on=date(2026, 11, 30)), TOL))


def test_cross_source_mismatch():
    a = pd.Series(dict(source_id="grid_india_psp", energy_met_mu=100.0))
    b = pd.Series(dict(source_id="nrldc_psp", energy_met_mu=102.0))
    key = dict(state_code="PB", period_start=date(2026, 11, 24))
    assert q.cross_source_check(a, b, 1.0, key).severity == "WARN"
    assert q.cross_source_check(a, b, 5.0, key) is None


def test_outlier():
    daily = pd.DataFrame(dict(state_code=["PB"] * 5, date=[date(2026, 11, d) for d in range(24, 29)],
                              energy_supplied_mu=[150, 152, 151, 400, 149], selected_source="grid_india_psp"))
    res = q.outlier_checks(daily, 25.0)
    assert len(res) == 1 and res[0].period_start == date(2026, 11, 27)


def test_report_structure_checks():
    from powerdata.config import load_config
    cfg = load_config()
    nr_states = [c for c, s in cfg.state_ref.items() if s.region == "NR"]
    rows = [dict(file_sha256="f1", source_id="nrldc_psp", original_name="daily261126.pdf",
                 period_start=date(2026, 11, 26), state_code=c, raw_state_name=c, raw_region="NR",
                 energy_met_mu=10.0) for c in nr_states if c != "HP"]                       # HP missing
    rows.append({**rows[0], "raw_state_name": "PB #2"})                                   # duplicate
    rows.append({**rows[0], "state_code": None, "raw_state_name": "Ladakh New"})          # unknown label
    rows.append({**rows[0], "state_code": None, "raw_state_name": "NRISTSBulk Consumers"})  # known non-state
    totals = pd.DataFrame([dict(file_sha256="f1", region="NR", energy_met_mu=200.0)])     # rows sum to 110
    res = q.report_structure_checks(pd.DataFrame(rows), totals, cfg, 1.0)
    assert names(res) == {("duplicate_state_in_report", "FAIL"), ("state_missing_from_report", "WARN"),
                          ("unmapped_label", "WARN"), ("region_total_mismatch", "WARN")}
    assert [r.state_code for r in res if r.severity == "FAIL"] == ["PB"]
    assert all(r.file_sha256 == "f1" for r in res)


def test_simulated_file_is_flagged():
    files = pd.DataFrame([dict(file_sha256="x", source_id="grid_india_psp",
                               original_name="26.11.26_NLDC_PSP_REVISED_SIMULATED.xlsx",
                               period_start=date(2026, 11, 26), arrival_seq=1)])
    assert names(q.file_checks(files)) == {("simulated_input", "WARN")}
