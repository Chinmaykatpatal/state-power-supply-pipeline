"""GOLD: pick one trusted value per state-day using the source-priority rule, attach quality info.

Gold is rebuilt completely from silver on every run, inside one transaction. With 21 rows
that is instant and makes reruns trivially idempotent. Every row that changes is written to
ops.gold_change_log so corrections are visible. (At national scale we would rebuild only the
date partitions touched by new silver rows; the rule stays the same.)
"""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime

import duckdb
import pandas as pd

from . import quality as q
from .config import Config

VALUE_COLS = ["energy_required_mu", "energy_supplied_mu", "energy_shortfall_mu", "selected_source", "quality_status"]


def _scope_params(cfg: Config) -> list:
    return [cfg.start_date, cfg.end_date, cfg.states, cfg.daily_priority]


def build(con: duckdb.DuckDBPyConnection, cfg: Config, run_id: str) -> tuple[int, list[q.CheckResult]]:
    scope_sql = "period_start BETWEEN ? AND ? AND list_contains(?, state_code) AND list_contains(?, source_id)"
    obs = con.execute(f"SELECT * FROM silver.energy_current WHERE grain = 'day' AND {scope_sql}",
                      _scope_params(cfg)).df()
    versions = con.execute(
        f"""SELECT o.*, (o.file_sha256 = c.file_sha256) AS is_current
            FROM silver.energy_observation o
            JOIN silver.energy_current c USING (source_id, grain, period_start, state_code)
            WHERE o.grain = 'day' AND o.period_start BETWEEN ? AND ?
              AND list_contains(?, o.state_code) AND list_contains(?, o.source_id)""",
        _scope_params(cfg),
    ).df()
    files = con.execute(
        """SELECT DISTINCT m.source_id, m.original_name, s.period_start, m.arrival_seq
           FROM bronze.file_manifest m JOIN silver.energy_observation s USING (file_sha256)
           WHERE s.grain = 'day' AND s.period_start BETWEEN ? AND ?""",
        [cfg.start_date, cfg.end_date],
    ).df()
    for df in (obs, versions, files):
        for col in ("period_start", "reported_on"):
            if col in df:
                df[col] = pd.to_datetime(df[col]).dt.date

    results: list[q.CheckResult] = []
    results += q.observation_checks(obs, cfg.dq)
    results += q.file_checks(files)
    results += q.revision_checks(versions)

    blocked = {(r.source_id, r.state_code, r.period_start) for r in results if r.severity == "FAIL"}
    notes: dict[tuple, list[str]] = defaultdict(list)  # (state, day) -> notes
    worst: dict[tuple, str] = {}

    def attach(state, day, res: q.CheckResult):
        notes[(state, day)].append(f"[{res.severity}] {res.check_name}" + (f" ({res.source_id})" if res.source_id else "")
                                   + f": {res.message}")
        if res.severity in ("WARN", "FAIL"):
            worst[(state, day)] = "WARN"

    for r in results:
        if r.state_code:
            attach(r.state_code, r.period_start, r)

    rows = []
    built_at = datetime.now()
    for st in cfg.states:
        ref = cfg.state_ref[st]
        for day in cfg.scope_days:
            cands = obs[(obs.state_code == st) & (obs.period_start == day)]
            ranked = [cands[cands.source_id == s].iloc[0] for s in cfg.daily_priority
                      if len(cands[cands.source_id == s])]
            usable = [c for c in ranked if (c.source_id, st, day) not in blocked]
            sel = usable[0] if usable else None
            sec = usable[1] if len(usable) > 1 else None

            if sel is None:
                why = ("no source published data for this day" if not ranked
                       else "all available sources failed quality checks")
                res = q.CheckResult("no_usable_source", "FAIL", None, st, day, None, None, why)
                results.append(res)
                attach(st, day, res)
            else:
                if sel.source_id != cfg.daily_priority[0]:
                    res = q.CheckResult("fallback_source_used", "WARN", sel.source_id, st, day, None, None,
                                        f"preferred source {cfg.daily_priority[0]} unavailable or failed checks; "
                                        f"used {sel.source_id}")
                    results.append(res)
                    attach(st, day, res)
                if sec is not None:
                    res = q.cross_source_check(sel, sec, cfg.dq["cross_source_tolerance_pct"],
                                               dict(state_code=st, period_start=day))
                    if res:
                        results.append(res)
                        attach(st, day, res)
                # file-level notes (late arrival, filename mismatch) for the file we actually used
                for r in results:
                    if r.state_code is None and r.source_id == sel.source_id and r.period_start == day:
                        attach(st, day, r)

            supplied = None if sel is None else sel.energy_met_mu
            shortfall = None if sel is None else sel.energy_shortage_mu
            req_reported = sel is not None and not pd.isna(sel.energy_requirement_mu)
            required = (sel.energy_requirement_mu if req_reported
                        else (supplied + shortfall) if sel is not None else None)
            rows.append(dict(
                state_code=st, state_name=ref.name, region=ref.region, date=day,
                energy_required_mu=required, energy_supplied_mu=supplied, energy_shortfall_mu=shortfall,
                shortfall_pct=(round(shortfall / required * 100, 3) if required else None),
                required_is_derived=None if sel is None else not req_reported,
                selected_source=None if sel is None else sel.source_id,
                selected_reported_on=None if sel is None else sel.reported_on,
                selected_file_sha256=None if sel is None else sel.file_sha256,
                selected_versions_seen=None if sel is None else int(sel.versions_seen),
                sources_available=len(ranked),
                secondary_source=None if sec is None else sec.source_id,
                secondary_supplied_mu=None if sec is None else sec.energy_met_mu,
                cross_source_diff_pct=(round(abs(sel.energy_met_mu - sec.energy_met_mu) / sel.energy_met_mu * 100, 3)
                                       if sel is not None and sec is not None and sel.energy_met_mu else None),
                quality_status="MISSING" if sel is None else worst.get((st, day), "OK"),
                quality_notes=None, run_id=run_id, built_at=built_at,
            ))
    gold = pd.DataFrame(rows)

    for res in q.outlier_checks(gold, cfg.dq["outlier_tolerance_pct"]):
        results.append(res)
        attach(res.state_code, res.period_start, res)
    gold["quality_status"] = [
        "MISSING" if s == "MISSING" else worst.get((st, d), "OK")
        for st, d, s in zip(gold.state_code, gold.date, gold.quality_status)
    ]
    gold["quality_notes"] = [" | ".join(notes.get((st, d), [])) or None for st, d in zip(gold.state_code, gold.date)]

    # Monthly reference (CEA) for months overlapping the window
    cea = con.execute(
        """SELECT * FROM silver.energy_current
           WHERE grain = 'month' AND source_id = ? AND list_contains(?, state_code)
             AND period_end >= ? AND period_start <= ?""",
        [cfg.monthly_reference, cfg.states, cfg.start_date, cfg.end_date],
    ).df()
    for col in ("period_start", "period_end"):
        cea[col] = pd.to_datetime(cea[col]).dt.date
    monthly, mres = q.monthly_plausibility(gold, cea, cfg.dq["monthly_plausibility_tolerance_pct"])
    results += mres
    if monthly.empty:
        results.append(q.CheckResult("monthly_reference_missing", "INFO", cfg.monthly_reference, None, None,
                                     None, None, "no CEA monthly report loaded for the window's month(s)"))
    monthly["run_id"] = run_id

    changed = _write(con, gold, monthly, run_id)
    return changed, results


