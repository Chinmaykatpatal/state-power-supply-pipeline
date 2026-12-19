# Design

## 1. Goal and target model

**Question the data must answer:** for a given state and day, how much electricity was required,
how much was supplied, and how much was not supplied? How sure are we of those numbers?

**Grain:** one row per `(state_code, date)`. Units are MU (million units = million kWh = GWh),
which is the unit every source publishes in, so no conversion is needed.

`gold.state_daily_energy`

| column | meaning |
|---|---|
| `state_code`, `state_name`, `region` | conformed state identity from `config/states.csv` |
| `date` | the operating day the figures describe (not the publication day) |
| `energy_required_mu` | energy requirement |
| `energy_supplied_mu` | energy met / consumption |
| `energy_shortfall_mu` | energy shortage (not supplied) |
| `shortfall_pct` | shortfall / required × 100 |
| `peak_demand_met_mw`, `peak_shortage_mw` | maximum demand met during the day and the shortage at that moment (from Grid-India; NULL if the selected source does not publish them) |
| `required_is_derived` | TRUE when the chosen source does not publish requirement and we computed supplied + shortfall |
| `selected_source`, `selected_reported_on`, `selected_file_sha256`, `selected_versions_seen` | lineage: which report, which publication and which exact file the numbers came from, and how many versions exist |
| `sources_available`, `secondary_source`, `secondary_supplied_mu`, `cross_source_diff_pct` | what the other source says |
| `quality_status` | `OK`, `WARN` (usable but flagged) or `MISSING` (no usable value, left empty) |
| `quality_notes` | human-readable reasons, e.g. `[WARN] cross_source_mismatch: ...` |
| `built_from_simulated` | TRUE if the selected file is one of the simulated demo files |

Why this shape: the people using it want the three numbers, but they also need to know **where each
number came from and whether to trust it**, without opening another table. Lineage and status sit on
the row itself, and the full detail is in `ops.dq_result`.

## 2. Layers

| layer | table(s) | what it guarantees |
|---|---|---|
| landing | `data/raw/<source>/` | files exactly as downloaded, never modified |
| **bronze** | `bronze.file_manifest`, `bronze.file_sighting`, `warehouse/bronze/<source>/<sha>__<name>` | every distinct file ever received is recorded once, keyed by SHA-256. An immutable copy is kept, so silver can be rebuilt even if the landing zone is cleaned. Every delivery (including re-deliveries) is logged as a sighting. |
| **silver** | `silver.energy_observation`, view `silver.energy_current` | typed, conformed rows, one per (file × state row), with source, period, publication date, document status and arrival order. **All versions are kept.** The view picks the current one. Non-state rows (regional totals, bulk consumers) are kept with `state_code = NULL`. |
| **silver** | `silver.region_total` | the region totals printed in each report, so the state rows can be checked against them |
| **gold** | `gold.state_daily_energy`, `gold.state_monthly_reference` | one trusted, explained value per state-day in scope, plus the month reconciled against CEA |
| ops | `ops.pipeline_run`, `ops.dq_result`, `ops.gold_change_log` | run history, quality findings per run, and what changed in gold per run |

Silver contains **every state** in the reports, not just the three in scope. Scope is applied only at gold.
That is why adding a state is a config change, not a re-ingest.

## 3. Source priority and version rules

**Daily value per state-day:** take the first source in `daily_priority = ["grid_india_psp", "nrldc_psp"]`
whose current version passes the blocking (FAIL) checks.

- **Grid-India first:** it is the national consolidated report, covers all states with one
  parser, comes as a machine-readable XLS, and is the report most users cite.
- **NRLDC second:** an independent publication path (regional, PDF). It also publishes the
  requirement explicitly, so it lets us confirm that required = supplied + shortfall.
- If the preferred source is missing or fails checks, the fallback is used and the row is **WARN**
  with a `fallback_source_used` note.
- If neither has a usable value, the row is **MISSING** with empty numbers. We do not estimate, because
  a made-up number in a "trustworthy" dataset is worse than a visible gap.

**Which version of a report is current** (`silver.energy_current`), per source, state and period:

1. document status: `revised` > `final` > `provisional` (CEA labels its monthly reports)
2. then the later publication date printed in the document (`reported_on`)
3. then the later arrival (`arrival_seq`)

So a correction published later always wins, and an **older version that arrives late never
overrides a newer one** (tested in `test_older_version_arriving_late_does_not_override`).

