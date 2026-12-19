# Sources

All files were downloaded manually on **19 December 2026** and are committed unchanged under `data/raw/`.

## 1. Grid-India (NLDC) – Daily Power Supply Position report  · primary daily source

- **Publisher:** Grid Controller of India Ltd. (Grid-India, formerly POSOCO), National Load Despatch Centre
- **Page:** https://grid-india.in/en/reports/daily-psp-report
- **Files used:** `data/raw/grid_india/01.11.26_NLDC_PSP.xls` … `30.11.26_NLDC_PSP.xls` (30 files, one per day of November; the product uses 24–30 Nov, the rest supports the CEA reconciliation; a PDF with the same content is also published). Original URLs are in `data/MANIFEST.csv`; the website's file names end in a number (`_597.xls`), dropped here for readability.
- **Example file URL:** `https://webcdn.grid-india.in/files/grdw/2026/11/24.11.26_NLDC_PSP_597.xls`
- **Why:** the national, consolidated daily figures for every state, machine-readable (XLS), published the next morning. It is the standard public reference for daily state power supply position.

**Field mapping** (sheet `MOP_E`, section "C. Power Supply Position in States"):

| source field | target | note |
|---|---|---|
| file name `DD.MM.YY_NLDC_PSP` | `date` | the day covered (see DESIGN §3 for why not the sheet) |
| "Date of Reporting" | `selected_reported_on` | publication date = version marker |
| States | `state_code` via `config/states.csv` aliases | e.g. `UP`, `J&K(UT) & Ladakh(UT)`; "Bulk Consumer_*" rows are not states |
| Energy Met (MU) | `energy_supplied_mu` | |
| Energy Shortage (MU) | `energy_shortfall_mu` | |
| Max.Demand Met during the day (MW) | `peak_demand_met_mw` | |
| Shortage at Maximum Demand (MW) | `peak_shortage_mw` | |
| Section A "Energy Met (MU)" per region | `silver.region_total` | used to check the state rows add up |
| — | `energy_required_mu` | **not published**; derived as met + shortage (`required_is_derived = TRUE`) |

**Limitations:** no explicit requirement column; the day covered is not printed in the sheet; no
revision marker (a re-issue can only be recognised by a different file/publication date); file naming
changed from `NLDC_PSP` to `NLDC_PSPNEW` on 15 Dec 2026 (layout unchanged, outside our window); figures
are operational (grid-level), not settlement/metered values.

**Errors found in the published reports** (by the `region_total_mismatch` check, then checked by hand):

| report | finding | evidence that it is the source, not the parser |
|---|---|---|
| 3 Nov 2026 | WR state rows add up to 1,547.4 MU, report's WR total is 1,653.0 (−6.4%) | Madhya Pradesh is shown with 231 MU; it is 331 MU on 2 Nov and 326 MU on 4 Nov, and its peak that day (17,758 MW) is normal |
| 9 Nov 2026 | WR state rows add up to 1,388.6 MU, report's WR total is 1,285.0 (+8.1%) | Madhya Pradesh is shown with 421.4 MU; that is an average load of 17,558 MW, above its own peak of 16,937 MW that day |

Both are outside the product's scope (Punjab, Rajasthan, UP; 24–30 Nov). They are flagged, not corrected:
we do not know the true figure.

**Replaced in place:** the 23 Nov file on the website is `23.11.26_NLDC_PSP_H&E v3_913.xls`, so it was
replaced at least twice after first publication. Only the version online on 19 Dec could be captured.

## 2. NRLDC – Daily Power Supply Position / Daily Operation Report  · secondary daily source

- **Publisher:** Grid-India, Northern Regional Load Despatch Centre
- **Page:** https://nrldc.in/daily/daily-psp-report
- **Files used:** `data/raw/nrldc/daily011126.pdf` … `daily301126.pdf` (30 PDFs, all of November; 14 pages each; we use page 1). The final "Region" row of section 2(A) is kept as the Northern Region total.
- **Download URL pattern:** `https://nrldc.in/download-file?any=Reports%2FDaily%2FDaily%20PSP%20Report%2F<id>-w-dailyDDMMYY.pdf`
- **Why:** a separate report type from a different publisher desk, and it publishes **requirement**
  explicitly, which lets us verify the identity required = met + shortage.

