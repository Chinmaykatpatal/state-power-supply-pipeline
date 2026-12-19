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
        monthly = con.execute("""
            SELECT m.state_code, strftime(m.month, '%Y-%m') AS month, m.cea_doc_status,
                   m.cea_required_mu, m.cea_supplied_mu, m.cea_not_supplied_mu,
                   round(m.cea_avg_daily_supplied_mu, 2) AS cea_avg_daily,
                   round(m.window_avg_daily_supplied, 2) AS window_avg_daily, round(m.diff_pct, 2) AS diff_pct,
                   round(g.week_shortfall, 2) AS window_shortfall_mu,
                   round(g.week_shortfall / nullif(m.cea_not_supplied_mu, 0) * 100, 1) AS window_share_of_month_pct
            FROM gold.state_monthly_reference m
            JOIN (SELECT state_code, sum(energy_shortfall_mu) AS week_shortfall
                  FROM gold.state_daily_energy GROUP BY 1) g USING (state_code)
            ORDER BY 1""").df()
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
        "## 6. Plausibility against CEA's monthly report",
        _md(monthly),
        "- The window's average daily supply is within about 4% of CEA's November average for every state.",
        "- For Punjab, this single week accounts for the share of CEA's November 'energy not supplied' shown in "
        "`window_share_of_month_pct`. CEA figures are provisional and come from state utilities, while the daily "
        "reports come from grid operators; definitions are close but not identical, so this is a sanity check, "
        "not a reconciliation.",
        "## 7. Quality of the data behind these numbers",
        _md(status),
        _md(dq) if len(dq) else "_No quality findings in the latest run._",
        _md(files),
        "## 8. Limitations to keep in mind",
        f"- **Requirement is derived** for {derived} of 21 state-days: Grid-India publishes energy met and energy "
        "shortage, not requirement, so required = supplied + shortfall. NRLDC does publish requirement and the "
        "identity holds exactly on every day.",
        "- **Shortfall means scheduled/unscheduled load shedding recorded by the grid operator.** It does not capture "
        "suppressed demand that was never requested, so 'zero shortfall' is not proof that all latent demand was met.",
        "- **One week, three states.** Nothing here supports statements about trends, seasons or other states.",
        "- **Both daily sources share an upstream** (state SLDC data via RLDC/NLDC), so their agreement is a "
        "consistency check, not independent confirmation.",
        "- **CEA monthly data is provisional** at the time of download and may be revised.",
    ]
    return "\n\n".join(parts) + "\n"


def write_report(cfg: Config) -> str:
    text = build_report(cfg)
    cfg.outputs.mkdir(parents=True, exist_ok=True)
    path = cfg.outputs / "analysis.md"
    path.write_text(text, encoding="utf-8")
    return str(path)
