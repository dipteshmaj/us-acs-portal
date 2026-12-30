# Full validation and benchmark tables

The paper summarizes these. This file is generated from the logs in `verification/` by `scripts/make_validation_tables.py`.

## 1. What the database holds

| Dataset | Tables | Rows | MiB |
|---|---:|---:|---:|
| ACS 5-year | 56 | 938,722 | 585.9141 |
| IRS SOI | 36 | 600,968 | 38.4727 |
| Census Gazetteer | 3 | 98,949 | 6.875 |
| Census boundaries | 4 | 69,398 | 196.375 |
| All data tables | 99 | 1,708,037 | 827.64 |

The file is 828.5977 MiB with its two metadata tables and the schema (212,121 pages of 4,096 bytes).

The ZIP-level tables hold 39,522 distinct 5-digit keys: 33,971 in the ACS, 38,977 in the IRS data and 34,432 in the Gazetteer.

| Found in | Keys |
|---|---:|
| all three | 33,601 |
| ACS and Gazetteer only | 370 |
| IRS and Gazetteer only | 286 |
| IRS only | 5,090 |
| Gazetteer only | 175 |

## 2. Five rates against official Census values, nine snapshots

1,157,030 of 1,157,030 estimates are within 0.05 percentage points (the published values are rounded to 0.1). *Ratio* is our margin of error divided by the Census Bureau's own; *p95 gap* is the 95th percentile of the absolute difference between the two margins, in percentage points.

