"""Data-quality checks. Pure functions over DataFrames so they are easy to test.

Severity:
  FAIL - the value must not be used (gold falls back to the next source, or marks the day MISSING)
  WARN - the value is used, but the gold row is flagged WARN with a note
  INFO - context worth knowing (a revision, a late file); does not change the status
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import date

import pandas as pd

from .sources import grid_india, nrldc

FILENAME_DATE = {"grid_india_psp": grid_india.date_from_filename, "nrldc_psp": nrldc.date_from_filename}


@dataclass
class CheckResult:
    check_name: str
    severity: str
    source_id: str | None
    state_code: str | None
    period_start: date | None
    observed: float | None
    expected: float | None
    message: str

    def as_row(self) -> dict:
        return asdict(self)


def observation_checks(obs: pd.DataFrame, tol: dict) -> list[CheckResult]:
    """Checks on single observations from silver.energy_current (one source, state, day)."""
    out: list[CheckResult] = []
    for r in obs.itertuples(index=False):
        key = dict(source_id=r.source_id, state_code=r.state_code, period_start=r.period_start)
        met, short, req = r.energy_met_mu, r.energy_shortage_mu, r.energy_requirement_mu
        if pd.isna(met) or pd.isna(short):
            out.append(CheckResult("missing_value", "FAIL", **key, observed=None, expected=None,
                                   message="energy met or shortage is blank in the source"))
            continue
        if met < 0 or short < 0:
            out.append(CheckResult("negative_value", "FAIL", **key, observed=min(met, short), expected=0,
                                   message=f"negative energy value (met={met}, shortage={short})"))
        if not pd.isna(req) and abs(req - (met + short)) > tol["identity_tolerance_mu"]:
            out.append(CheckResult("identity_required_eq_met_plus_shortage", "FAIL", **key,
                                   observed=req, expected=met + short,
                                   message=f"requirement {req} != met {met} + shortage {short}"))
        if not pd.isna(r.reported_on):
            lag = (r.reported_on - r.period_start).days
            if lag <= 0:
                out.append(CheckResult("published_before_period_end", "WARN", **key, observed=lag, expected=1,
                                       message=f"report dated {r.reported_on} but covers {r.period_start}"))
            elif lag > tol["late_file_days"]:
                out.append(CheckResult("late_publication", "INFO", **key, observed=lag, expected=1,
                                       message=f"published {lag} days after the day it covers"))
    return out


def file_checks(files: pd.DataFrame) -> list[CheckResult]:
    """Checks per parsed file: filename date vs content date, and out-of-order (late) arrival.

    `files` columns: source_id, original_name, period_start, arrival_seq.
    """
    out: list[CheckResult] = []
    for r in files.itertuples(index=False):
        fn = FILENAME_DATE.get(r.source_id)
        name_date = fn(r.original_name) if fn else None
        if name_date and name_date != r.period_start:
            out.append(CheckResult("filename_date_mismatch", "WARN", r.source_id, None, r.period_start,
                                   None, None, f"{r.original_name}: file name says {name_date}, content says {r.period_start}"))
        newer_already = files[(files.source_id == r.source_id) & (files.arrival_seq < r.arrival_seq)
                              & (files.period_start > r.period_start)]
        if len(newer_already):
            out.append(CheckResult("late_arrival", "INFO", r.source_id, None, r.period_start, None, None,
                                   f"{r.original_name} arrived after data for a later day "
                                   f"({newer_already.period_start.max()}) was already loaded"))
    return out


def revision_checks(versions: pd.DataFrame) -> list[CheckResult]:
    """Where a source published the same state-day more than once with different numbers.

    `versions` = all silver rows for the scope (not only current), with a 'is_current' column.
    """
    out: list[CheckResult] = []
    for (src, st, day), g in versions.groupby(["source_id", "state_code", "period_start"]):
        if len(g) < 2:
            continue
        cur = g[g.is_current].iloc[0]
        others = g[~g.is_current]
        for o in others.itertuples(index=False):
            if (o.energy_met_mu, o.energy_shortage_mu) != (cur.energy_met_mu, cur.energy_shortage_mu):
                out.append(CheckResult("revised_value", "INFO", src, st, day, cur.energy_shortage_mu,
                                       o.energy_shortage_mu,
                                       f"value revised: met {o.energy_met_mu}->{cur.energy_met_mu}, "
                                       f"shortage {o.energy_shortage_mu}->{cur.energy_shortage_mu} "
                                       f"(publication {o.reported_on} superseded by {cur.reported_on})"))
            else:
                out.append(CheckResult("republished_same_value", "INFO", src, st, day, None, None,
                                       "re-published with identical values"))
    return out


def cross_source_check(primary: pd.Series, secondary: pd.Series, tol_pct: float, key: dict) -> CheckResult | None:
    """Compare energy supplied between the selected source and the other daily source."""
    a, b = primary.energy_met_mu, secondary.energy_met_mu
    if pd.isna(a) or pd.isna(b) or a == 0:
        return None
    diff = abs(a - b) / a * 100
    if diff > tol_pct:
        return CheckResult("cross_source_mismatch", "WARN", None, **key, observed=b, expected=a,
                           message=f"{secondary.source_id} says {b} MU supplied vs {a} in {primary.source_id} "
                                   f"({diff:.2f}% apart)")
    return None


def outlier_checks(daily: pd.DataFrame, tol_pct: float) -> list[CheckResult]:
    """Flag days whose supply is far from the state's median over the window."""
    out: list[CheckResult] = []
    for st, g in daily.dropna(subset=["energy_supplied_mu"]).groupby("state_code"):
        med = g.energy_supplied_mu.median()
        if not med:
            continue
        for r in g.itertuples(index=False):
            dev = abs(r.energy_supplied_mu - med) / med * 100
            if dev > tol_pct:
                out.append(CheckResult("supply_outlier", "WARN", r.selected_source, st, r.date,
                                       r.energy_supplied_mu, med,
                                       f"supply {r.energy_supplied_mu} MU is {dev:.0f}% away from the window median {med:.1f}"))
    return out


