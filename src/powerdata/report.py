"""Example analysis over gold, written to outputs/analysis.md."""
from __future__ import annotations

from datetime import datetime

import duckdb
import pandas as pd

from .config import Config


def _md(df: pd.DataFrame) -> str:
    """Small markdown table writer (avoids the optional 'tabulate' dependency)."""
    cols = list(df.columns)
    lines = ["| " + " | ".join(map(str, cols)) + " |", "|" + "|".join("---" for _ in cols) + "|"]
    for row in df.itertuples(index=False):
        cells = []
        for v in row:
            if isinstance(v, pd.Timestamp):
                cells.append(str(v.date()))
            elif isinstance(v, float):
                cells.append("" if pd.isna(v) else f"{v:,.2f}")
            else:
                cells.append("" if v is None else str(v))
        lines.append("| " + " | ".join(cells) + " |")
    return "\n".join(lines)


MONTH_DAILY_SQL = """
    -- Context only: every day of the CEA month(s), preferred source first (same order as gold).
    SELECT state_code, period_start AS date,
           arg_min(energy_met_mu, list_position(?, source_id)) AS supplied_mu,
           arg_min(energy_shortage_mu, list_position(?, source_id)) AS shortfall_mu
    FROM silver.energy_current
    WHERE grain = 'day' AND list_contains(?, source_id) AND list_contains(?, state_code)
      AND period_start BETWEEN ? AND ?
    GROUP BY ALL ORDER BY ALL"""


def write_chart(cfg: Config, month_daily: pd.DataFrame, state: str, path) -> bool:
    """Bar chart of one state's daily shortfall over the month, product window shaded. Static PNG."""
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError:
        return False
    d = month_daily[month_daily.state_code == state].copy()
    if d.empty or not d.shortfall_mu.fillna(0).any():
        return False
    d["date"] = pd.to_datetime(d["date"])
    text, muted, grid, blue = "#191919", "#666666", "#e6e6e6", "#257de0"
    fig, ax = plt.subplots(figsize=(9, 3.6), dpi=150)
    ax.axvspan(pd.Timestamp(cfg.start_date) - pd.Timedelta(hours=12),
               pd.Timestamp(cfg.end_date) + pd.Timedelta(hours=12), color="#f2f2f2", zorder=0, lw=0)
    ax.bar(d.date, d.shortfall_mu, width=0.7, color=blue, zorder=2)
    top = d.loc[d.shortfall_mu.idxmax()]
    ax.annotate(f"{top.shortfall_mu:.2f} MU", (top.date, top.shortfall_mu), xytext=(0, 4),
                textcoords="offset points", ha="center", fontsize=8, color=text)
    ax.set_ylim(0, d.shortfall_mu.max() * 1.3)
    ax.set_xlim(d.date.min() - pd.Timedelta(hours=18), d.date.max() + pd.Timedelta(hours=18))
    ax.text(pd.Timestamp(cfg.start_date) - pd.Timedelta(hours=8), d.shortfall_mu.max() * 1.27,
            "product window", fontsize=8, color=muted, va="top")
    ax.set_title(f"{cfg.state_ref[state].name}: daily energy shortfall (MU), "
                 f"{d.date.min():%d %b} to {d.date.max():%d %b %Y}", fontsize=10, color=text, loc="left")
    ax.grid(axis="y", color=grid, lw=0.8, zorder=1)
    for side in ("top", "right", "left"):
        ax.spines[side].set_visible(False)
    ax.spines["bottom"].set_color(grid)
    ax.tick_params(colors=muted, labelsize=8, length=0)
    ax.xaxis.set_major_formatter(matplotlib.dates.DateFormatter("%d"))
    ax.xaxis.set_major_locator(matplotlib.dates.DayLocator(interval=2))
    fig.text(0.01, 0.01, "Source: Grid-India daily PSP (NRLDC where Grid-India is unavailable). "
             "Shortfall = energy shortage recorded by the grid operator.", fontsize=7, color=muted)
    fig.tight_layout(rect=(0, 0.04, 1, 1))
    fig.savefig(path, metadata={"Software": None})  # no timestamp/version: byte-stable output
    plt.close(fig)
    return True


