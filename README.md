# US Demographic Portal (`kripon.com/us`) — Federal Ingestion, MOE & Streaming Export Pipeline

Open-source federal ingestion, declarative metric evaluation, 90% MOE propagation, constant-memory streaming CSV exporter, validation suite, and versioned federal SQLite snapshot for:

> **Range-Based Small-Area Demographic Dissemination: A Multi-Year American Community Survey Dataset and Streaming CSV Engine for ZIP Codes and Cities**  
> Diptesh Majumdar (Microsoft) and Kuheli Sai (Miami University, Corresponding Author)

*(This repository has the complete federal pipeline: ingestion, formulas, CSV export, tests, checks and data files. The site's web frontend is in a separate private repository.)*

## Live Portal & Versioned Frozen Federal Snapshot (`v2026.12.13-r2`)

- **Live Web Portal (no login):** <https://kripon.com/us>
- **Schema, MOE-Method & Comparability API (no login):** `GET https://kripon.com/us/api/sources`
- **Bounded Streaming CSV Samples (no login):**
  - Pittsburgh ZIPs (`15201`–`15295`, 50 rows × 2,325 cols): `GET https://kripon.com/us/api/export/sources/sample`
  - PA Federal Cities (≥50k pop, 10 rows × 1,799 cols): `GET https://kripon.com/us/api/export/cities/sample`
- **Versioned Federal SQLite Snapshot (`v2026.12.13-r2`, 101 pure federal tables — 99 primary-source data tables + `source_imports` + `source_columns`):**
  - **Tagged GitHub Release:** <https://github.com/dipteshmaj/us-acs-portal/releases/tag/v2026.12.13-r2> (`us_federal_20261213_r2.db.gz`, 276.87 MiB gzipped, SHA-256 `c056d6dbab84d628a3ee5be5482dabd8410c049f1ba211d2e33fa7487f00f1f1`; uncompressed `us_federal_20261213_r2.db`, 828.60 MiB, SHA-256 `5a011f92da374906f22e1122aec6336f98070dff49ddf5113897d9f725c3c616`)
  - **Versioned HTTPS Mirror (`Cache-Control: immutable`, never overwritten by future annual imports):**
    - `https://kripon.com/us/api/snapshot/v2026.12.13-r2/us_federal_20261213_r2.db.gz`
    - `https://kripon.com/us/api/snapshot/v2026.12.13-r2/federal_manifest.json`

## Repository Layout

- `backend/app/sources/` — Complete federal pipeline: dual-path ACS 5-year ingestion (`acs.py`), declarative formulas (`acs_metrics.json`, `acs_published.json`), IRS SOI 5-era harmonization (`irs.py`), Gazetteer (`census_geo.py`), Cartographic Boundaries (`census_shapes.py`), SQLite warehouse manager (`store.py`), importer (`importer.py`), and click-through provenance links (`links.py`).
- `backend/app/routers/sources.py` — Single-transaction constant-memory $k$-way merge-join ZIP CSV streamer (`/api/export/sources`, 2,325 columns), federal City CSV streamer (`/api/export/cities`, 1,799 federal columns), public sample endpoints, and versioned snapshot routes.
- `verification/sample_us_data.db` — 2.56 MiB runnable mini-fixture (101 tables: 11 union ZIP keys, 3 union Place keys, 8 states, 6 counties; SHA-256 `d46057ee2d49171bec8e3068093e6cfc6f748105925790044bc659ae992a5539`).
- `verification/federal_manifest.json` — Exhaustive canonical ordered SHA-256 digests for all 101 federal tables, upstream Census/IRS URLs, import timestamps, and sample fixture inventory.
- `docs/validation_tables.md` — The full tables behind the paper's summary figures: database inventory, all 45 validation cells, formula comparison, accuracy by population, and every benchmark with its range.
- `verification/*.json` — The logs those tables are made from:

  | Log | Written by | What it records |
  |-----|-----------|-----------------|
  | `sigir_r2_audit.json` | `audit_acs_sigir.py` | 35 ZCTA pass-through metrics, five rates in nine snapshots, formula comparison, IRS checks |
  | `sigir_r3_audit.json` | `audit_r3_and_snapshot.py` | 3 state pass-through metrics, accuracy by population |
  | `state_counterparts_2024.json` | `audit_state_counterparts.py` | The 18 derived metrics the Census Bureau also publishes, in every state |
  | `hs_moe_trend.json` | `hs_moe_trend.py` | `high_school+` margins of error by ACS year |
  | `verify_acs_r3.json` | `verify_acs_r3.py` | ZIP code overlap between sources, city/ZIP overlap, nine unusual CSV rows |
  | `snapshot_replay_verify.json` | `verify_snapshot_replay.py` | Database size by dataset, four full CSV exports |
  | `sigir_r3_bench.json` | `bench_sigir_r2.py` | Export speed and memory |
  | `backfill_15_multicell.json` | (one-time update) | Zero-cell pruning applied to 15 metrics |

  The accuracy checks and CSV exports ran on the released database (December 30, 2026). The speed and memory tests and the one-time update ran on the production server (December 13, 2026). Entries about internal tables that aren't part of this release were removed from the speed log and the manifest.
- `scripts/` — The scripts that write those logs. Most need the released database (`US_DB=us_federal_20261213_r2.db`), and those that query the Census Bureau need a free `CENSUS_API_KEY`.
- `tests/` — 25 federal ingestion/formula/MOE/export unit tests (`test_sources.py`) plus an end-to-end test on the sample database (`test_snapshot_replay.py`).

## Quick Local Verification

```bash
pip install -r requirements.txt
PYTHONPATH=backend pytest -q tests
```

## Licensing & Attribution

- **Source code, declarative formula JSONs, verification scripts, JSON logs, `federal_manifest.json`, and `SHA256SUMS.txt`:** **MIT License** (see `LICENSE`).
- **Underlying U.S. Census Bureau and IRS SOI source records** inside `us_federal_20261213_r2.db.gz` and `sample_us_data.db`: **U.S. federal public-domain works** (17 U.S.C. §105). This product uses the Census Bureau Data API but is not endorsed or certified by the Census Bureau.
- **Author-generated database artifacts** (SQLite compilation, metadata tables `source_imports`/`source_columns`, derived metrics and approximate MOEs, harmonized IRS averages, and simplified Cartographic Boundary geometries): dedicated to the public domain under **CC0 1.0 Universal** (<https://creativecommons.org/publicdomain/zero/1.0/>) to remove any database-rights or compilation ambiguity.
