# India state power data product

A small, reproducible pipeline that builds a **trustworthy daily dataset of electricity energy
required, supplied and shortfall** for three Indian states, from two independent public report
types plus a monthly reference, with bronze / silver / gold layers, data-quality checks and
safe handling of reruns, late files, corrections and failures.

| | |
|---|---|
| **States** | Punjab (PB), Rajasthan (RJ), Uttar Pradesh (UP), all in the Northern Region |
| **Period** | 24 – 30 November 2026 (7 days) |
| **Daily sources** | Grid-India (NLDC) Daily PSP report (XLS) · NRLDC Daily PSP report (PDF) |
| **Monthly reference** | CEA "Power Supply Position – Energy", November 2026 (HTML, provisional) |
| **Output** | `gold.state_daily_energy`: 21 rows (3 states × 7 days), in MU (million kWh) |
| **Stack** | Python 3.11+, DuckDB, pandas, pdfplumber, xlrd/openpyxl. Runs locally, no services. |

All downloaded files are committed under [`data/raw/`](data/raw/), so everything runs offline.

---

## Quick start

```bash
git clone https://github.com/Chinmaykatpatal/state-power-supply-pipeline.git
cd state-power-supply-pipeline
python -m venv .venv
# Windows: .venv\Scripts\activate      macOS/Linux: source .venv/bin/activate
pip install -e ".[dev]"

python -m powerdata run        # bronze -> silver -> quality -> gold, exports to outputs/
python -m powerdata show       # print the gold table
python -m powerdata report     # write outputs/analysis.md
python -m powerdata status     # runs, files, quality findings
python scripts/demo.py         # rerun / late file / correction / failure demonstration
python -m pytest -q            # 22 tests
```

> **Windows note:** keep the clone in a short path (e.g. `C:\dev\state-power-supply-pipeline`).
> Python on Windows cannot open paths longer than 260 characters unless long paths are enabled.

Ask questions of the curated data (optional agent):

```bash
python -m powerdata ask "What was Punjab's total shortfall?"
python -m powerdata ask "Which day had the highest shortfall?"
python -m powerdata ask "What was the shortfall in Maharashtra?"     # -> not in this dataset

# LLM mode (Claude writes read-only SQL against the warehouse):
pip install -e ".[llm]"
ant auth login                 # or set ANTHROPIC_API_KEY
python -m powerdata ask "Compare Punjab's worst day with its weekly average" --llm --verbose
```

---

## Result

| state | required (MU) | supplied (MU) | shortfall (MU) | shortfall % | days with shortfall |
|---|---:|---:|---:|---:|---:|
| Punjab | 1,156.85 | 1,126.28 | 30.57 | 2.64 | 6 of 7 |
| Rajasthan | 2,256.18 | 2,256.18 | 0.00 | 0.00 | 0 |
| Uttar Pradesh | 2,471.01 | 2,471.01 | 0.00 | 0.00 | 0 |

- Punjab's worst day was 26 Nov: 8.95 MU short (5.3% of requirement).
- Grid-India and NRLDC agree exactly on all 21 state-days.
- The week's average daily supply is within 4.1% of CEA's November monthly average for all three states.
- This one week accounts for about 62% of the 49 MU that CEA reports as "not supplied" in Punjab for all of November.

Full tables and caveats: [`outputs/analysis.md`](outputs/analysis.md). Data: [`outputs/gold_state_daily_energy.csv`](outputs/gold_state_daily_energy.csv).

---

## How it works (short version)

```
data/raw/<source>/   landing zone (committed samples)
      │
      ▼  BRONZE  bronze.file_manifest     every distinct file, keyed by SHA-256; immutable copy kept;
      │                                   re-deliveries recorded as 'duplicate' and skipped
      ▼  SILVER  silver.energy_observation  parsed, typed rows, ALL versions kept (one row per file × state)
      │          silver.energy_current      view: current version per source/state/day
      │                                     (revised > final > provisional, then later publication, then later arrival)
      ▼  QUALITY ops.dq_result            FAIL blocks a value, WARN flags it, INFO adds context
      ▼  GOLD    gold.state_daily_energy  one row per state-day: source-priority pick + lineage + quality status/notes
                 gold.state_monthly_reference   CEA month vs window average
                 ops.gold_change_log      what changed in gold in each run
```

