"""Orchestration: bronze -> silver -> quality -> gold -> exports, with a run log."""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime

import pandas as pd

from . import gold
from .config import Config
from .db import connect
from .ingest import IngestStats, land_files, parse_pending


@dataclass
class RunResult:
    run_id: str
    status: str
    stats: IngestStats
    gold_rows_changed: int
    dq_counts: dict


def run(cfg: Config, verbose: bool = True) -> RunResult:
    run_id = datetime.now().strftime("%Y%m%dT%H%M%S%f") + "-" + uuid.uuid4().hex[:6]
    con = connect(cfg.warehouse)
    con.execute(
        "INSERT INTO ops.pipeline_run (run_id, started_at, status, config_hash) VALUES (?, ?, 'running', ?)",
        [run_id, datetime.now(), cfg.config_hash],
    )
    stats = IngestStats()
    try:
        land_files(con, cfg, run_id, stats)       # bronze
        parse_pending(con, cfg, run_id, stats)    # silver
        changed, results = gold.build(con, cfg, run_id)  # quality + gold

        if results:
            con.executemany(
                "INSERT INTO ops.dq_result VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [(run_id, r.check_name, r.severity, r.source_id, r.state_code, r.period_start,
                  r.observed, r.expected, r.message, r.file_sha256) for r in results],
            )
        export(con, cfg)

        status = "partial" if stats.failed else "success"
        msg = "; ".join(stats.errors)[:1000] or None
        con.execute(
            """UPDATE ops.pipeline_run SET finished_at = ?, status = ?, files_seen = ?, files_new = ?,
                   files_duplicate = ?, files_failed = ?, gold_rows_changed = ?, message = ?
               WHERE run_id = ?""",
            [datetime.now(), status, stats.seen, stats.new, stats.duplicate, stats.failed, changed, msg, run_id],
        )
        counts = pd.Series([r.severity for r in results]).value_counts().to_dict() if results else {}
        result = RunResult(run_id, status, stats, changed, counts)
        if verbose:
            print_summary(result)
        return result
    except Exception as exc:
        con.execute(
            "UPDATE ops.pipeline_run SET finished_at = ?, status = 'failed', message = ? WHERE run_id = ?",
            [datetime.now(), f"{type(exc).__name__}: {exc}"[:1000], run_id],
        )
        raise
    finally:
        con.close()


def export(con, cfg: Config) -> None:
    """Write the gold tables as CSV + Parquet for people who do not use DuckDB."""
    cfg.outputs.mkdir(parents=True, exist_ok=True)
    for table, name in [("gold.state_daily_energy", "gold_state_daily_energy"),
                        ("gold.state_monthly_reference", "gold_state_monthly_reference")]:
        df = con.execute(f"SELECT * EXCLUDE (run_id) FROM {table} ORDER BY ALL").df()
        if "built_at" in df:
            df = df.drop(columns=["built_at"])  # keep exports byte-stable across identical reruns
        df.to_csv(cfg.outputs / f"{name}.csv", index=False)
        df.to_parquet(cfg.outputs / f"{name}.parquet", index=False)


def print_summary(r: RunResult) -> None:
    s = r.stats
    print(f"run {r.run_id}: {r.status.upper()}")
    print(f"  files seen={s.seen} new={s.new} duplicate={s.duplicate} retried={s.retried} "
          f"parsed={s.parsed} failed={s.failed}")
    if s.unknown_files:
        print(f"  ignored (not a known source): {', '.join(s.unknown_files)}")
    for e in s.errors:
        print(f"  ! {e}")
    print(f"  gold rows changed: {r.gold_rows_changed}")
    print(f"  quality results: {r.dq_counts}")