def _fmt(row) -> str:
    return ", ".join(f"{c}={row[c]}" for c in VALUE_COLS)


def _write(con: duckdb.DuckDBPyConnection, gold: pd.DataFrame, monthly: pd.DataFrame, run_id: str) -> int:
    old = con.execute("SELECT * FROM gold.state_daily_energy").df()
    old_map = {(r.state_code, pd.Timestamp(r.date).date()): r for _, r in old.iterrows()}
    new_map = {(r.state_code, r.date): r for _, r in gold.iterrows()}
    changes = []
    for k, n in new_map.items():
        o = old_map.get(k)
        if o is None:
            changes.append((run_id, k[0], k[1], "inserted", None, _fmt(n)))
        elif any(not _same(o[c], n[c]) for c in VALUE_COLS):
            changes.append((run_id, k[0], k[1], "updated", _fmt(o), _fmt(n)))
        elif not _same(o["quality_notes"], n["quality_notes"]):
            changes.append((run_id, k[0], k[1], "notes_updated", o["quality_notes"], n["quality_notes"]))
    for k, o in old_map.items():
        if k not in new_map:
            changes.append((run_id, k[0], k[1], "deleted", _fmt(o), None))

    con.execute("BEGIN TRANSACTION")
    try:
        con.execute("DELETE FROM gold.state_daily_energy")
        con.register("gold_df", gold)
        con.execute("INSERT INTO gold.state_daily_energy BY NAME SELECT * FROM gold_df")
        con.unregister("gold_df")
        con.execute("DELETE FROM gold.state_monthly_reference")
        if not monthly.empty:
            con.register("monthly_df", monthly)
            con.execute("INSERT INTO gold.state_monthly_reference BY NAME SELECT * FROM monthly_df")
            con.unregister("monthly_df")
        if changes:
            con.executemany("INSERT INTO ops.gold_change_log VALUES (?, ?, ?, ?, ?, ?)", changes)
        con.execute("COMMIT")
    except Exception:
        con.execute("ROLLBACK")
        raise
    return len(changes)


def _same(a, b) -> bool:
    if (a is None or (isinstance(a, float) and pd.isna(a))) and (b is None or (isinstance(b, float) and pd.isna(b))):
        return True
    if isinstance(a, float) or isinstance(b, float):
        try:
            return abs(float(a) - float(b)) < 1e-9
        except (TypeError, ValueError):
            return False
    return a == b
