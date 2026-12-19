"""Bronze (land + register files) and silver (parse + conform) steps."""
from __future__ import annotations

import hashlib
import shutil
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import duckdb

from .config import Config
from .sources import SOURCES, ParseError, identify_source

MAX_ATTEMPTS = 3
OBS_COLUMNS = (
    "source_id, grain, period_start, period_end, state_code, raw_state_name, energy_met_mu, "
    "energy_shortage_mu, energy_requirement_mu, reported_on, doc_status, file_sha256, arrival_seq, "
    "run_id, ingested_at, raw_region, peak_demand_met_mw, peak_shortage_mw"
)


@dataclass
class IngestStats:
    seen: int = 0
    new: int = 0
    duplicate: int = 0
    retried: int = 0
    failed: int = 0
    parsed: int = 0
    unknown_files: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)


def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def land_files(con: duckdb.DuckDBPyConnection, cfg: Config, run_id: str, stats: IngestStats) -> None:
    """BRONZE: find files in the landing zone, register new ones, keep an immutable copy.

    Idempotency comes from the content hash: the same bytes delivered twice (even under
    another name) are recorded as a 'duplicate' sighting and not processed again.
    """
    now = datetime.now()
    candidates = sorted(p for p in cfg.landing.rglob("*") if p.is_file())
    for path in candidates:
        spec = identify_source(path)
        if spec is None:
            stats.unknown_files.append(str(path.relative_to(cfg.landing)))
            continue
        stats.seen += 1
        sha = sha256_of(path)
        existing = con.execute(
            "SELECT status FROM bronze.file_manifest WHERE file_sha256 = ?", [sha]
        ).fetchone()

        if existing is None:
            outcome = "new"
            stats.new += 1
            dest_dir = cfg.bronze_store / spec.source_id
            dest_dir.mkdir(parents=True, exist_ok=True)
            dest = dest_dir / f"{sha[:16]}__{path.name}"
            if not dest.exists():
                shutil.copy2(path, dest)
            seq = con.execute("SELECT coalesce(max(arrival_seq), 0) + 1 FROM bronze.file_manifest").fetchone()[0]
            con.execute(
                """INSERT INTO bronze.file_manifest
                   (file_sha256, source_id, original_name, landing_path, stored_path, size_bytes,
                    arrival_seq, first_seen_run_id, first_seen_at, status, attempts)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'landed', 0)""",
                [sha, spec.source_id, path.name, str(path), str(dest), path.stat().st_size, seq, run_id, now],
            )
        elif existing[0] == "failed":
            outcome = "retry"
            stats.retried += 1
        elif existing[0] == "quarantined":
            outcome = "quarantined"
            stats.duplicate += 1
        else:
            outcome = "duplicate"
            stats.duplicate += 1

        con.execute(
            "INSERT INTO bronze.file_sighting VALUES (?, ?, ?, ?, ?)",
            [run_id, sha, str(path), outcome, now],
        )


def parse_pending(con: duckdb.DuckDBPyConnection, cfg: Config, run_id: str, stats: IngestStats) -> None:
    """SILVER: parse every file that is not yet parsed (new, or failed before).

    Each file is handled in its own transaction: a bad file is marked 'failed' with the
    error and the run carries on. Its rows are deleted before insert so a retry never duplicates.
    """
    pending = con.execute(
        """SELECT file_sha256, source_id, stored_path, arrival_seq
           FROM bronze.file_manifest WHERE status IN ('landed', 'failed') ORDER BY arrival_seq"""
    ).fetchall()
    for sha, source_id, stored_path, seq in pending:
        spec = SOURCES[source_id]
        try:
            report = spec.parser(Path(stored_path))
        except ParseError as exc:
            _mark_failed(con, sha, f"ParseError: {exc}", stats)
            continue
        except Exception as exc:  # unexpected bug: record it, keep going
            _mark_failed(con, sha, f"{type(exc).__name__}: {exc}", stats)
            continue

        now = datetime.now()
        rows = []
        seen_names: dict[str, int] = {}
        for r in report.rows:
            # A label printed twice in one report is kept (as 'NAME #2') so the duplicate check sees it.
            n = seen_names.get(r.raw_state_name, 0) + 1
            seen_names[r.raw_state_name] = n
            label = r.raw_state_name if n == 1 else f"{r.raw_state_name} #{n}"
            rows.append(
                (
                    report.source_id, report.grain, report.period_start, report.period_end,
                    cfg.state_code_for(r.raw_state_name), label,
                    r.energy_met_mu, r.energy_shortage_mu, r.energy_requirement_mu,
                    report.reported_on, report.doc_status, sha, seq, run_id, now,
                    r.region, r.peak_demand_met_mw, r.peak_shortage_mw,
                )
            )
        totals = [(sha, report.source_id, report.period_start, reg, v) for reg, v in report.region_totals.items()]
        con.execute("BEGIN TRANSACTION")
        try:
            con.execute("DELETE FROM silver.energy_observation WHERE file_sha256 = ?", [sha])
            con.execute("DELETE FROM silver.region_total WHERE file_sha256 = ?", [sha])
            con.executemany(
                f"INSERT INTO silver.energy_observation ({OBS_COLUMNS}) VALUES ({', '.join('?' * 18)})",
                rows,
            )
            if totals:
                con.executemany("INSERT INTO silver.region_total VALUES (?, ?, ?, ?, ?)", totals)
            con.execute(
                """UPDATE bronze.file_manifest
                   SET status = 'parsed', attempts = attempts + 1, error = NULL, parsed_at = ?
                   WHERE file_sha256 = ?""",
                [now, sha],
            )
            con.execute("COMMIT")
            stats.parsed += 1
        except Exception:
            con.execute("ROLLBACK")
            raise


def _mark_failed(con: duckdb.DuckDBPyConnection, sha: str, error: str, stats: IngestStats) -> None:
    con.execute(
        # After MAX_ATTEMPTS the file is quarantined: kept in bronze, no longer retried automatically.
        """UPDATE bronze.file_manifest
           SET status = CASE WHEN attempts + 1 >= ? THEN 'quarantined' ELSE 'failed' END,
               attempts = attempts + 1, error = ?
           WHERE file_sha256 = ?""",
        [MAX_ATTEMPTS, error[:500], sha],
    )
    name = con.execute("SELECT original_name FROM bronze.file_manifest WHERE file_sha256 = ?", [sha]).fetchone()[0]
    stats.failed += 1
    stats.errors.append(f"{name}: {error}")