**Field mapping** (page 1, section "2(A) State's Load Details (At State Periphery) in MU"):

| source field | target |
|---|---|
| "Power Supply Position in Northern Region For DD-Mon-YYYY" | `date` |
| "Date of Reporting" | `reported_on` |
| State | `state_code` (`UTTARPRADESH`, wrapped names like `HIMACHAL`/`PRADESH` handled) |
| Requirement (Net MU) | `energy_required_mu` |
| Shortage (Net MU) | `energy_shortfall_mu` |
| Consumption (Net MU) | `energy_supplied_mu` |

**Limitations:** PDF only (text extraction; layout changes break parsing, so the parser fails loudly);
covers only the 9 Northern Region states/UTs; upstream data is the same SLDC/RLDC data that NLDC
consolidates, so it is not a fully independent measurement. **Gap seen during the source survey:** the
NRLDC listing has no report for 13 Dec 2026 (outside our window). That is the kind of gap the fallback and
MISSING logic exists for.

## 3. CEA – Power Supply Position (Energy), monthly  · monthly reference

- **Publisher:** Central Electricity Authority, Ministry of Power
- **Page:** https://cea.nic.in/reports/dashboardView?headingId=107&subHeadingId=1003&subSubHeadingId=10010&title=Power%20Supply%20Position%20-%20Energy&lang=en
- **File used:** `data/raw/cea/cea_psp_energy_2026-11_provisional.html`, from
  `https://cea.nic.in/energy-peak-monthly-pdf?month=2026-11&type=ENERGY` (an HTML report page; no Excel version was offered for Nov-2026)
- **Why:** the official monthly energy requirement / supplied / not supplied per state. All 30 days of
  daily data are summed and reconciled against it (within 0.6% on energy supplied for all three states),
  and it shows how much of the month's shortfall the week explains.

**Field mapping:**

| source field | target (`gold.state_monthly_reference`) |
|---|---|
| page title "Power Supply Position - Energy - November,2026" | `month` |
| heading "(Provisional)" / "(Revised)" | `cea_doc_status` |
| Energy Requirement (MU), month | `cea_required_mu` |
| Energy Supplied (MU), month | `cea_supplied_mu` |
| Energy not Supplied (MU), month | `cea_not_supplied_mu` |

**Limitations:** monthly only; **provisional** at download time (CEA later publishes a revised version);
compiled from state utilities' submissions, so definitions differ slightly from the grid operators'
daily figures; rounded to whole MU. The HTML contains a commented-out "Revised" heading, so the parser
deliberately ignores HTML comments.

## Overlaps and how they are resolved

| overlap | rule |
|---|---|
| Grid-India and NRLDC report the same state-day | Grid-India preferred; NRLDC used if Grid-India is missing or fails checks; the difference is stored and > 1% → WARN. In the sample they are identical for all 21 state-days. |
| the same report published twice | later publication wins; both kept in silver; INFO note; gold change logged |
| provisional vs revised (CEA) | revised wins regardless of arrival order |
| daily vs monthly | never combined into one number; the month's daily values are summed and compared with CEA (`gold.state_monthly_reference`) |

## Simulated files (demo only)

`data/demo/grid_india/26.11.26_NLDC_PSP_REVISED_SIMULATED.xlsx`,
`data/demo/grid_india/26.11.26_NLDC_PSP_DRAFT_SIMULATED.xlsx` and
`data/demo/grid_india/25.11.26_NLDC_PSP_CORRUPT_SIMULATED.xls` are **not real publications**. They are
generated from the real 26 and 25 Nov reports by `scripts/make_demo_fixtures.py`, to demonstrate a
correction, an older version arriving last, and a failure, which did not happen to occur in the sample
week. The two .xlsx files have a banner in cell A1 saying so, and any gold row built from one of them has
`built_from_simulated = true` and a `simulated_input` WARN.
