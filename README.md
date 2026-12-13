# US Demographic Portal (`kripon.com/us`) — Open-Source Federal Dissemination Artifact

Companion MIT-licensed code, declarative formula specification, validation suite, and frozen federal SQLite snapshot for:

> **Range-Based Small-Area Demographic Dissemination: Engineering a Multi-Year American Community Survey CSV Export and Exploration Portal**  
> Kuheli Sai (Miami University) and Diptesh Majumdar (Microsoft)

## Live Portal & Versioned Frozen Federal Snapshot (`v2026.12.13-r2`)

- **Live Web Portal (no login):** <https://kripon.com/us>
- **Schema, MOE-Method & Comparability API (no login):** `GET https://kripon.com/us/api/sources`
- **Bounded Streaming CSV Samples (no login):**
  - Pittsburgh ZIPs (`15201`–`15295`, 50 rows × 2,325 cols): `GET https://kripon.com/us/api/export/sources/sample`
  - PA Federal Cities (≥50k pop, 10 rows × 1,799 cols): `GET https://kripon.com/us/api/export/cities/sample`
- **Immutable Versioned Federal SQLite Snapshot (`v2026.12.13-r2`, 101 pure federal tables — 99 primary-source data tables + `source_imports` + `source_columns`; excludes all legacy scraped and municipal 311 data):**
  - **GitHub Release (primary permanent deposit):** <https://github.com/dipteshmaj/us-acs-portal/releases/tag/v2026.12.13-r2> (`us_federal_20261213_r2.db.gz`, 276.9 MiB gzipped, SHA-256 `c056d6dbab84d628a3ee5be5482dabd8410c049f1ba211d2e33fa7487f00f1f1`; uncompressed `us_federal_20261213_r2.db`, 828.6 MiB, SHA-256 `5a011f92da374906f22e1122aec6336f98070dff49ddf5113897d9f725c3c616`)
  - **Live Versioned HTTPS Mirror (`Cache-Control: immutable`):**
    - `https://kripon.com/us/api/snapshot/v2026.12.13-r2/us_federal_20261213_r2.db.gz`
    - `https://kripon.com/us/api/snapshot/v2026.12.13-r2/federal_manifest.json`

## Repository Layout

- `backend/app/sources/` — Dual-path ACS 5-year ingestion (`acs.py`), declarative formulas (`acs_metrics.json`, `acs_published.json`), IRS SOI 5-era harmonization (`irs.py`), Gazetteer (`census_geo.py`), Cartographic Boundaries (`census_shapes.py`), SQLite warehouse manager (`store.py`), and click-through provenance links (`links.py`).
- `backend/app/routers/sources.py` — Single-transaction constant-memory $k$-way merge-join ZIP CSV streamer (2,325 columns), federal City CSV streamer (1,799 columns), public sample endpoints, and versioned snapshot routes.
- `verification/sample_us_data.db` — 2.56 MiB runnable mini-fixture (101 tables: 11 union ZIP keys, 3 union Place keys, 8 states, 6 counties; SHA-256 `d46057ee2d49171bec8e3068093e6cfc6f748105925790044bc659ae992a5539`).
- `verification/federal_manifest.json` — Exhaustive canonical ordered SHA-256 digests for all 101 federal tables, upstream Census/IRS URLs, import timestamps, and sample fixture inventory.
- `verification/*.json` — Full validation, backfill, and fresh-subprocess benchmark logs (`sigir_r2_audit.json`, `sigir_r3_audit.json`, `sigir_r3_bench.json`, `backfill_15_multicell.json`).
- `scripts/` — Reproducible validation, audit, benchmark, and snapshot-building scripts.
- `tests/` — Unit tests plus end-to-end replay test against `sample_us_data.db`.

## Quick Local Verification

```bash
pip install -r requirements.txt
PYTHONPATH=backend pytest -q tests
```

## Licensing

- Source code, declarative specifications, and scripts: **MIT License**.
- Underlying U.S. Census Bureau and IRS SOI data in `us_federal_20261213_r2.db.gz` and `sample_us_data.db`: **U.S. federal public-domain works** (17 U.S.C. §105). This product uses the Census Bureau Data API but is not endorsed or certified by the Census Bureau.