| Snapshot | Rate | Places | Within 0.05 | Median ratio | p95 gap | Ratio < 0.8 | Ratio > 1.25 |
|---|---:|---:|---:|---:|---:|---:|---:|
| 2024 Bulk State | `bachelors+` | 52 | 52 | 0.967 | 0.13 | 17.31% | 5.77% |
| 2024 Bulk State | `high_school+` | 52 | 52 | 1.000 | 0.05 | 7.69% | 17.31% |
| 2024 Bulk State | `unemployed` | 52 | 52 | 1.000 | 0.05 | 11.54% | 13.46% |
| 2024 Bulk State | `percent_renters_here` | 52 | 52 | 0.914 | 0.07 | 11.54% | 0.0% |
| 2024 Bulk State | `income_below_poverty_level` | 52 | 52 | 1.000 | 0.05 | 9.62% | 11.54% |
| 2024 Bulk County | `bachelors+` | 3,222 | 3,222 | 1.029 | 0.54 | 0.31% | 3.57% |
| 2024 Bulk County | `high_school+` | 3,222 | 3,222 | 1.050 | 0.66 | 0.4% | 6.77% |
| 2024 Bulk County | `unemployed` | 3,222 | 3,222 | 1.000 | 0.12 | 0.81% | 0.03% |
| 2024 Bulk County | `percent_renters_here` | 3,222 | 3,222 | 1.035 | 0.49 | 0.03% | 0.43% |
| 2024 Bulk County | `income_below_poverty_level` | 3,222 | 3,222 | 1.000 | 0.06 | 0.09% | 0.0% |
| 2024 Bulk Place | `bachelors+` | 31,797 | 31,797 | 1.019 | 18.98 | 15.33% | 20.74% |
| 2024 Bulk Place | `high_school+` | 31,797 | 31,797 | 1.053 | 18.26 | 12.46% | 23.06% |
| 2024 Bulk Place | `unemployed` | 31,481 | 31,481 | 0.981 | 19.36 | 20.9% | 2.79% |
| 2024 Bulk Place | `percent_renters_here` | 31,711 | 31,711 | 1.011 | 17.71 | 12.03% | 6.58% |
| 2024 Bulk Place | `income_below_poverty_level` | 31,778 | 31,778 | 0.987 | 14.9 | 15.22% | 3.37% |
| 2024 Bulk ZCTA | `bachelors+` | 33,100 | 33,100 | 0.979 | 13.41 | 14.61% | 11.27% |
| 2024 Bulk ZCTA | `high_school+` | 33,100 | 33,100 | 1.019 | 14.06 | 9.85% | 12.93% |
| 2024 Bulk ZCTA | `unemployed` | 32,807 | 32,807 | 0.988 | 16.87 | 14.81% | 1.43% |
| 2024 Bulk ZCTA | `percent_renters_here` | 32,819 | 32,819 | 1.012 | 14.48 | 8.45% | 4.04% |
| 2024 Bulk ZCTA | `income_below_poverty_level` | 32,878 | 32,878 | 0.985 | 10.21 | 10.16% | 1.74% |
| 2021 Bulk ZCTA | `bachelors+` | 33,131 | 33,131 | 0.978 | 12.37 | 14.03% | 10.51% |
| 2021 Bulk ZCTA | `high_school+` | 33,131 | 33,131 | 1.011 | 13.1 | 10.1% | 11.91% |
| 2021 Bulk ZCTA | `unemployed` | 32,870 | 32,870 | 0.989 | 16.0 | 13.79% | 1.41% |
| 2021 Bulk ZCTA | `percent_renters_here` | 32,812 | 32,812 | 1.010 | 12.78 | 8.42% | 3.95% |
| 2021 Bulk ZCTA | `income_below_poverty_level` | 32,872 | 32,872 | 0.989 | 9.65 | 9.48% | 1.79% |
| 2020 API ZCTA | `bachelors+` | 32,713 | 32,713 | 0.979 | 10.86 | 13.72% | 10.21% |
| 2020 API ZCTA | `high_school+` | 32,713 | 32,713 | 1.006 | 11.11 | 10.16% | 11.3% |
| 2020 API ZCTA | `unemployed` | 32,508 | 32,508 | 0.990 | 14.86 | 13.22% | 1.26% |
| 2020 API ZCTA | `percent_renters_here` | 32,491 | 32,491 | 1.010 | 11.24 | 8.27% | 4.53% |
| 2020 API ZCTA | `income_below_poverty_level` | 32,540 | 32,540 | 0.989 | 8.28 | 8.9% | 1.67% |
| 2019 API ZCTA | `bachelors+` | 32,737 | 32,737 | 0.988 | 9.34 | 9.34% | 9.34% |
| 2019 API ZCTA | `high_school+` | 32,737 | 32,737 | 1.021 | 9.9 | 7.95% | 11.41% |
| 2019 API ZCTA | `unemployed` | 32,553 | 32,553 | 0.993 | 13.98 | 12.08% | 1.1% |
| 2019 API ZCTA | `percent_renters_here` | 32,519 | 32,519 | 1.026 | 8.7 | 5.5% | 2.43% |
| 2019 API ZCTA | `income_below_poverty_level` | 32,566 | 32,566 | 0.998 | 7.44 | 7.34% | 1.48% |
| 2015 API ZCTA | `bachelors+` | 32,779 | 32,779 | 0.990 | 8.72 | 8.57% | 9.24% |
| 2015 API ZCTA | `high_school+` | 32,779 | 32,779 | 1.014 | 8.7 | 7.78% | 10.5% |
| 2015 API ZCTA | `unemployed` | 32,597 | 32,597 | 1.000 | 10.91 | 8.62% | 1.28% |
| 2015 API ZCTA | `percent_renters_here` | 32,549 | 32,549 | 1.028 | 7.1 | 4.55% | 2.5% |
| 2015 API ZCTA | `income_below_poverty_level` | 32,601 | 32,601 | 1.001 | 6.47 | 6.45% | 1.73% |
| 2012 API ZCTA | `bachelors+` | 32,746 | 32,746 | 0.989 | 9.18 | 8.03% | 8.66% |
| 2012 API ZCTA | `high_school+` | 32,746 | 32,746 | 1.010 | 9.32 | 8.38% | 9.54% |
| 2012 API ZCTA | `unemployed` | 32,577 | 32,577 | 1.000 | 12.43 | 9.1% | 1.31% |
| 2012 API ZCTA | `percent_renters_here` | 32,531 | 32,531 | 1.028 | 8.44 | 4.95% | 2.43% |
| 2012 API ZCTA | `income_below_poverty_level` | 32,594 | 32,594 | 1.000 | 7.37 | 7.24% | 1.57% |

