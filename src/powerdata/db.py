"""DuckDB warehouse: schemas for bronze / silver / gold / ops."""
from __future__ import annotations

from pathlib import Path

import duckdb

DDL = """
CREATE SCHEMA IF NOT EXISTS bronze;
CREATE SCHEMA IF NOT EXISTS silver;
CREATE SCHEMA IF NOT EXISTS gold;
CREATE SCHEMA IF NOT EXISTS ops;

-- One row per pipeline execution.
CREATE TABLE IF NOT EXISTS ops.pipeline_run (
    run_id            VARCHAR PRIMARY KEY,
    started_at        TIMESTAMP,
    finished_at       TIMESTAMP,
    status            VARCHAR,      -- running | success | partial | failed
    config_hash       VARCHAR,
    files_seen        INTEGER,
    files_new         INTEGER,
    files_duplicate   INTEGER,
    files_failed      INTEGER,
    gold_rows_changed INTEGER,
    message           VARCHAR
);

-- BRONZE: every distinct file ever received, keyed by content hash (immutable copy kept in bronze_store).
CREATE TABLE IF NOT EXISTS bronze.file_manifest (
    file_sha256       VARCHAR PRIMARY KEY,
    source_id         VARCHAR NOT NULL,
    original_name     VARCHAR NOT NULL,
    landing_path      VARCHAR,
    stored_path       VARCHAR NOT NULL,
    size_bytes        BIGINT,
    arrival_seq       INTEGER NOT NULL,   -- order in which distinct files arrived
    first_seen_run_id VARCHAR,
    first_seen_at     TIMESTAMP,
    status            VARCHAR NOT NULL,   -- landed | parsed | failed
    attempts          INTEGER DEFAULT 0,
    error             VARCHAR,
    parsed_at         TIMESTAMP
);

-- Every time a file is seen in the landing zone (re-deliveries included).
CREATE TABLE IF NOT EXISTS bronze.file_sighting (
    run_id       VARCHAR,
    file_sha256  VARCHAR,
    landing_path VARCHAR,
    outcome      VARCHAR,                 -- new | duplicate | retry
    seen_at      TIMESTAMP
);

-- SILVER: typed, conformed observations. One row per (file, state row). All versions are kept.
CREATE TABLE IF NOT EXISTS silver.energy_observation (
    source_id             VARCHAR NOT NULL,
    grain                 VARCHAR NOT NULL,     -- day | month
    period_start          DATE NOT NULL,
    period_end            DATE NOT NULL,
    state_code            VARCHAR,              -- NULL for non-state rows (regions, bulk consumers)
    raw_state_name        VARCHAR NOT NULL,
    energy_met_mu         DOUBLE,
    energy_shortage_mu    DOUBLE,
    energy_requirement_mu DOUBLE,               -- NULL when the source does not publish it
    reported_on           DATE,                 -- publication date printed in the document
    doc_status            VARCHAR,              -- final | provisional | revised | unknown
    file_sha256           VARCHAR NOT NULL,
    arrival_seq           INTEGER NOT NULL,
    run_id                VARCHAR,
    ingested_at           TIMESTAMP,
    PRIMARY KEY (file_sha256, raw_state_name)
);

-- Current version of each observation. Precedence: revised > final > provisional,
-- then the later publication date, then the later arrival. A late-arriving OLDER report
-- therefore never overwrites a newer one.
CREATE OR REPLACE VIEW silver.energy_current AS
SELECT * EXCLUDE (rn) FROM (
    SELECT o.*,
           count(*) OVER w_all AS versions_seen,
           row_number() OVER (
               PARTITION BY source_id, grain, period_start, state_code
               ORDER BY CASE doc_status WHEN 'revised' THEN 3 WHEN 'final' THEN 2
                                        WHEN 'provisional' THEN 1 ELSE 0 END DESC,
                        reported_on DESC NULLS LAST,
                        arrival_seq DESC) AS rn
    FROM silver.energy_observation o
    WHERE state_code IS NOT NULL
    WINDOW w_all AS (PARTITION BY source_id, grain, period_start, state_code)
) WHERE rn = 1;

-- Data-quality results, one set per run (history kept).
CREATE TABLE IF NOT EXISTS ops.dq_result (
    run_id       VARCHAR,
    check_name   VARCHAR,
    severity     VARCHAR,       -- FAIL (blocks a value) | WARN | INFO
    source_id    VARCHAR,
    state_code   VARCHAR,
    period_start DATE,
    observed     DOUBLE,
    expected     DOUBLE,
    message      VARCHAR
);

-- What changed in gold in each run (inserted / updated / deleted rows).
CREATE TABLE IF NOT EXISTS ops.gold_change_log (
    run_id      VARCHAR,
    state_code  VARCHAR,
    date        DATE,
    change_type VARCHAR,
    old_value   VARCHAR,
    new_value   VARCHAR
);

-- GOLD: one row per state per day in scope.
CREATE TABLE IF NOT EXISTS gold.state_daily_energy (
    state_code             VARCHAR,
    state_name             VARCHAR,
    region                 VARCHAR,
    date                   DATE,
    energy_required_mu     DOUBLE,
    energy_supplied_mu     DOUBLE,
    energy_shortfall_mu    DOUBLE,
    shortfall_pct          DOUBLE,
    required_is_derived    BOOLEAN,   -- TRUE when required = supplied + shortfall (source does not publish it)
    selected_source        VARCHAR,
    selected_reported_on   DATE,
    selected_file_sha256   VARCHAR,
    selected_versions_seen INTEGER,
    sources_available      INTEGER,
    secondary_source       VARCHAR,
    secondary_supplied_mu  DOUBLE,
    cross_source_diff_pct  DOUBLE,
    quality_status         VARCHAR,   -- OK | WARN | MISSING
    quality_notes          VARCHAR,
    run_id                 VARCHAR,
    built_at               TIMESTAMP,
    PRIMARY KEY (state_code, date)
);

-- GOLD: monthly reference from CEA, side by side with what the daily data says.
CREATE TABLE IF NOT EXISTS gold.state_monthly_reference (
    state_code                VARCHAR,
    month                     DATE,
    cea_doc_status            VARCHAR,
    cea_required_mu           DOUBLE,
    cea_supplied_mu           DOUBLE,
    cea_not_supplied_mu       DOUBLE,
    cea_avg_daily_supplied_mu DOUBLE,
    window_days               INTEGER,
    window_avg_daily_supplied DOUBLE,
    diff_pct                  DOUBLE,
    run_id                    VARCHAR,
    PRIMARY KEY (state_code, month)
);
"""


def connect(path: Path, read_only: bool = False) -> duckdb.DuckDBPyConnection:
    path.parent.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect(str(path), read_only=read_only)
    if not read_only:
        con.execute(DDL)
    return con