**Which day a Grid-India report covers.** The sheet only says "Report for previous day" next to the
publication date. A re-issue is published later for the same day, so working the day out from the
publication date would file a correction under the wrong day. (The demo actually caught this bug
during development.) The day is therefore taken from Grid-India's own file-name convention
`DD.MM.YY_NLDC_PSP`, and the publication date is used only as the version marker. If a file name has
no date, the parser falls back to publication − 1 and records a note. NRLDC prints the day explicitly
("Power Supply Position in Northern Region For 24-Nov-2026"), and its file name is checked against
that (`filename_date_mismatch`).

## 4. Data quality

| check | level | what it catches |
|---|---|---|
| `missing_value` | FAIL | blank energy met / shortage |
| `negative_value` | FAIL | negative energy |
| `identity_required_eq_met_plus_shortage` | FAIL | requirement ≠ met + shortage (beyond 0.05 MU rounding), where requirement is published |
| `no_usable_source` | FAIL | no source has a usable value for a state-day → gold MISSING |
| `fallback_source_used` | WARN | preferred source missing/failed; secondary used |
| `cross_source_mismatch` | WARN | the two daily sources differ by > 1% in energy supplied |
| `supply_outlier` | WARN | a day is > 25% away from the state's median over the window |
| `published_before_period_end` | WARN | publication date ≤ covered day (wrong file/date) |
| `filename_date_mismatch` | WARN | file name date ≠ date printed inside (NRLDC) |
| `monthly_plausibility` | WARN | window average daily supply differs from CEA's monthly average by > 15% |
| `monthly_reconciliation` | WARN | for a complete month, the summed daily supply differs from CEA's monthly figure by > 3% |
| `duplicate_state_in_report` | FAIL | a state appears twice in one report; that source's value for the state-day is not used |
| `state_missing_from_report` | WARN | a state the report always covers is absent (e.g. a truncated table) |
| `unmapped_label` | WARN | a row label not in `config/states.csv` (a renamed state would otherwise disappear silently) |
| `region_total_mismatch` | WARN | a region's state rows do not add up to the region total printed in the same report (> 1%) |
| `simulated_input` | WARN | the file is a simulated demo file |
| `revised_value` / `republished_same_value` | INFO | a source re-issued the state-day (with or without changes) |
| `late_publication` | INFO | published more than 2 days after the covered day |
| `late_arrival` | INFO | file arrived after data for a later day was already loaded |
| `monthly_reference_provisional` | INFO | CEA figures used for plausibility are provisional |
| `monthly_reconciliation_incomplete` | INFO | not every day of the month has daily data, so the month is not reconciled |

**Where checks run.** Row checks run on the product window. Report-structure checks (duplicate, missing,
unmapped, region total) run on **every daily file loaded**, because a broken report is worth knowing about
even when it is outside the window. A file-level finding is attached to a gold row only if it concerns the
exact file that row was built from (a problem in a superseded version does not flag the correction), and a
region-total finding only to states in that region.

**What they found in the real data.** Over the 60 November reports, two real inconsistencies: on 3 and
9 Nov, Grid-India's Western Region rows do not add up to its own WR total (details in `docs/SOURCES.md`).
| parse errors | file status `failed` → `quarantined` | layout changed, truncated file, missing sheet or section |

Parsers locate data **by labels**, not cell positions. For example, the Grid-India parser finds the
"C. Power Supply Position in States" section and the "Energy Met" / "Energy Shortage (MU)" headers.
A moved column is handled; a removed column raises `ParseError` instead of silently reading the wrong
numbers. Tolerances are in `config/pipeline.toml`.

## 5. Reruns, failures, late files, corrections

| situation | behaviour |
|---|---|
| rerun with nothing new | every file is a `duplicate` sighting; silver untouched; gold rebuilt to identical content; `gold_rows_changed = 0`; CSV exports byte-identical |
| same file re-delivered under a new name | same hash → `duplicate`, skipped |
| a file fails to parse | marked `failed` with the error; that file's rows are not loaded; run status `partial`; retried automatically next run; `quarantined` after 3 attempts (kept in bronze for inspection) |
| crash mid-run | each file's silver load is one transaction (delete-then-insert by file hash, so a retry never duplicates); gold is replaced in one transaction; the run is logged `failed`; the next run picks up whatever was not yet `parsed` |
| late file (older day) | loaded normally; gold for that day is recomputed; `late_arrival` INFO |
| correction / re-issue | new hash → new silver version → becomes current by the rules above → gold updated, `ops.gold_change_log` records old and new values, and the old version stays in silver |
| older version arrives after a newer one | stored as history; does not become current |
| two runs at once | DuckDB holds a file lock, so the second run fails fast instead of corrupting data |