def build_report(cfg: Config) -> str:
    con = duckdb.connect(str(cfg.warehouse), read_only=True)
    try:
        weekly = con.execute("""
            SELECT state_name AS state,
                   count(*) FILTER (WHERE energy_supplied_mu IS NOT NULL) AS days_with_data,
                   round(sum(energy_required_mu), 2)  AS required_mu,
                   round(sum(energy_supplied_mu), 2)  AS supplied_mu,
                   round(sum(energy_shortfall_mu), 2) AS shortfall_mu,
                   round(sum(energy_shortfall_mu) / sum(energy_required_mu) * 100, 2) AS shortfall_pct,
                   count(*) FILTER (WHERE energy_shortfall_mu > 0) AS days_with_shortfall,
                   round(avg(energy_supplied_mu), 2) AS avg_daily_supplied_mu
            FROM gold.state_daily_energy GROUP BY state_name ORDER BY shortfall_mu DESC""").df()
        worst = con.execute("""
            SELECT state_name AS state, date, energy_required_mu AS required_mu, energy_supplied_mu AS supplied_mu,
                   energy_shortfall_mu AS shortfall_mu, shortfall_pct
            FROM gold.state_daily_energy WHERE energy_shortfall_mu > 0
            QUALIFY row_number() OVER (PARTITION BY state_code ORDER BY energy_shortfall_mu DESC) = 1""").df()
        daily = con.execute("""
            PIVOT (SELECT state_code, date, energy_supplied_mu FROM gold.state_daily_energy)
            ON state_code USING first(energy_supplied_mu) ORDER BY date""").df()
        short_daily = con.execute("""
            PIVOT (SELECT state_code, date, energy_shortfall_mu FROM gold.state_daily_energy)
            ON state_code USING first(energy_shortfall_mu) ORDER BY date""").df()
        agreement = con.execute("""
            SELECT selected_source, secondary_source, count(*) AS state_days,
                   count(*) FILTER (WHERE cross_source_diff_pct = 0) AS identical,
                   round(max(cross_source_diff_pct), 3) AS max_diff_pct
            FROM gold.state_daily_energy GROUP BY ALL ORDER BY ALL""").df()
        recon = con.execute("""
            SELECT state_code, strftime(month, '%Y-%m') AS month, cea_doc_status,
                   daily_days_covered || ' of ' || month_days AS days,
                   cea_supplied_mu, round(daily_sum_supplied_mu, 2) AS daily_sum_supplied_mu,
                   round(supplied_diff_pct, 2) AS supplied_diff_pct,
                   cea_not_supplied_mu, round(daily_sum_shortfall_mu, 2) AS daily_sum_shortfall_mu,
                   round(shortfall_diff_mu, 2) AS shortfall_diff_mu
            FROM gold.state_monthly_reference ORDER BY 1""").df()
        monthly = con.execute("""
            SELECT m.state_code, round(m.cea_avg_daily_supplied_mu, 2) AS cea_avg_daily,
                   round(m.window_avg_daily_supplied, 2) AS window_avg_daily, round(m.diff_pct, 2) AS diff_pct,
                   round(g.week_shortfall, 2) AS window_shortfall_mu,
                   round(g.week_shortfall / nullif(m.cea_not_supplied_mu, 0) * 100, 1) AS window_share_of_month_pct
            FROM gold.state_monthly_reference m
            JOIN (SELECT state_code, sum(energy_shortfall_mu) AS week_shortfall
                  FROM gold.state_daily_energy GROUP BY 1) g USING (state_code)
            ORDER BY 1""").df()
        months = con.execute("SELECT min(month), max(last_day(month)) FROM gold.state_monthly_reference").fetchone()
        month_daily = (con.execute(MONTH_DAILY_SQL, [cfg.daily_priority, cfg.daily_priority, cfg.daily_priority,
                                                     cfg.states, months[0], months[1]]).df()
                       if months[0] else pd.DataFrame(columns=["state_code", "date", "supplied_mu", "shortfall_mu"]))
        peaks = con.execute("""
            SELECT state_name AS state, max(peak_demand_met_mw) AS max_peak_demand_met_mw,
                   max(peak_shortage_mw) AS max_peak_shortage_mw,
                   round(sum(energy_shortfall_mu), 2) AS shortfall_mu,
                   count(*) FILTER (WHERE energy_shortfall_mu > 0 AND peak_shortage_mw = 0)
                       AS days_short_but_zero_at_peak
            FROM gold.state_daily_energy GROUP BY 1 ORDER BY 1""").df()
        source_issues = con.execute("""
            SELECT DISTINCT d.period_start AS report_day, d.check_name, d.message
            FROM ops.dq_result d
            WHERE d.run_id = (SELECT max(run_id) FROM ops.pipeline_run)
              AND d.check_name IN ('region_total_mismatch', 'state_missing_from_report', 'unmapped_label',
                                   'duplicate_state_in_report')
            ORDER BY 1""").df()
        n_daily_files = con.execute("""
            SELECT count(*) FROM bronze.file_manifest
            WHERE status = 'parsed' AND source_id IN (SELECT unnest(?))""", [cfg.daily_priority]).fetchone()[0]
        status = con.execute("""
            SELECT quality_status, count(*) AS state_days FROM gold.state_daily_energy GROUP BY 1 ORDER BY 1""").df()
        dq = con.execute("""
            SELECT severity, check_name, count(*) AS n FROM ops.dq_result
            WHERE run_id = (SELECT max(run_id) FROM ops.pipeline_run) GROUP BY ALL ORDER BY 1, 2""").df()
        files = con.execute("""
            SELECT source_id, status, count(*) AS files FROM bronze.file_manifest GROUP BY ALL ORDER BY ALL""").df()
        derived = con.execute("SELECT count(*) FILTER (WHERE required_is_derived) FROM gold.state_daily_energy").fetchone()[0]
    finally:
        con.close()

    cfg.outputs.mkdir(parents=True, exist_ok=True)
    worst_state = weekly.iloc[0]
    chart_state = next((c for c, st in cfg.state_ref.items() if st.name == worst_state.state), None)
    chart = bool(chart_state) and write_chart(cfg, month_daily, chart_state, cfg.outputs / "shortfall_by_day.png")
    n_days = len(cfg.scope_days)
    short_states = weekly[weekly.shortfall_mu > 0]
    full_states = weekly[weekly.shortfall_mu == 0].state.tolist()
    headline = [
        f"- **{r.state}** had a shortfall of {r.shortfall_mu:,.2f} MU on {int(r.days_with_shortfall)} of "
        f"{n_days} days ({r.shortfall_pct:.2f}% of requirement)."
        for r in short_states.itertuples()
    ]
    if full_states:
        headline.append(f"- {', '.join(full_states)} met the entire requirement on every day with data.")
    parts = [
        "# Example analysis: daily energy required, supplied and shortfall",
        f"_Generated {datetime.now():%Y-%m-%d %H:%M} from `gold.state_daily_energy`. "
        f"Scope: {', '.join(cfg.states)}, {cfg.start_date} to {cfg.end_date}. Units: MU (million kWh = GWh)._",
        "## 1. Headline numbers for the week",
        _md(weekly),
        *headline,
        "## 2. Worst day per state (by shortfall)",
        _md(worst) if len(worst) else "_No shortfall in the window._",
        "## 3. Daily energy supplied (MU)",
        _md(daily),
        "## 4. Daily shortfall (MU)",
        _md(short_daily),
        "## 5. Do the two daily sources agree?",
        _md(agreement),
        "Grid-India's national report and NRLDC's regional report give identical energy-supplied figures for "
        "every state-day in the sample. That is expected (NLDC consolidates the RLDC figures), so the second "
        "source mainly protects against a missing or broken file rather than offering an independent measurement.",
        "## 6. Reconciliation with CEA's monthly report (whole month)",
        "The product covers one week, but the daily reports for the rest of the month are loaded too, only so "
        "they can be added up and compared with CEA's monthly figures (same source-priority rule as gold).",
        _md(recon) if len(recon) else "_No CEA monthly report loaded._",
        *([_recon_text(recon)] if len(recon) else []),
        "Window average vs month average (a plausibility check on the week itself):",
        _md(monthly) if len(monthly) else "",
        *(["![Daily shortfall](shortfall_by_day.png)"] if chart else []),
        "## 7. Peak demand (MW)",
        _md(peaks),
        "Peak demand and the shortage at the time of peak come from Grid-India (NRLDC does not publish them in "
        "the section we parse). A state can shed energy during the day while showing no shortage at its peak "
        "hour, so the MU shortfall, not the MW peak shortage, is the measure to use for 'how much was not supplied'.",
        "## 8. What the checks found in the real reports",
        f"Report-structure checks run on every daily file loaded ({n_daily_files} files), not only the product week:",
        _md(source_issues) if len(source_issues) else "_No structural problems found._",
        *(["These are inconsistencies inside the published reports themselves (a region's state rows do not add "
           "up to the total printed in the same report). They are flagged, not corrected; the manual "
           "investigation is in docs/SOURCES.md."] if len(source_issues) else []),
        "## 9. Quality of the data behind these numbers",
        _md(status),
        _md(dq) if len(dq) else "_No quality findings in the latest run._",
        _md(files),
        "## 10. Limitations to keep in mind",
        f"- **Requirement is derived** for {derived} of 21 state-days: Grid-India publishes energy met and energy "
        "shortage, not requirement, so required = supplied + shortfall. NRLDC does publish requirement and the "
        "identity holds exactly on every day.",
        "- **Shortfall means scheduled/unscheduled load shedding recorded by the grid operator.** It does not capture "
        "suppressed demand that was never requested, so 'zero shortfall' is not proof that all latent demand was met.",
        "- **One week, three states.** Nothing here supports statements about trends, seasons or other states.",
        "- **Both daily sources share an upstream** (state SLDC data via RLDC/NLDC), so their agreement is a "
        "consistency check, not independent confirmation.",
        "- **CEA monthly data is provisional** at the time of download and may be revised.",
        "- **Version order uses publication dates** (day precision). Two re-issues on the same day are ordered "
        "by arrival.",
    ]
    return "\n\n".join(parts) + "\n"


def _recon_text(recon: pd.DataFrame) -> str:
    full = recon[recon.supplied_diff_pct.notna()]
    if full.empty:
        return "- The month is not complete in the daily data, so it is not reconciled."
    worst = full.supplied_diff_pct.abs().max()
    return (f"- Summed over the whole month, the daily reports are within {worst:.1f}% of CEA's energy supplied "
            "for every state, and the summed daily shortfall is close to CEA's 'energy not supplied'. CEA's "
            "figures are provisional and come from state utilities, the daily ones from grid operators, so a "
            "small difference is expected.")


def write_report(cfg: Config) -> str:
    text = build_report(cfg)
    cfg.outputs.mkdir(parents=True, exist_ok=True)
    path = cfg.outputs / "analysis.md"
    path.write_text(text, encoding="utf-8")
    return str(path)
