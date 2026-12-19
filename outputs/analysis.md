# Example analysis: daily energy required, supplied and shortfall

_Generated 2026-12-19 14:00 from `gold.state_daily_energy`. Scope: PB, RJ, UP, 2026-11-24 to 2026-11-30. Units: MU (million kWh = GWh)._

## 1. Headline numbers for the week

| state | days_with_data | required_mu | supplied_mu | shortfall_mu | shortfall_pct | days_with_shortfall | avg_daily_supplied_mu |
|---|---|---|---|---|---|---|---|
| Punjab | 7 | 1,156.85 | 1,126.28 | 30.57 | 2.64 | 6 | 160.90 |
| Rajasthan | 7 | 2,256.18 | 2,256.18 | 0.00 | 0.00 | 0 | 322.31 |
| Uttar Pradesh | 7 | 2,471.01 | 2,471.01 | 0.00 | 0.00 | 0 | 353.00 |

- **Punjab** had a shortfall of 30.57 MU on 6 of 7 days (2.64% of requirement).

- Rajasthan, Uttar Pradesh met the entire requirement on every day with data.

## 2. Worst day per state (by shortfall)

| state | date | required_mu | supplied_mu | shortfall_mu | shortfall_pct |
|---|---|---|---|---|---|
| Punjab | 2026-11-26 | 168.57 | 159.62 | 8.95 | 5.31 |

## 3. Daily energy supplied (MU)

| date | PB | RJ | UP |
|---|---|---|---|
| 2026-11-24 | 153.21 | 315.08 | 356.19 |
| 2026-11-25 | 157.00 | 315.80 | 349.99 |
| 2026-11-26 | 159.62 | 322.19 | 349.92 |
| 2026-11-27 | 165.62 | 324.54 | 357.12 |
| 2026-11-28 | 168.12 | 325.85 | 355.97 |
| 2026-11-29 | 161.13 | 324.26 | 348.38 |
| 2026-11-30 | 161.58 | 328.46 | 353.44 |

## 4. Daily shortfall (MU)

| date | PB | RJ | UP |
|---|---|---|---|
| 2026-11-24 | 2.75 | 0.00 | 0.00 |
| 2026-11-25 | 8.73 | 0.00 | 0.00 |
| 2026-11-26 | 8.95 | 0.00 | 0.00 |
| 2026-11-27 | 5.67 | 0.00 | 0.00 |
| 2026-11-28 | 1.62 | 0.00 | 0.00 |
| 2026-11-29 | 0.00 | 0.00 | 0.00 |
| 2026-11-30 | 2.85 | 0.00 | 0.00 |

## 5. Do the two daily sources agree?

| selected_source | secondary_source | state_days | identical | max_diff_pct |
|---|---|---|---|---|
| grid_india_psp | nrldc_psp | 21 | 21 | 0.00 |

Grid-India's national report and NRLDC's regional report give identical energy-supplied figures for every state-day in the sample. That is expected (NLDC consolidates the RLDC figures), so the second source mainly protects against a missing or broken file rather than offering an independent measurement.

## 6. Reconciliation with CEA's monthly report (whole month)

The product covers one week, but the daily reports for the rest of the month are loaded too, only so they can be added up and compared with CEA's monthly figures (same source-priority rule as gold).

| state_code | month | cea_doc_status | days | cea_supplied_mu | daily_sum_supplied_mu | supplied_diff_pct | cea_not_supplied_mu | daily_sum_shortfall_mu | shortfall_diff_mu |
|---|---|---|---|---|---|---|---|---|---|
| PB | 2026-11 | provisional | 30 of 30 | 4,698.00 | 4,673.60 | -0.52 | 49.00 | 49.37 | 0.37 |
| RJ | 2026-11 | provisional | 30 of 30 | 9,294.00 | 9,294.64 | 0.01 | 0.00 | 0.00 | 0.00 |
| UP | 2026-11 | provisional | 30 of 30 | 10,816.00 | 10,752.17 | -0.59 | 0.00 | 0.00 | 0.00 |

- Summed over the whole month, the daily reports are within 0.6% of CEA's energy supplied for every state, and the summed daily shortfall is close to CEA's 'energy not supplied'. CEA's figures are provisional and come from state utilities, the daily ones from grid operators, so a small difference is expected.

Window average vs month average (a plausibility check on the week itself):

| state_code | cea_avg_daily | window_avg_daily | diff_pct | window_shortfall_mu | window_share_of_month_pct |
|---|---|---|---|---|---|
| PB | 156.60 | 160.90 | 2.74 | 30.57 | 62.40 |
| RJ | 309.80 | 322.31 | 4.04 | 0.00 |  |
| UP | 360.53 | 353.00 | -2.09 | 0.00 |  |

![Daily shortfall](shortfall_by_day.png)

## 7. Peak demand (MW)

| state | max_peak_demand_met_mw | max_peak_shortage_mw | shortfall_mu | days_short_but_zero_at_peak |
|---|---|---|---|---|
| Punjab | 9,604.00 | 0.00 | 30.57 | 6 |
| Rajasthan | 17,688.00 | 0.00 | 0.00 | 0 |
| Uttar Pradesh | 19,259.00 | 0.00 | 0.00 | 0 |

Peak demand and the shortage at the time of peak come from Grid-India (NRLDC does not publish them in the section we parse). A state can shed energy during the day while showing no shortage at its peak hour, so the MU shortfall, not the MW peak shortage, is the measure to use for 'how much was not supplied'.

## 8. What the checks found in the real reports

Report-structure checks run on every daily file loaded (60 files), not only the product week:

| report_day | check_name | message |
|---|---|---|
| 2026-11-03 | region_total_mismatch | 03.11.26_NLDC_PSP.xls: WR state rows add up to 1547.40 MU but the report's WR total is 1653.00 (-6.39%) |
| 2026-11-09 | region_total_mismatch | 09.11.26_NLDC_PSP.xls: WR state rows add up to 1388.60 MU but the report's WR total is 1285.00 (+8.06%) |

These are inconsistencies inside the published reports themselves (a region's state rows do not add up to the total printed in the same report). They are flagged, not corrected; the manual investigation is in docs/SOURCES.md.

## 9. Quality of the data behind these numbers

| quality_status | state_days |
|---|---|
| OK | 21 |

| severity | check_name | n |
|---|---|---|
| INFO | monthly_reference_provisional | 3 |
| WARN | region_total_mismatch | 2 |

| source_id | status | files |
|---|---|---|
| cea_monthly_psp | parsed | 1 |
| grid_india_psp | parsed | 30 |
| nrldc_psp | parsed | 30 |

## 10. Limitations to keep in mind

- **Requirement is derived** for 21 of 21 state-days: Grid-India publishes energy met and energy shortage, not requirement, so required = supplied + shortfall. NRLDC does publish requirement and the identity holds exactly on every day.

- **Shortfall means scheduled/unscheduled load shedding recorded by the grid operator.** It does not capture suppressed demand that was never requested, so 'zero shortfall' is not proof that all latent demand was met.

- **One week, three states.** Nothing here supports statements about trends, seasons or other states.

- **Both daily sources share an upstream** (state SLDC data via RLDC/NLDC), so their agreement is a consistency check, not independent confirmation.

- **CEA monthly data is provisional** at the time of download and may be revised.

- **Version order uses publication dates** (day precision). Two re-issues on the same day are ordered by arrival.