## 3. Which formula gives the right margin of error

| 2024 level | Formula | Places | Median ratio | p95 gap |
|---|---:|---:|---:|---:|
| State | sum of graduate cells | 52 | 3.163 | 0.76 |
| State | sum of graduate cells, pruned | 52 | 3.163 | 0.76 |
| State | complement | 52 | 1.016 | 0.05 |
| State | complement, pruned (ours) | 52 | 1.016 | 0.05 |
| State | bachelors+, unpruned | 52 | 0.97 | 0.13 |
| State | bachelors+, pruned (ours) | 52 | 0.97 | 0.13 |
| County | sum of graduate cells | 3,222 | 2.764 | 5.73 |
| County | sum of graduate cells, pruned | 3,222 | 2.764 | 5.73 |
| County | complement | 3,222 | 1.074 | 0.96 |
| County | complement, pruned (ours) | 3,222 | 1.049 | 0.66 |
| County | bachelors+, unpruned | 3,222 | 1.029 | 0.55 |
| County | bachelors+, pruned (ours) | 3,222 | 1.029 | 0.54 |
| Place | sum of graduate cells | 31,797 | 2.902 | 73.97 |
| Place | sum of graduate cells, pruned | 31,797 | 2.891 | 68.79 |
| Place | complement | 31,797 | 1.408 | 78.49 |
| Place | complement, pruned (ours) | 31,797 | 1.053 | 18.26 |
| Place | bachelors+, unpruned | 31,797 | 1.047 | 28.41 |
| Place | bachelors+, pruned (ours) | 31,797 | 1.02 | 18.98 |
| ZCTA | sum of graduate cells | 33,100 | 2.402 | 59.96 |
| ZCTA | sum of graduate cells, pruned | 33,100 | 2.392 | 57.5 |
| ZCTA | complement | 33,100 | 1.16 | 42.49 |
| ZCTA | complement, pruned (ours) | 33,100 | 1.019 | 14.06 |
| ZCTA | bachelors+, unpruned | 33,100 | 0.992 | 15.06 |
| ZCTA | bachelors+, pruned (ours) | 33,100 | 0.979 | 13.41 |

Median `high_school+` ratio over all ZCTAs, by ACS year:

| ACS year | ZCTAs | Sum of graduate cells | Complement, pruned (ours) |
|---|---:|---:|---:|
| 2012 | 32,746 | 1.803 | 1.01 |
| 2015 | 32,779 | 1.896 | 1.014 |
| 2019 | 32,737 | 2.044 | 1.021 |
| 2020 | 32,713 | 2.189 | 1.006 |
| 2021 | 33,131 | 2.23 | 1.011 |
| 2024 | 33,100 | 2.4 | 1.019 |

## 4. Margin-of-error accuracy by population, 2024 ZCTAs