def monthly_plausibility(window: pd.DataFrame, cea: pd.DataFrame, tol_pct: float) -> tuple[pd.DataFrame, list[CheckResult]]:
    """Compare the window's average daily supply with CEA's monthly average daily supply.

    This is a plausibility check, not a reconciliation: 7 days cannot be reconciled with a month.
    """
    out: list[CheckResult] = []
    rows = []
    for c in cea.itertuples(index=False):
        days_in_month = (c.period_end - c.period_start).days + 1
        w = window[(window.state_code == c.state_code)
                   & (window.date >= c.period_start) & (window.date <= c.period_end)].energy_supplied_mu.dropna()
        cea_avg = c.energy_met_mu / days_in_month if c.energy_met_mu is not None else None
        w_avg = w.mean() if len(w) else None
        diff = (w_avg - cea_avg) / cea_avg * 100 if (w_avg is not None and cea_avg) else None
        rows.append(dict(state_code=c.state_code, month=c.period_start, cea_doc_status=c.doc_status,
                         cea_required_mu=c.energy_requirement_mu, cea_supplied_mu=c.energy_met_mu,
                         cea_not_supplied_mu=c.energy_shortage_mu, cea_avg_daily_supplied_mu=cea_avg,
                         window_days=len(w), window_avg_daily_supplied=w_avg, diff_pct=diff))
        if c.doc_status == "provisional":
            out.append(CheckResult("monthly_reference_provisional", "INFO", c.source_id, c.state_code, c.period_start,
                                   None, None, "CEA monthly figures are provisional and may be revised"))
        if diff is not None and abs(diff) > tol_pct:
            out.append(CheckResult("monthly_plausibility", "WARN", c.source_id, c.state_code, c.period_start,
                                   w_avg, cea_avg,
                                   f"window average {w_avg:.1f} MU/day vs CEA month average {cea_avg:.1f} ({diff:+.1f}%)"))
    return pd.DataFrame(rows), out
