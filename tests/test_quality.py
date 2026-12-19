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