| Residents | Rate | ZCTAs | 5th pct. ratio | Median ratio | p95 gap | Gap > 10 points | Ratio outside 0.8–1.25 |
|---|---:|---:|---:|---:|---:|---:|---:|
| under 1,000 | `bachelors+` | 10,160 | 0.442 | 1.035 | 24.41 | 2,027 | 46.3% |
| under 1,000 | `high_school+` | 10,160 | 0.384 | 1.107 | 20.89 | 2,194 | 55.8% |
| under 1,000 | `unemployed` | 9,880 | 0.36 | 0.88 | 20.8 | 3,221 | 46.5% |
| under 1,000 | `percent_renters_here` | 10,016 | 0.391 | 0.968 | 22.24 | 2,066 | 28.7% |
| under 1,000 | `income_below_poverty_level` | 10,059 | 0.365 | 0.92 | 19.76 | 1,595 | 33.3% |
| 1,000–9,999 | `bachelors+` | 13,065 | 0.679 | 0.955 | 3.41 | 120 | 19.1% |
| 1,000–9,999 | `high_school+` | 13,065 | 0.775 | 1.01 | 2.0 | 101 | 11.5% |
| 1,000–9,999 | `unemployed` | 13,052 | 0.76 | 0.992 | 2.01 | 48 | 5.5% |
| 1,000–9,999 | `percent_renters_here` | 12,930 | 0.844 | 1.013 | 2.34 | 109 | 5.7% |
| 1,000–9,999 | `income_below_poverty_level` | 12,946 | 0.826 | 0.987 | 1.75 | 70 | 4.2% |
| 10,000–49,999 | `bachelors+` | 8,824 | 0.757 | 0.982 | 1.32 | 5 | 14.2% |
| 10,000–49,999 | `high_school+` | 8,824 | 0.842 | 1.0 | 0.55 | 1 | 3.6% |
| 10,000–49,999 | `unemployed` | 8,824 | 0.936 | 1.005 | 0.2 | 0 | 0.0% |
| 10,000–49,999 | `percent_renters_here` | 8,822 | 0.891 | 1.033 | 0.97 | 5 | 5.0% |
| 10,000–49,999 | `income_below_poverty_level` | 8,822 | 0.928 | 1.0 | 0.39 | 1 | 0.3% |
| 50,000+ | `bachelors+` | 1,051 | 0.757 | 0.978 | 0.7 | 0 | 10.3% |
| 50,000+ | `high_school+` | 1,051 | 0.83 | 0.994 | 0.41 | 0 | 4.9% |
| 50,000+ | `unemployed` | 1,051 | 0.94 | 1.009 | 0.12 | 0 | 0.0% |
| 50,000+ | `percent_renters_here` | 1,051 | 0.9 | 1.033 | 0.64 | 0 | 5.5% |
| 50,000+ | `income_below_poverty_level` | 1,051 | 0.935 | 1.0 | 0.23 | 0 | 0.0% |

## 5. Derived metrics the Census Bureau also publishes, 2024 states

18 of 18 match in every state.

| Metric | Census row | States | Matching | Median ratio |
|---|---:|---:|---:|---:|
| `bachelors+` | `DP02_0068PE` | 51 | 51 | 0.967 |
| `divorced` | `S1201_C04_016E` | 52 | 52 | 0.9 |
| `graduate+` | `DP02_0066PE` | 51 | 51 | 1.0 |
| `high_school+` | `DP02_0067PE` | 51 | 51 | 1.0 |
| `income_below_poverty_level` | `S1701_C03_001E` | 52 | 52 | 1.0 |
| `never_married` | `S1201_C06_016E` | 52 | 52 | 0.85 |
| `now_married` | `S1201_C02_016E` | 52 | 52 | 0.8 |
| `pct_english_speaking` | `DP02_0113PE` | 51 | 51 | 1.0 |
| `pct_student_private_9_12_here` | `S1401_C06_007E` | 52 | 52 | 0.954 |
| `pct_student_undergrad_here` | `S1401_C06_008E` | 52 | 52 | 0.971 |
| `pct_unmarried_households` | `DP02_0004PE` | 51 | 51 | 1.0 |
| `percent_renters_here` | `DP04_0047PE` | 52 | 52 | 0.914 |
| `separated` | `S1201_C05_016E` | 52 | 52 | 0.6 |
| `student_private_9_12_here` | `S1401_C05_007E` | 52 | 52 | 0.962 |
| `student_undergrad_here` | `S1401_C05_008E` | 52 | 52 | 1.002 |
| `unemployed` | `DP03_0009PE` | 52 | 52 | 1.0 |
| `widowed` | `S1201_C03_016E` | 52 | 52 | 0.8 |
| `work_commute` | `DP03_0025E` | 52 | 52 | 1.483 |

