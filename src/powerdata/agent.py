"""A small question-answering agent over the curated (gold) data.

Two modes:
  * offline (default): a rule-based answerer. No API key, deterministic, good for the demo.
  * --llm: Claude answers by writing read-only SQL against the warehouse through one tool.

Both modes always report the quality caveats that apply to the rows behind the answer.
"""
from __future__ import annotations

import json
import re
from datetime import date

import duckdb
import pandas as pd

from .config import Config

MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], start=1)}

METRICS = {
    "shortfall": ("energy_shortfall_mu", ["shortfall", "shortage", "deficit", "not supplied", "unmet", "load shedding"]),
    "required": ("energy_required_mu", ["required", "requirement", "demand", "need"]),
    "supplied": ("energy_supplied_mu", ["supplied", "supply", "met", "consumption", "served", "delivered"]),
}


# ----------------------------------------------------------------------------- offline mode

def _find_states(q: str, cfg: Config) -> list[str]:
    ql = q.lower()
    found = []
    for code, st in cfg.state_ref.items():
        names = {st.name.lower(), *(a for a, c in cfg.aliases.items() if c == code and len(a) > 3)}
        if any(re.search(rf"\b{re.escape(n)}\b", ql) for n in names) or re.search(rf"\b{code.lower()}\b", ql):
            found.append(code)
    return found


def _find_dates(q: str, year: int) -> list[date]:
    out = [date.fromisoformat(d) for d in re.findall(r"\b\d{4}-\d{2}-\d{2}\b", q)]
    for d, m in re.findall(r"\b(\d{1,2})(?:st|nd|rd|th)?\s+([A-Za-z]{3})[a-z]*\b", q):
        if m.lower() in MONTHS:
            out.append(date(year, MONTHS[m.lower()], int(d)))
    for m, d in re.findall(r"\b([A-Za-z]{3})[a-z]*\s+(\d{1,2})(?:st|nd|rd|th)?\b", q):
        if m.lower() in MONTHS:
            out.append(date(year, MONTHS[m.lower()], int(d)))
    return sorted(set(out))


def answer_offline(question: str, cfg: Config) -> str:
    q = question.lower()
    con = duckdb.connect(str(cfg.warehouse), read_only=True)
    try:
        gold = con.execute("SELECT * FROM gold.state_daily_energy ORDER BY state_code, date").df()
        monthly = con.execute("SELECT * FROM gold.state_monthly_reference").df()
    finally:
        con.close()
    gold["date"] = pd.to_datetime(gold["date"]).dt.date

    asked_states = _find_states(question, cfg)
    states = [s for s in asked_states if s in cfg.states]
    out_of_scope = [cfg.state_ref[s].name for s in asked_states if s not in cfg.states]
    dates = _find_dates(question, cfg.start_date.year)
    in_dates = [d for d in dates if cfg.start_date <= d <= cfg.end_date]
    bad_dates = [d for d in dates if d not in in_dates]

    metric_key = next((k for k, (_, words) in METRICS.items() if any(w in q for w in words)), "shortfall")
    col = METRICS[metric_key][0]

    lines = []
    if out_of_scope:
        lines.append(f"Not in this dataset: {', '.join(out_of_scope)}. The curated data covers only "
                     f"{', '.join(cfg.state_ref[s].name for s in cfg.states)}.")
    if bad_dates:
        lines.append(f"Outside the covered period ({cfg.start_date} to {cfg.end_date}): "
                     f"{', '.join(map(str, bad_dates))}.")
    if (out_of_scope and not states) or (bad_dates and not in_dates):
        return "\n".join(lines)

    sub = gold[gold.state_code.isin(states or cfg.states)]
    if in_dates:
        sub = sub[sub.date.isin(in_dates)]

    label = f"energy {metric_key} (MU)"
    if any(w in q for w in ["highest", "max", "most", "worst", "peak", "largest", "which day"]):
        r = sub.dropna(subset=[col]).sort_values(col, ascending=False).iloc[0]
        lines.append(f"Highest daily {label}: {r[col]:,.2f} MU in {r.state_name} on {r.date}.")
        if metric_key == "shortfall" and r[col] == 0:
            lines.append("(There was no shortfall at all in the selection.)")
    elif any(w in q for w in ["lowest", "min", "least", "smallest"]):
        r = sub.dropna(subset=[col]).sort_values(col).iloc[0]
        lines.append(f"Lowest daily {label}: {r[col]:,.2f} MU in {r.state_name} on {r.date}.")
    elif any(w in q for w in ["average", "avg", "mean", "per day", "daily average"]):
        for st, g in sub.groupby("state_name"):
            lines.append(f"{st}: average {label} = {g[col].mean():,.2f} MU/day over {g[col].notna().sum()} day(s).")
    elif any(w in q for w in ["percent", "%", "share", "pct"]):
        for st, g in sub.groupby("state_name"):
            pct = g.energy_shortfall_mu.sum() / g.energy_required_mu.sum() * 100
            lines.append(f"{st}: shortfall was {pct:.2f}% of requirement ({g.energy_shortfall_mu.sum():,.2f} of "
                         f"{g.energy_required_mu.sum():,.2f} MU).")
    elif len(sub) == 1 or (in_dates and len(sub) <= 3):
        for r in sub.itertuples():
            lines.append(f"{r.state_name} on {r.date}: required {r.energy_required_mu:,.2f} MU, supplied "
                         f"{r.energy_supplied_mu:,.2f} MU, shortfall {r.energy_shortfall_mu:,.2f} MU "
                         f"({r.shortfall_pct:.2f}%). Source: {r.selected_source}.")
    else:
        for st, g in sub.groupby("state_name"):
            lines.append(f"{st}: total {label} = {g[col].sum():,.2f} MU over {g[col].notna().sum()} day(s) "
                         f"({g.date.min()} to {g.date.max()}).")

    lines.append("")
    lines.append("Data quality notes for these rows:")
    lines.extend(_caveats(sub, monthly, metric_key))
    return "\n".join(lines)


