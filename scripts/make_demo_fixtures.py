"""Create the two SIMULATED files used by the demo (committed under data/demo/).

These are NOT real publications. They are derived from the real Grid-India report so the
demo can show how the pipeline handles events we did not happen to observe in the sample week:

1. A corrected re-issue of the 26-Nov-2026 report: published two days later (Date of
   Reporting 29-Nov-2026 instead of 27-Nov-2026) with Punjab's Energy Met changed
   159.62 -> 163.62 MU and Energy Shortage 8.95 -> 4.95 MU.
2. A corrupt (truncated) copy of the 25-Nov-2026 report, as if a download was cut off.

Run:  python scripts/make_demo_fixtures.py
"""
from __future__ import annotations

import sys
from datetime import datetime
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "data" / "raw" / "grid_india"
OUT = ROOT / "data" / "demo" / "grid_india"

REVISION = {"state": "Punjab", "energy_met": 163.62, "energy_shortage": 4.95,
            "date_of_reporting": datetime(2026, 11, 29)}


def make_revision() -> Path:
    src = RAW / "26.11.26_NLDC_PSP.xls"
    df = pd.read_excel(src, sheet_name="MOP_E", header=None)
    # Locate cells by label, the same way the parser does.
    r_date = next(r for r in range(15) if str(df.iat[r, 6]).startswith("Date of Reporting"))
    df.iat[r_date, 8] = REVISION["date_of_reporting"]
    r_state = df.index[df[1] == REVISION["state"]][0]
    old = (df.iat[r_state, 4], df.iat[r_state, 8])
    df.iat[r_state, 4] = REVISION["energy_met"]
    df.iat[r_state, 8] = REVISION["energy_shortage"]
    df.iat[0, 0] = "SIMULATED REVISION FOR DEMO - NOT A REAL GRID-INDIA PUBLICATION"
    OUT.mkdir(parents=True, exist_ok=True)
    dest = OUT / "26.11.26_NLDC_PSP_REVISED_SIMULATED.xlsx"
    with pd.ExcelWriter(dest, engine="openpyxl") as xw:
        df.to_excel(xw, sheet_name="MOP_E", header=False, index=False)
    print(f"wrote {dest.relative_to(ROOT)}  (Punjab met/shortage {old} -> "
          f"({REVISION['energy_met']}, {REVISION['energy_shortage']}))")
    return dest


def make_corrupt() -> Path:
    src = RAW / "25.11.26_NLDC_PSP.xls"
    dest = OUT / "25.11.26_NLDC_PSP_CORRUPT_SIMULATED.xls"
    OUT.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(src.read_bytes()[:20_000])
    print(f"wrote {dest.relative_to(ROOT)}  (first 20,000 bytes only)")
    return dest


if __name__ == "__main__":
    make_revision()
    make_corrupt()
    sys.exit(0)
