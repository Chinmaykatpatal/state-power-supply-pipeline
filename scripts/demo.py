"""Reproducible demonstration: first load, rerun, late files, duplicate delivery, correction,
an older version arriving last, and a corrupt file.

Uses a throw-away workspace (demo_workspace/) with its own landing zone and warehouse, and
feeds the committed sample files into it in stages, the way they might arrive in real life.

Run:  python scripts/demo.py           (output also saved to outputs/demo_transcript.txt)
"""
from __future__ import annotations

import io
import shutil
import sys
from contextlib import redirect_stdout
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import duckdb  # noqa: E402

from powerdata.config import load_config  # noqa: E402
from powerdata.pipeline import run  # noqa: E402

RAW = ROOT / "data" / "raw"
DEMO = ROOT / "data" / "demo"
WS = ROOT / "demo_workspace"
LANDING = WS / "landing"

cfg = load_config(overrides={
    "landing": str(LANDING),
    "warehouse": str(WS / "warehouse.duckdb"),
    "bronze_store": str(WS / "bronze"),
    "outputs": str(WS / "outputs"),
})


def land(src: Path, folder: str, name: str | None = None) -> None:
    dest = LANDING / folder / (name or src.name)
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dest)
    print(f"  + landed {folder}/{dest.name}")


def show(sql: str, params=None) -> None:
    con = duckdb.connect(str(cfg.warehouse), read_only=True)
    try:
        print(con.execute(sql, params or []).df().to_string(index=False))
    finally:
        con.close()


def gold_view(states=("PB",)) -> None:
    show("""SELECT state_code AS st, date, energy_required_mu AS req, energy_supplied_mu AS sup,
                   energy_shortfall_mu AS short, selected_source AS source, quality_status AS status
            FROM gold.state_daily_energy WHERE list_contains(?, state_code) ORDER BY 1, 2""", [list(states)])


def header(title: str) -> None:
    print("\n" + "=" * 100 + f"\n{title}\n" + "=" * 100)