- **Source priority:** Grid-India first (national, machine-readable XLS), NRLDC as fallback. A value is
  only used if it passes the blocking checks. When neither source has a usable value, the day is
  **MISSING**. It is never filled or estimated.
- **Reruns** are idempotent: same bytes produce the same hash, so the file is skipped, gold is unchanged
  and the exports are byte-identical.
- **Corrections:** a re-issued report becomes a new version in silver. The later publication wins,
  history is kept, and the gold change is logged. A *late older* version never overrides a newer one.
- **Failures:** one bad file is marked `failed` with its error and the run finishes as `partial`.
  It is retried on the next run and quarantined after 3 attempts. Gold is rebuilt in a single
  transaction, so a crash never leaves it half-written.

Design and trade-offs: [`docs/DESIGN.md`](docs/DESIGN.md) · Sources, field mapping and gaps:
[`docs/SOURCES.md`](docs/SOURCES.md) · Demo output: [`outputs/demo_transcript.txt`](outputs/demo_transcript.txt)

---

## The demo (`python scripts/demo.py`)

The demo uses a throw-away `demo_workspace/` and feeds files in the order they could realistically arrive:

1. **First load** without Grid-India 27 & 30 Nov and NRLDC 30 Nov. 27 Nov falls back to NRLDC (WARN); 30 Nov is MISSING.
2. **Rerun** with nothing new: 11 duplicates, 0 gold changes.
3. **Late files arrive:** 27 Nov switches to the preferred source and 30 Nov is filled. The late file is logged as `late_arrival`.
4. **Duplicate delivery** of the same file under another name is recognised by its hash and skipped.
5. **Correction:** a re-issued 26 Nov report replaces Punjab's value. Silver keeps both versions, the gold change is logged, and the row becomes WARN because it now disagrees with NRLDC.
6. **Failure:** a truncated file is recorded as `failed` and the run is `partial`. Gold is untouched and the file is retried on the next run.

Steps 5 and 6 use two **simulated** files in [`data/demo/`](data/demo/), made from the real report by
[`scripts/make_demo_fixtures.py`](scripts/make_demo_fixtures.py). They are clearly named `*_SIMULATED*`.
Everything else in the repository is real published data.

---

## Repository layout

```
config/pipeline.toml        scope (states, dates), source priority, quality tolerances
config/states.csv           state codes, regions and the name aliases used by each source
data/raw/                   downloaded samples: grid_india/ (7 XLS), nrldc/ (7 PDF), cea/ (1 HTML)
data/demo/                  2 SIMULATED files for the correction and failure demo
src/powerdata/
  sources/                  one parser per source -> common ParsedReport shape
  ingest.py                 bronze (hash, register, copy) + silver (parse, conform, version)
  quality.py                data-quality checks (pure functions)
  gold.py                   source selection, gold build, change log, CEA plausibility
  pipeline.py               orchestration + run log + exports
  report.py                 example analysis -> outputs/analysis.md
  agent.py                  question answering (offline rules, or Claude with a read-only SQL tool)
  cli.py                    `python -m powerdata ...`
scripts/demo.py             reproducible rerun / late / correction / failure demo
tests/                      parser, quality and end-to-end tests
outputs/                    committed example outputs (gold CSV/Parquet, analysis, demo transcript)
```

## Changing the scope

Edit `config/pipeline.toml`, e.g. `states = ["PB", "RJ", "UP", "HR"]`, and run
`python -m powerdata run`. Silver already contains every state in the reports, so gold picks up
Haryana without new downloads. A state outside the Northern Region (e.g. `MH`) would have Grid-India
data only, with no NRLDC cross-check. That is visible in `sources_available` and `secondary_source`.

## What is not done

See [the "Not done / next steps" section in DESIGN.md](docs/DESIGN.md#not-done--next-steps). In short: no automated
downloader (the approach is documented), the CEA *revised* report for November is not out yet, and
the LLM agent mode is implemented but was not exercised against the live API here.