**Gold is a full recompute from silver each run.** With 21 rows that is instant, and it makes gold
deterministic and idempotent by construction. The change log provides the "what changed" view that an
incremental merge would otherwise give. At national scale, I would recompute only the date partitions
touched by new silver rows. The selection rule does not change, so this is an optimisation, not a
redesign. One subtlety: the outlier check depends on the whole window, so partitions would need a
small look-back.

## 6. Assumptions and trade-offs

- **Northern Region states** so that a second, independent daily report (NRLDC) exists for every state.
  Rajasthan and Punjab also have non-trivial demand and some shortages; UP is the largest state by demand.
- **Requirement for Grid-India rows is derived** (supplied + shortfall). NRLDC publishes requirement, and
  the identity holds exactly for all 21 state-days, which supports the derivation.
- **Shortfall = what grid operators record as shortage/load shedding.** It does not include suppressed
  demand that was never asked for. This is stated in the report and by the agent.
- **The product stays at 7 days, but the whole month is loaded as supporting data.** The brief asks for a
  seven-day window and says not to widen scope. The other 23 days of November are used only to reconcile
  the month with CEA (a week cannot be reconciled with a month) and to run the parsers and structure
  checks on 60 real files instead of 14. They never appear in `gold.state_daily_energy`.
- **CEA reconciliation is on energy supplied.** The month's summed daily supply is compared with CEA's
  figure (WARN beyond 3%). Shortfall is compared and reported but not flagged, because CEA's "energy not
  supplied" comes from state utilities and is defined slightly differently. Result: within 0.6% for all
  three states; Punjab's shortfall 49.37 MU vs CEA 49 MU.
- **Version order has day precision.** Grid-India prints only the publication date, so two re-issues on
  the same day are ordered by arrival.
- **DuckDB + files** instead of a server database: zero setup, SQL, transactions, Parquet export. For a
  team setting the same layers map onto Postgres/BigQuery/Delta tables.
- **No orchestration framework** (Airflow/Dagster). The pipeline is one idempotent command. A scheduler
  would call `python -m powerdata run` after the downloader.

## 7. How acquisition would be automated

Files were downloaded manually for this exercise (2026-12-19), but each source has a predictable URL
or listing API that I saw while downloading:

| source | how to discover new files | schedule |
|---|---|---|
| Grid-India daily PSP | the report page is backed by a JSON listing API (`webapi.grid-india.in/api/v1/file`); file URLs look like `webcdn.grid-india.in/files/grdw/<yyyy>/<mm>/<dd.mm.yy>_NLDC_PSP_<n>.xls` | daily ~10:00 IST; re-list the last 7 days each run to catch re-issues (the hash tells us if anything changed) |
| NRLDC daily PSP | DataTables JSON endpoint `nrldc.in/get-documents-list/111` (title, date, file name); download via `nrldc.in/download-file?any=...` | daily; same 7-day look-back |
| CEA monthly PSP | `cea.nic.in/energy-peak-monthly-pdf?month=YYYY-MM&type=ENERGY` | monthly; re-fetch the last 3 months to pick up *Revised* versions |

The downloader would only write into the landing folders. Everything after that is already handled
by the pipeline: deduplication by hash, version precedence, late files and failures. I would add
retries with back-off, a polite request rate, and an alert when an expected file has not appeared by
a deadline (that becomes a `no_usable_source` FAIL in gold anyway).

## 8. Not done / next steps

- **Automated downloader:** designed above, not built (manual download was acceptable for the exercise).
- **CEA revised report** for November 2026 is not published yet, so the provisional → revised switch is
  covered by the version rule and by tests, but not by a real file.
- **LLM agent mode** (`ask --llm`) is implemented against the Anthropic Messages API, but was not run
  against the live API in this environment. The offline agent is tested.
- **Partition-incremental gold** for scale (see section 5).
- **Earlier versions replaced in place:** the 23 Nov Grid-India file is named `v3` on the website, so it
  was replaced at least twice; only the version online at download time could be captured. A downloader
  polling regularly would keep every version (the pipeline already handles them).
- **Peak demand from NRLDC:** only Grid-India's peak columns are parsed, so a row that falls back to
  NRLDC has no peak values.
- **Schema-drift alerting:** parsers already fail loudly; a next step is a nightly check that compares
  each new file's labels with the expected ones and opens an alert before the parse is attempted.