def main() -> None:
    shutil.rmtree(WS, ignore_errors=True)

    header("STEP 1 - First load. Grid-India files for 27 and 30 Nov have NOT arrived yet; "
           "NRLDC for 30 Nov is also missing.")
    for d in ("24", "25", "26", "28", "29"):
        land(RAW / "grid_india" / f"{d}.11.26_NLDC_PSP.xls", "grid_india")
    for d in ("24", "25", "26", "27", "28", "29"):
        land(RAW / "nrldc" / f"daily{d}1126.pdf", "nrldc")
    run(cfg)
    print("\nGold for Punjab: 27 Nov falls back to NRLDC (WARN); 30 Nov has no source at all (MISSING, not filled):")
    gold_view()

    header("STEP 2 - Rerun with nothing new. Expect: every file is a duplicate, 0 gold rows change.")
    run(cfg)
    show("SELECT count(*) AS gold_rows, count(DISTINCT (state_code, date)) AS distinct_keys FROM gold.state_daily_energy")
    show("SELECT count(*) AS silver_rows FROM silver.energy_observation")

    header("STEP 3 - Late files arrive: Grid-India 27 & 30 Nov, NRLDC 30 Nov, CEA monthly report.")
    land(RAW / "grid_india" / "27.11.26_NLDC_PSP.xls", "grid_india")
    land(RAW / "grid_india" / "30.11.26_NLDC_PSP.xls", "grid_india")
    land(RAW / "nrldc" / "daily301126.pdf", "nrldc")
    land(RAW / "cea" / "cea_psp_energy_2026-11_provisional.html", "cea")
    run(cfg)
    print("\n27 Nov switches to the preferred source, 30 Nov is filled; what changed in gold this run:")
    show("""SELECT state_code AS st, date, change_type, new_value FROM ops.gold_change_log
            WHERE run_id = (SELECT max(run_id) FROM ops.pipeline_run) AND state_code = 'PB' ORDER BY 1, 2""")
    print("\nThe late Grid-India file for 27 Nov is recorded as a late arrival:")
    show("""SELECT check_name, severity, message FROM ops.dq_result
            WHERE run_id = (SELECT max(run_id) FROM ops.pipeline_run) AND check_name = 'late_arrival'""")

    header("STEP 4 - The same 24 Nov file is delivered again under a different name.")
    land(RAW / "grid_india" / "24.11.26_NLDC_PSP.xls", "grid_india", "24.11.26_NLDC_PSP (1).xls")
    run(cfg)
    show("""SELECT landing_path, outcome FROM bronze.file_sighting
            WHERE run_id = (SELECT max(run_id) FROM ops.pipeline_run) AND landing_path LIKE '%(1)%'""")

    header("STEP 5 - CORRECTION: Grid-India re-issues the 26 Nov report (published 29 Nov) with revised "
           "Punjab numbers. [SIMULATED file, see scripts/make_demo_fixtures.py]")
    land(DEMO / "grid_india" / "26.11.26_NLDC_PSP_REVISED_SIMULATED.xlsx", "grid_india")
    run(cfg)
    print("\nSilver keeps BOTH versions; the later publication is current:")
    show("""SELECT o.period_start, o.energy_met_mu, o.energy_shortage_mu, o.reported_on, m.original_name,
                   (o.file_sha256 = c.file_sha256) AS is_current
            FROM silver.energy_observation o
            JOIN bronze.file_manifest m USING (file_sha256)
            JOIN silver.energy_current c
              ON c.source_id = o.source_id AND c.grain = o.grain
             AND c.period_start = o.period_start AND c.state_code = o.state_code
            WHERE o.state_code = 'PB' AND o.period_start = DATE '2026-11-26' AND o.source_id = 'grid_india_psp'
            ORDER BY o.reported_on""")
    print("\nGold change log for this run. Only Punjab's numbers change; Rajasthan and UP keep theirs but")
    print("turn WARN, because their 26 Nov values now come from a simulated file:")
    show("""SELECT state_code AS st, date, change_type, old_value, new_value FROM ops.gold_change_log
            WHERE run_id = (SELECT max(run_id) FROM ops.pipeline_run)""")
    print("\nThe revised value disagrees with NRLDC by more than 1%, and it comes from a simulated file,")
    print("so the row is WARN with both reasons in the notes and built_from_simulated = true:")
    show("""SELECT date, energy_supplied_mu, secondary_supplied_mu, cross_source_diff_pct, quality_status,
                   built_from_simulated, quality_notes
            FROM gold.state_daily_energy WHERE state_code = 'PB' AND date = DATE '2026-11-26'""")

    header("STEP 6 - STALE VERSION: an older draft of the 26 Nov report (published 27 Nov) is delivered "
           "AFTER the correction. [SIMULATED]")
    land(DEMO / "grid_india" / "26.11.26_NLDC_PSP_DRAFT_SIMULATED.xlsx", "grid_india")
    run(cfg)
    print("\nSilver now has three versions; the correction (latest publication) stays current, not the last arrival:")
    show("""SELECT o.energy_met_mu, o.energy_shortage_mu, o.reported_on, o.arrival_seq, m.original_name,
                   (o.file_sha256 = c.file_sha256) AS is_current
            FROM silver.energy_observation o
            JOIN bronze.file_manifest m USING (file_sha256)
            JOIN silver.energy_current c
              ON c.source_id = o.source_id AND c.grain = o.grain
             AND c.period_start = o.period_start AND c.state_code = o.state_code
            WHERE o.state_code = 'PB' AND o.period_start = DATE '2026-11-26' AND o.source_id = 'grid_india_psp'
            ORDER BY o.arrival_seq""")
    print("\nGold values for Punjab 26 Nov are unchanged (no 'updated' row in the change log):")
    show("""SELECT state_code AS st, date, change_type FROM ops.gold_change_log
            WHERE run_id = (SELECT max(run_id) FROM ops.pipeline_run) AND change_type <> 'notes_updated'""")
    show("""SELECT date, energy_supplied_mu, energy_shortfall_mu, selected_reported_on, built_from_simulated
            FROM gold.state_daily_energy WHERE state_code = 'PB' AND date = DATE '2026-11-26'""")

    header("STEP 7 - FAILURE: a truncated (corrupt) file arrives. [SIMULATED]")
    land(DEMO / "grid_india" / "25.11.26_NLDC_PSP_CORRUPT_SIMULATED.xls", "grid_india")
    run(cfg)
    show("""SELECT original_name, status, attempts, error FROM bronze.file_manifest WHERE status <> 'parsed'""")
    print("\nThe good data already loaded for 25 Nov is untouched:")
    show("""SELECT state_code, date, energy_supplied_mu, selected_source, quality_status
            FROM gold.state_daily_energy WHERE date = DATE '2026-11-25' ORDER BY 1""")
    print("\nNext run retries the failed file automatically (it is quarantined after 3 attempts):")
    run(cfg)

    header("RUN HISTORY")
    show("""SELECT run_id, status, files_seen, files_new, files_duplicate, files_failed, gold_rows_changed
            FROM ops.pipeline_run ORDER BY started_at""")

    header("FINAL GOLD (all states)")
    gold_view(cfg.states)


if __name__ == "__main__":
    buf = io.StringIO()

    class Tee(io.TextIOBase):
        def write(self, s):
            sys.__stdout__.write(s)
            buf.write(s)
            return len(s)

    with redirect_stdout(Tee()):
        main()
    out = ROOT / "outputs" / "demo_transcript.txt"
    out.parent.mkdir(exist_ok=True)
    # run ids and timestamps differ per run; everything else is reproducible
    out.write_text(buf.getvalue(), encoding="utf-8")
    print(f"\n(transcript saved to {out.relative_to(ROOT)})")