## 6. Export speed and memory

Medians with the full range. These runs used the production server (Azure Standard_B2s, 2 vCPU, 3.9 GB of memory) and its database, which holds the released tables among others. The file cache was not cleared, so the first run of a range is often the slowest.

| Export | Rows | MB | Runs | First row (ms) | Total (s) | Peak memory (MiB) |
|---|---:|---:|---:|---:|---:|---:|
| merge join: 15201–15295 | 50 | 0.52 | 5 | 76.7 (75.1–419.1) | 0.148 (0.146–0.636) | 105.1 |
| merge join: 01001–02791 | 668 | 5.95 | 5 | 75.9 (74.0–242.3) | 1.009 (0.997–1.729) | 105.0 |
| merge join: 90001–96162 | 2,454 | 19.93 | 5 | 76.6 (75.9–262.0) | 3.235 (3.228–4.191) | 105.2 |
| merge join: all ZIP codes | 39,522 | 337.32 | 3 | 76.4 (75.7–80.0) | 55.554 (55.389–89.912) | 105.0 |
| merge join: 4 × 90001–96162 at once | 9,816 | 79.72 | 3 | 721.3 (693.9–724.5) | 25.53 (25.224–25.605) | 152.4 |
| batched SQL: 01001–02791 | 668 | 5.95 | 3 | 208.4 (208.4–209.1) | 1.149 (1.149–1.161) | 117.3 |
| batched SQL: 90001–96162 | 2,454 | 19.93 | 3 | 228.5 (223.7–234.5) | 3.674 (3.671–3.681) | 116.7 |
| batched SQL: all ZIP codes | 39,522 | 337.32 | 3 | 1,205.1 (1,193.6–1,246.8) | 62.952 (62.386–63.085) | 124.1 |
| in-memory dict: 01001–02791 | 668 | 5.95 | 3 | 1,058.4 (1,043.1–1,092.3) | 1.058 (1.043–1.092) | 147.1 |
| in-memory dict: 90001–96162 | 2,454 | 19.93 | 3 | 3,318.3 (3,313.7–3,328.5) | 3.318 (3.314–3.329) | 271.0 |
| city export: all cities | 32,566 | 206.12 | 3 | 473.2 (175.0–486.6) | 33.256 (32.796–33.832) | 117.4 |
| in-memory dict: all ZIP codes | 39,522 | — | 1 | — | killed: out of memory | — |

Requests to the site while one full export runs in the same process (15 each; median / slowest, ms):

| Request | Idle | During an export |
|---|---:|---:|
| `map_state` | 18.0 / 44.7 | 13.9 / 340.5 |
| `map_county` | 17.6 / 31.6 | 19.8 / 83.0 |
| `shapes_city_bbox` | 9.5 / 10.3 | 11.3 / 49.0 |
| `profile_pgh` | 52.8 / 63.8 | 80.4 / 842.4 |
| `sample_zip_csv` | 154.2 / 203.9 | 354.3 / 390.7 |

## 7. Exported rows against the tables they come from

9 of 9 unusual cases match on every value.

| Case | Key | Values compared | Differences |
|---|---:|---:|---:|
| both ends of a range are included | 01001–01005 | 11,610 | 0 |
| Gazetteer and IRS disagree on the state | 03579 | 2,322 | 0 |
| Puerto Rico (ACS but no IRS) | 00601 | 2,322 | 0 |
| IRS only | 00501 | 2,322 | 0 |
| Gazetteer only | 00604 | 2,322 | 0 |
| ZCTA retired after 2010 | 00936 | 2,322 | 0 |
| city no longer in the 2024 boundaries | 0205200 | 1,792 | 0 |
| Nashua, NH | 3350260 | 1,792 | 0 |
| Pittsburgh, PA | 4261000 | 1,792 | 0 |
