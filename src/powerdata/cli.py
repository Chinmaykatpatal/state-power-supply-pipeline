"""Command line:  python -m powerdata <command>

  run      ingest new files from the landing zone and rebuild gold (safe to repeat)
  status   recent runs, file manifest, latest quality findings
  show     print the gold table
  report   write outputs/analysis.md
  ask      answer a question from the curated data (add --llm to use Claude)
  reset    delete the local warehouse (bronze copies, silver, gold, logs)
"""
from __future__ import annotations

import argparse
import shutil
import sys

import duckdb

from .config import load_config


def _show(cfg, sql: str) -> None:
    con = duckdb.connect(str(cfg.warehouse), read_only=True)
    try:
        print(con.execute(sql).df().to_string(index=False))
    finally:
        con.close()


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="powerdata", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--config", help="path to pipeline.toml (default: config/pipeline.toml)")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("run")
    sub.add_parser("status")
    sub.add_parser("show")
    sub.add_parser("report")
    a = sub.add_parser("ask")
    a.add_argument("question")
    a.add_argument("--llm", action="store_true", help="use Claude (needs ANTHROPIC_API_KEY or `ant auth login`)")
    a.add_argument("--verbose", action="store_true", help="print the SQL the LLM runs")
    r = sub.add_parser("reset")
    r.add_argument("--yes", action="store_true")
    args = p.parse_args(argv)

    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    cfg = load_config(args.config)

    if args.cmd == "run":
        from .pipeline import run

        result = run(cfg)
        return 0 if result.status in ("success", "partial") else 1

    if not cfg.warehouse.exists() and args.cmd != "reset":
        print("No warehouse yet - run `python -m powerdata run` first.")
        return 1

    if args.cmd == "status":
        print("Recent runs:")
        _show(cfg, """SELECT run_id, status, files_seen, files_new, files_duplicate, files_failed, gold_rows_changed
                      FROM ops.pipeline_run ORDER BY started_at DESC LIMIT 10""")
        print("\nFiles by source and status:")
        _show(cfg, "SELECT source_id, status, count(*) AS files FROM bronze.file_manifest GROUP BY ALL ORDER BY ALL")
        print("\nQuality findings (latest run):")
        _show(cfg, """SELECT severity, check_name, count(*) AS n FROM ops.dq_result
                      WHERE run_id = (SELECT max(run_id) FROM ops.pipeline_run) GROUP BY ALL ORDER BY ALL""")
    elif args.cmd == "show":
        _show(cfg, """SELECT state_code AS st, date, energy_required_mu AS required, energy_supplied_mu AS supplied,
                             energy_shortfall_mu AS shortfall, shortfall_pct AS pct, selected_source AS source,
                             quality_status AS status
                      FROM gold.state_daily_energy ORDER BY 1, 2""")
    elif args.cmd == "report":
        from .report import write_report

        print(f"wrote {write_report(cfg)}")
    elif args.cmd == "ask":
        from .agent import ask

        print(ask(args.question, cfg, use_llm=args.llm, verbose=args.verbose))
    elif args.cmd == "reset":
        if not args.yes:
            print(f"This deletes {cfg.warehouse} and {cfg.bronze_store}. Re-run with --yes to confirm.")
            return 1
        cfg.warehouse.unlink(missing_ok=True)
        shutil.rmtree(cfg.bronze_store, ignore_errors=True)
        print("warehouse removed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