def _caveats(sub: pd.DataFrame, monthly: pd.DataFrame, metric_key: str) -> list[str]:
    notes = []
    bad = sub[sub.quality_status != "OK"]
    for r in bad.itertuples():
        notes.append(f"- {r.state_code} {r.date}: {r.quality_status}. {r.quality_notes or ''}".strip())
    if sub.quality_status.eq("MISSING").any():
        notes.append("- Missing days are left empty, not estimated; totals above exclude them.")
    if metric_key == "required" and sub.required_is_derived.fillna(False).any():
        notes.append("- 'Required' is derived as supplied + shortfall for rows from Grid-India, which does not "
                     "publish requirement directly.")
    if metric_key == "shortfall":
        notes.append("- Shortfall is load shedding recorded by grid operators; it does not measure suppressed demand.")
    if len(monthly) and (monthly.cea_doc_status == "provisional").any():
        notes.append("- The CEA monthly reference used for plausibility checks is provisional.")
    if bad.empty:
        notes.insert(0, "- All rows used are status OK (values confirmed by both daily sources where available).")
    return notes


# ----------------------------------------------------------------------------- LLM mode

SYSTEM_PROMPT = """You answer questions about daily electricity energy required, supplied and shortfall for Indian states,
using ONLY the DuckDB warehouse you can query with the run_sql tool. Units are MU (million kWh).

Tables:
- gold.state_daily_energy: one row per state per day. Columns: state_code, state_name, region, date,
  energy_required_mu, energy_supplied_mu, energy_shortfall_mu, shortfall_pct, required_is_derived,
  selected_source, secondary_source, secondary_supplied_mu, cross_source_diff_pct,
  quality_status (OK | WARN | MISSING), quality_notes.
- gold.state_monthly_reference: CEA monthly figures (cea_required_mu, cea_supplied_mu, cea_not_supplied_mu,
  cea_doc_status) next to the window's average daily supply.
- ops.dq_result: data-quality findings per run (check_name, severity, state_code, period_start, message).
- ops.pipeline_run, bronze.file_manifest: lineage (which files were loaded, when, and whether they failed).

Rules:
- Query before answering; never invent numbers. If the data does not cover the question (other states,
  other dates), say so plainly instead of guessing.
- Always state the quality caveats that apply to the rows you used: any quality_status other than OK and its
  notes; that required is derived (supplied + shortfall) where required_is_derived is true; that MISSING days
  are not estimated; that shortfall reflects load shedding recorded by grid operators, not suppressed demand.
- Keep the answer short: the number(s) first, then caveats as a brief list."""

RUN_SQL_TOOL = {
    "name": "run_sql",
    "description": "Run one read-only SQL query (SELECT or WITH) against the DuckDB warehouse and get up to "
                   "200 rows back as CSV.",
    "input_schema": {
        "type": "object",
        "properties": {"query": {"type": "string", "description": "A single SELECT/WITH statement."}},
        "required": ["query"],
        "additionalProperties": False,
    },
    "strict": True,
}


def _run_sql(cfg: Config, query: str) -> tuple[str, bool]:
    if not re.match(r"^\s*(select|with)\b", query, re.I) or ";" in query.strip().rstrip(";"):
        return "Only a single SELECT/WITH statement is allowed.", True
    con = duckdb.connect(str(cfg.warehouse), read_only=True)  # read-only connection is the real guard
    try:
        df = con.execute(query).df()
        return df.head(200).to_csv(index=False) or "(no rows)", False
    except Exception as exc:
        return f"SQL error: {exc}", True
    finally:
        con.close()


def answer_llm(question: str, cfg: Config, model: str = "claude-opus-5-5", verbose: bool = False) -> str:
    import anthropic

    client = anthropic.Anthropic()  # ANTHROPIC_API_KEY or `ant auth login`
    messages = [{"role": "user", "content": question}]
    for _ in range(8):
        response = client.beta.messages.create(
            model=model,
            max_tokens=16000,
            system=SYSTEM_PROMPT,
            tools=[RUN_SQL_TOOL],
            messages=messages,
            output_config={"effort": "medium"},
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
        )
        if response.stop_reason == "refusal":
            return "The model declined to answer this question."
        if response.stop_reason != "tool_use":
            return "".join(b.text for b in response.content if b.type == "text").strip()
        messages.append({"role": "assistant", "content": response.content})
        results = []
        for block in response.content:
            if block.type != "tool_use":
                continue
            query = block.input.get("query", "") if isinstance(block.input, dict) else ""
            if verbose:
                print(f"[sql] {query}")
            text, is_error = _run_sql(cfg, query)
            results.append({"type": "tool_result", "tool_use_id": block.id, "content": text, "is_error": is_error})
        messages.append({"role": "user", "content": results})
    return "Stopped after 8 tool calls without a final answer."


def ask(question: str, cfg: Config, use_llm: bool = False, verbose: bool = False) -> str:
    return answer_llm(question, cfg, verbose=verbose) if use_llm else answer_offline(question, cfg)


if __name__ == "__main__":  # pragma: no cover
    print(json.dumps(RUN_SQL_TOOL, indent=2))
