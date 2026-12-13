"""Round 3 SIGIR audit, post-backfill stratification, and frozen federal snapshot builder.

Runs on kripon-vm against the live post-backfill production database
(/data/us/backend/data/us_data.db) and companion us_311.db to:
  1. Audit all 3 state-only pass-through metrics (completing 38/38 pass-throughs).
  2. Compute exact pre-fix (unpruned graduate) high_school+ median MOE ratios
     for the four remaining ZCTA transition slices (2012, 2015, 2020, 2021).
  3. Recompute population-stratified 2024 ZCTA MOE diagnostics post-backfill
     with P5, median, P95, p95|Delta|, >10 pp exceedance counts, and out-of-band %.
  4. Diagnose 2024 State out-of-band [0.8, 1.25] rounding sensitivity.
  5. Verify exact factual details (2021 all-NULL cols, 14+2 state edge-key
     disjointness, IRS 2006/2008 supporting medians, 311 restricted counts,
     city-data 68-column overlap vs 8 misparsed cols, and 72-metric domain sums).
  6. Build the frozen federal-only SQLite snapshot (excluding legacy zip_data),
     compute exhaustive per-table SHA-256 digests + deterministic gzip archive,
     rebuild the post-backfill runnable mini-fixture sample_us_data.db with
     generated inventory, and write federal_manifest.json.
"""

import gzip
import hashlib
import json
import math
from pathlib import Path
import shutil
import sqlite3
import statistics
import sys
import time

import httpx
import yaml

sys.path.insert(0, "/data/us/backend")
from app.sources import catalog  # pylint: disable=wrong-import-position
from app.sources.three11 import queries as t311  # pylint: disable=wrong-import-position

DB_PATH = Path("/data/us/backend/data/us_data.db")
DB311_PATH = Path("/data/us/backend/data/us_311.db")
SNAP_DIR = Path("/data/us/backend/data/snapshots")
CFG_PATH = Path("/data/us/backend/config.yaml")

SAMPLE_ZIPS = [
    "00501", "00601", "00604", "00936", "01001", "01002", "01003", "01005",
    "03579", "15213", "90210",
]
SAMPLE_PLACES = ["0205200", "3350260", "4261000"]
SAMPLE_STATES = ["02", "06", "23", "25", "33", "36", "42", "72"]
SAMPLE_COUNTIES = ["02020", "06037", "25013", "33011", "42003", "72001"]

HS_GRAD_VARS = [f"B15003_{i:03d}" for i in range(17, 26)]


def _http_json(client: httpx.Client, url: str, params: dict):
    for attempt in range(4):
        resp = client.get(url, params=params)
        if resp.status_code >= 500 and attempt < 3:
            time.sleep(2 * (attempt + 1))
            continue
        resp.raise_for_status()
        return resp.json()
    raise RuntimeError(f"Failed GET {url}")


def _pfloat(val):
    if val is None:
        return None
    s = str(val).strip()
    if s in ("", "null", "None"):
        return None
    v = float(s)
    if v <= -100000000 or v in (-222222222, -333333333, -555555555, -888888888):
        return 0.0 if v == -555555555 else None
    return v


def _quantile(sorted_vals: list, q: float) -> float:
    if not sorted_vals:
        return math.nan
    idx = q * (len(sorted_vals) - 1)
    lo = int(math.floor(idx))
    hi = min(lo + 1, len(sorted_vals) - 1)
    frac = idx - lo
    return sorted_vals[lo] * (1.0 - frac) + sorted_vals[hi] * frac


def audit_state_passthrough_3(conn: sqlite3.Connection, client: httpx.Client, api_key: str) -> dict:
    """Verify all 3 state-only kind='value' metrics against 2024 Detailed API."""
    metrics = catalog.acs_metrics()
    state_vals = {
        k: m for k, m in metrics.items()
        if m.get("kind") == "value" and m.get("geo") == "state"
    }
    wanted = sorted({m["num"][0] for m in state_vals.values()})
    get_str = ",".join(f"{v}E,{v}M" for v in wanted)
    data = _http_json(
        client,
        "https://api.census.gov/data/2024/acs/acs5",
        {"get": get_str, "for": "state:*", "key": api_key},
    )
    hdr = data[0]
    api_by_st = {r[hdr.index("state")]: dict(zip(hdr, r)) for r in data[1:]}
    out = {"metrics": sorted(state_vals), "est_ok": 0, "est_null": 0, "est_mis": 0,
           "moe_ok": 0, "moe_null": 0, "moe_mis": 0, "per_metric": {}}
    for name, m in sorted(state_vals.items()):
        var = m["num"][0]
        cur = conn.execute(
            f'SELECT state_fips, "{name}", "{name}_moe" FROM acs5_state_2024'
        ).fetchall()
        m_res = {"est_ok": 0, "est_null": 0, "est_mis": 0,
                 "moe_ok": 0, "moe_null": 0, "moe_mis": 0}
        for st, db_e, db_m in cur:
            row = api_by_st[st]
            off_e = _pfloat(row.get(f"{var}E"))
            off_m = _pfloat(row.get(f"{var}M"))
            if db_e is None and off_e is None:
                m_res["est_null"] += 1
            elif db_e is not None and off_e is not None and abs(float(db_e) - off_e) <= 1e-6:
                m_res["est_ok"] += 1
            else:
                m_res["est_mis"] += 1
            if db_m is None and off_m is None:
                m_res["moe_null"] += 1
            elif db_m is not None and off_m is not None and abs(float(db_m) - off_m) <= 1e-6:
                m_res["moe_ok"] += 1
            else:
                m_res["moe_mis"] += 1
        for k in ("est_ok", "est_null", "est_mis", "moe_ok", "moe_null", "moe_mis"):
            out[k] += m_res[k]
        out["per_metric"][name] = m_res
    return out


def _fetch_s1501_hs_zcta(client: httpx.Client, year: int, api_key: str) -> dict:
    """Return {zcta: (est, moe)} for official S1501 high_school+."""
    # S1501 variable codes shifted between 2012-2014 and 2015+.
    var = "S1501_C02_014" if year >= 2015 else "S1501_C01_014"
    params = {"get": f"{var}E,{var}M", "for": "zip code tabulation area:*", "key": api_key}
    if year <= 2019:
        params["in"] = "state:*"
    data = _http_json(client, f"https://api.census.gov/data/{year}/acs/acs5/subject", params)
    hdr = data[0]
    iz = hdr.index("zip code tabulation area")
    ie, im = hdr.index(f"{var}E"), hdr.index(f"{var}M")
    out = {}
    for r in data[1:]:
        out[r[iz]] = (_pfloat(r[ie]), _pfloat(r[im]))
    return out


def _fetch_b15003_zcta(client: httpx.Client, year: int, api_key: str) -> dict:
    """Return {zcta: {var: (est, moe)}} for B15003_001 + graduate cells 017..025."""
    wanted = ["B15003_001"] + HS_GRAD_VARS
    get_str = ",".join(f"{v}E,{v}M" for v in wanted)
    params = {"get": get_str, "for": "zip code tabulation area:*", "key": api_key}
    if year <= 2019:
        params["in"] = "state:*"
    data = _http_json(client, f"https://api.census.gov/data/{year}/acs/acs5", params)
    hdr = data[0]
    iz = hdr.index("zip code tabulation area")
    out = {}
    for r in data[1:]:
        rec = {}
        for v in wanted:
            rec[v] = (_pfloat(r[hdr.index(f"{v}E")]), _pfloat(r[hdr.index(f"{v}M")]))
        out[r[iz]] = rec
    return out


def compute_missing_prefix_hs(conn: sqlite3.Connection, client: httpx.Client,
                              api_key: str) -> dict:
    """Compute pre-fix (unpruned grad sum) and post-fix high_school+ ratios for 2012/2015/2020/2021."""
    results = {}
    for year in (2012, 2015, 2020, 2021):
        s1501 = _fetch_s1501_hs_zcta(client, year, api_key)
        b15 = _fetch_b15003_zcta(client, year, api_key)
        db_map = dict(conn.execute(
            f'SELECT zip_code, "high_school+_moe" FROM "acs5_{year}"'
        ).fetchall())
        pre_ratios = []
        post_ratios = []
        for zcta, (off_e, off_m) in s1501.items():
            if off_e is None or off_m is None or off_m <= 0:
                continue
            rec = b15.get(zcta)
            if not rec:
                continue
            den_e, den_m = rec["B15003_001"]
            if den_e is None or den_e <= 0 or den_m is None:
                continue
            num_e = 0.0
            num_m2 = 0.0
            ok = True
            for v in HS_GRAD_VARS:
                ve, vm = rec[v]
                if ve is None or vm is None:
                    ok = False
                    break
                num_e += ve
                num_m2 += vm ** 2
            if not ok:
                continue
            p = num_e / den_e
            under = num_m2 - (p ** 2) * (den_m ** 2)
            if under < 0:
                under = num_m2 + (p ** 2) * (den_m ** 2)
            pre_moe = round(100.0 * math.sqrt(under) / den_e, 2)
            pre_ratios.append(pre_moe / off_m)
            post_m = db_map.get(zcta)
            if post_m is not None:
                post_ratios.append(float(post_m) / off_m)
        pre_ratios.sort()
        post_ratios.sort()
        results[str(year)] = {
            "n": len(pre_ratios),
            "pre_median_ratio": round(_quantile(pre_ratios, 0.5), 3),
            "post_median_ratio": round(_quantile(post_ratios, 0.5), 3),
        }
    return results


def audit_pop_strat_and_state_oob(conn: sqlite3.Connection, client: httpx.Client,
                                  api_key: str) -> dict:
    """Recompute post-backfill 2024 ZCTA pop-stratified MOE table + 2024 State OOB diagnosis."""
    targets = {
        "unemployed": ("subject", "S2301_C04_001"),
        "income_below_poverty_level": ("subject", "S1701_C03_001"),
        "high_school+": ("subject", "S1501_C02_014"),
        "percent_renters_here": ("profile", "DP04_0047P"),
        "bachelors+": ("subject", "S1501_C02_015"),
    }
    # 1. 2024 ZCTA post-backfill stratified
    db_zcta = {}
    cols = ["zip_code", "population"] + [
        c for m in targets for c in (m, f"{m}_moe")
    ]
    sql = "SELECT " + ", ".join(f'"{c}"' for c in cols) + " FROM acs5_2024"
    for r in conn.execute(sql):
        db_zcta[r[0]] = dict(zip(cols, r))

    bins = [
        ("lt_1k", lambda p: p < 1000),
        ("1k_10k", lambda p: 1000 <= p < 10000),
        ("10k_50k", lambda p: 10000 <= p < 50000),
        ("50k_plus", lambda p: p >= 50000),
    ]
    pop_strat = {}
    for metric, (endpoint, var) in targets.items():
        url = f"https://api.census.gov/data/2024/acs/acs5/{endpoint}"
        data = _http_json(
            client, url,
            {"get": f"{var}E,{var}M", "for": "zip code tabulation area:*", "key": api_key},
        )
        hdr = data[0]
        iz = hdr.index("zip code tabulation area")
        ie, im = hdr.index(f"{var}E"), hdr.index(f"{var}M")
        per_bin = {bname: [] for bname, _ in bins}
        for r in data[1:]:
            z = r[iz]
            off_e, off_m = _pfloat(r[ie]), _pfloat(r[im])
            rec = db_zcta.get(z)
            if not rec or off_e is None or off_m is None or off_m <= 0:
                continue
            db_m = rec.get(f"{metric}_moe")
            pop = rec.get("population")
            if db_m is None or pop is None:
                continue
            pop = float(pop)
            ratio = float(db_m) / off_m
            adiff = abs(float(db_m) - off_m)
            for bname, pred in bins:
                if pred(pop):
                    per_bin[bname].append((ratio, adiff))
                    break
        pop_strat[metric] = {}
        for bname, _ in bins:
            pts = per_bin[bname]
            n = len(pts)
            ratios = sorted(x[0] for x in pts)
            diffs = sorted(x[1] for x in pts)
            lt = sum(1 for x in ratios if x < 0.8)
            gt = sum(1 for x in ratios if x > 1.25)
            gt10 = sum(1 for d in diffs if d > 10.0)
            pop_strat[metric][bname] = {
                "n": n,
                "p5_ratio": round(_quantile(ratios, 0.05), 3),
                "med_ratio": round(_quantile(ratios, 0.50), 3),
                "p95_ratio": round(_quantile(ratios, 0.95), 3),
                "p95_abs_diff": round(_quantile(diffs, 0.95), 2),
                "gt_10pp_n": gt10,
                "gt_10pp_pct": round(100.0 * gt10 / n, 2) if n else 0.0,
                "lt_0_8_pct": round(100.0 * lt / n, 1) if n else 0.0,
                "gt_1_25_pct": round(100.0 * gt / n, 1) if n else 0.0,
                "out_pct": round(100.0 * (lt + gt) / n, 1) if n else 0.0,
            }

    # 2. 2024 State out-of-band diagnosis
    state_oob = {}
    db_state = {}
    st_cols = ["state_fips"] + [f"{m}_moe" for m in targets]
    for r in conn.execute(
        "SELECT " + ", ".join(f'"{c}"' for c in st_cols) + " FROM acs5_state_2024"
    ):
        db_state[r[0]] = dict(zip(st_cols, r))
    for metric, (endpoint, var) in targets.items():
        url = f"https://api.census.gov/data/2024/acs/acs5/{endpoint}"
        data = _http_json(
            client, url,
            {"get": f"{var}E,{var}M", "for": "state:*", "key": api_key},
        )
        hdr = data[0]
        ist, im = hdr.index("state"), hdr.index(f"{var}M")
        oob_rows = []
        for r in data[1:]:
            st = r[ist]
            off_m = _pfloat(r[im])
            db_m = (db_state.get(st) or {}).get(f"{metric}_moe")
            if off_m is None or off_m <= 0 or db_m is None:
                continue
            ratio = float(db_m) / off_m
            if ratio < 0.8 or ratio > 1.25:
                oob_rows.append({
                    "state": st, "off_moe": off_m, "db_moe": float(db_m),
                    "ratio": round(ratio, 3), "abs_diff": round(abs(float(db_m) - off_m), 3),
                })
        state_oob[metric] = {
            "n_oob": len(oob_rows),
            "max_off_moe_among_oob": max((x["off_moe"] for x in oob_rows), default=0.0),
            "n_oob_with_off_moe_le_0_2": sum(1 for x in oob_rows if x["off_moe"] <= 0.2),
            "max_abs_diff_among_oob": max((x["abs_diff"] for x in oob_rows), default=0.0),
            "examples": oob_rows[:5],
        }
    return {"pop_strat_post_backfill": pop_strat, "state_oob_diagnosis": state_oob}


def audit_factual_details(conn: sqlite3.Connection) -> dict:
    """Resolve every remaining Low/Medium factual question from live DBs."""
    out = {}

    # 1. Exact 10 all-NULL cols in acs5_2021 (and 2020)
    for yr in (2020, 2021):
        tbl = f"acs5_{yr}"
        cols = [r[1] for r in conn.execute(f'PRAGMA table_info("{tbl}")') if r[1] != "zip_code"]
        nulls = [c for c in cols if conn.execute(
            f'SELECT 1 FROM "{tbl}" WHERE "{c}" IS NOT NULL LIMIT 1'
        ).fetchone() is None]
        out[f"all_null_{tbl}"] = nulls

    # 2. Disjointness of 14 Gazetteer-vs-IRS state disagreements and 2 IRS state-switch ZIPs
    gaz = {}
    for yr in (2020, 2010, 2000):
        for z, st in conn.execute(f'SELECT zip_code, state_fips FROM "census_geo_{yr}"'):
            if z not in gaz and st:
                gaz[z] = st
    irs_states = {}
    irs_latest = {}
    for yr in range(2023, 2003, -1):
        for z, st in conn.execute(f'SELECT zip_code, state_fips FROM "irs_soi_{yr}"'):
            if st:
                irs_states.setdefault(z, set()).add(st)
                if z not in irs_latest:
                    irs_latest[z] = st
    disagree_14 = sorted(z for z in (set(gaz) & set(irs_latest)) if gaz[z] != irs_latest[z])
    switch_2 = sorted(z for z, sts in irs_states.items() if len(sts) > 1)
    out["state_edge_keys"] = {
        "gaz_vs_irs_disagree": disagree_14,
        "irs_multi_year_switch": switch_2,
        "overlap": sorted(set(disagree_14) & set(switch_2)),
        "union_count": len(set(disagree_14) | set(switch_2)),
    }

    # 3. IRS 2006 suppressed vs non-suppressed & 2007->2008 dropped vs retained medians
    r06 = dict(conn.execute("SELECT zip_code, avg_agi FROM irs_soi_2006").fetchall())
    r07 = {z: (ret, agi) for z, ret, agi in conn.execute(
        "SELECT zip_code, returns, avg_agi FROM irs_soi_2007"
    )}
    r08_zips = {r[0] for r in conn.execute("SELECT zip_code FROM irs_soi_2008")}
    sup06_07 = [r07[z] for z, a in r06.items() if a is None and z in r07]
    num06_07 = [r07[z] for z, a in r06.items() if a is not None and z in r07]
    drop08 = [r07[z] for z in r07 if z not in r08_zips]
    keep08 = [r07[z] for z in r07 if z in r08_zips]
    out["irs_supporting_medians"] = {
        "suppressed_2006_in_2007": {
            "n": len(sup06_07),
            "med_returns_2007": round(statistics.median(x[0] for x in sup06_07 if x[0] is not None), 1),
            "med_avg_agi_2007": round(statistics.median(x[1] for x in sup06_07 if x[1] is not None)),
        },
        "numeric_2006_in_2007": {
            "n": len(num06_07),
            "med_returns_2007": round(statistics.median(x[0] for x in num06_07 if x[0] is not None), 1),
            "med_avg_agi_2007": round(statistics.median(x[1] for x in num06_07 if x[1] is not None)),
        },
        "dropped_in_2008_from_2007": {
            "n": len(drop08),
            "med_returns_2007": round(statistics.median(x[0] for x in drop08 if x[0] is not None), 1),
            "med_avg_agi_2007": round(statistics.median(x[1] for x in drop08 if x[1] is not None)),
        },
        "retained_in_2008_from_2007": {
            "n": len(keep08),
            "med_returns_2007": round(statistics.median(x[0] for x in keep08 if x[0] is not None), 1),
            "med_avg_agi_2007": round(statistics.median(x[1] for x in keep08 if x[1] is not None)),
        },
    }

    # 4. City-data 68 overlapping cols vs 8 misparsed cols
    raw_json = json.loads(
        (Path("/data/us/backend/app/sources/acs_metrics.json")).read_text(encoding="utf-8")
    )
    with_ev = [k for k, m in raw_json["metrics"].items()
               if m.get("status") in ("mapped", "approximate") and (
                   m.get("evidence", {}).get("pearson_r") is not None
                   or m.get("city_data_formula", {}).get("evidence", {}).get("pearson_r") is not None
               )]
    legacy_excluded = [
        "white", "black", "asian", "hispanic", "2+_races",
        "american_indian", "other_race", "income_below_50_pct_poverty_level",
    ]
    out["city_data_68_check"] = {
        "n_with_pearson_r": len(with_ev),
        "misparsed_in_68": [k for k in legacy_excluded if k in with_ev],
        "misparsed_evidence": {
            k: raw_json["metrics"].get(k, {}).get("evidence")
            for k in legacy_excluded
        },
        "misparsed_count": len(legacy_excluded),
    }

    # 5. Exact 311 restricted counts in us_311.db
    c3 = sqlite3.connect(str(DB311_PATH))
    c3.row_factory = sqlite3.Row
    all_srcs = [dict(r) for r in c3.execute("SELECT * FROM sources_311")]
    arch_sids = {r[0] for r in c3.execute(
        "SELECT DISTINCT source_id FROM archives_311 WHERE extract_status = 'ok'"
    )}
    restricted_all = []
    restricted_extracted = []
    nonrestricted_extracted_places = set()
    restricted_extracted_places = set()
    for s in all_srcs:
        sid = s["source_id"]
        attrs = [dict(r) for r in c3.execute(
            "SELECT raw_name FROM schema_fields_311 WHERE source_id = ?", (sid,)
        )]
        is_res = t311.is_redistribution_restricted(s, attrs)
        if is_res:
            restricted_all.append(sid)
            if sid in arch_sids:
                restricted_extracted.append(sid)
                if s.get("place_geoid"):
                    restricted_extracted_places.add(s["place_geoid"])
        elif sid in arch_sids and s.get("place_geoid"):
            nonrestricted_extracted_places.add(s["place_geoid"])
    c3.close()
    out["three11_restricted_counts"] = {
        "restricted_total_sources": len(restricted_all),
        "restricted_extracted_sources": len(restricted_extracted),
        "restricted_extracted_places": len(restricted_extracted_places),
        "nonrestricted_extracted_places": len(nonrestricted_extracted_places),
    }

    # 6. Exact 72-metric domain counts
    metrics = catalog.acs_metrics()
    out["acs_metric_count"] = len(metrics)
    out["acs_metric_names"] = sorted(metrics)
    return out


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _table_digest(conn: sqlite3.Connection, table: str) -> tuple:
    cols = [r[1] for r in conn.execute(f'PRAGMA table_info("{table}")')]
    pk_cols = [r[1] for r in conn.execute(f'PRAGMA table_info("{table}")') if r[5]]
    order_by = ", ".join(f'"{c}"' for c in pk_cols) if pk_cols else "rowid"
    h = hashlib.sha256()
    h.update((json.dumps(cols) + "\n").encode("utf-8"))
    n_rows = 0
    for row in conn.execute(f'SELECT * FROM "{table}" ORDER BY {order_by}'):
        n_rows += 1
        h.update((json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8"))
    return n_rows, len(cols), h.hexdigest()


def build_frozen_snapshot_and_fixture(commit_sha: str) -> dict:
    """Build frozen federal-only DB, deterministic .db.gz, exhaustive manifest, and mini-fixture."""
    SNAP_DIR.mkdir(parents=True, exist_ok=True)
    fed_db = SNAP_DIR / "us_federal_20261213.db"
    fed_gz = SNAP_DIR / "us_federal_20261213.db.gz"
    sample_db = SNAP_DIR / "sample_us_data.db"
    manifest_path = SNAP_DIR / "federal_manifest.json"

    # 1. Clean online backup to federal-only SQLite DB
    if fed_db.exists():
        fed_db.unlink()
    src = sqlite3.connect(str(DB_PATH))
    dst = sqlite3.connect(str(fed_db))
    src.backup(dst)
    src.close()
    dst.execute("DROP TABLE IF EXISTS zip_data")
    dst.execute("DROP TABLE IF EXISTS zip_percentiles")
    dst.execute("DROP TABLE IF EXISTS scraped_columns")
    dst.execute("DROP TABLE IF EXISTS scraper_state")
    dst.commit()
    dst.execute("VACUUM")
    dst.commit()

    tables = [
        r[0] for r in dst.execute(
            "SELECT name FROM sqlite_master WHERE type='table' "
            "AND name NOT LIKE 'sqlite_%' ORDER BY name"
        )
    ]
    imports_meta = {
        r[0]: {
            "dataset": r[1], "year": r[2], "geo": r[3],
            "rows": r[4], "source_url": r[5], "imported_at": r[6],
        }
        for r in dst.execute(
            "SELECT table_name, dataset, year, geo, rows, source_url, imported_at "
            "FROM source_imports"
        )
    }
    table_digests = {}
    for tbl in tables:
        n_rows, n_cols, digest = _table_digest(dst, tbl)
        entry = {"rows": n_rows, "cols": n_cols, "sha256": digest}
        if tbl in imports_meta:
            entry.update(imports_meta[tbl])
        table_digests[tbl] = entry
    dst.close()

    # 2. Deterministic gzip (-n equivalent: mtime=0, filename="")
    with fed_db.open("rb") as f_in, fed_gz.open("wb") as raw_out:
        with gzip.GzipFile(filename="", mode="wb", fileobj=raw_out, compresslevel=9, mtime=0) as gz:
            shutil.copyfileobj(f_in, gz, length=1 << 20)

    # 3. Rebuild post-backfill runnable mini-fixture sample_us_data.db
    if sample_db.exists():
        sample_db.unlink()
    fconn = sqlite3.connect(str(fed_db))
    sconn = sqlite3.connect(str(sample_db))
    for r in fconn.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' "
        "AND name NOT LIKE 'sqlite_%' AND sql IS NOT NULL ORDER BY name"
    ):
        sconn.execute(r[0])
    sconn.commit()
    sconn.execute(f"ATTACH DATABASE '{fed_db}' AS fed")
    for tbl in tables:
        if tbl in ("source_imports", "source_columns"):
            sconn.execute(f'INSERT INTO "{tbl}" SELECT * FROM fed."{tbl}"')
            continue
        cols = [r[1] for r in fconn.execute(f'PRAGMA table_info("{tbl}")')]
        pk = cols[0]
        if pk == "zip_code":
            ph = ",".join("?" for _ in SAMPLE_ZIPS)
            sconn.execute(
                f'INSERT INTO "{tbl}" SELECT * FROM fed."{tbl}" WHERE zip_code IN ({ph})',
                SAMPLE_ZIPS,
            )
        elif pk == "place_geoid":
            ph = ",".join("?" for _ in SAMPLE_PLACES)
            sconn.execute(
                f'INSERT INTO "{tbl}" SELECT * FROM fed."{tbl}" WHERE place_geoid IN ({ph})',
                SAMPLE_PLACES,
            )
        elif pk == "state_fips":
            ph = ",".join("?" for _ in SAMPLE_STATES)
            sconn.execute(
                f'INSERT INTO "{tbl}" SELECT * FROM fed."{tbl}" WHERE state_fips IN ({ph})',
                SAMPLE_STATES,
            )
        elif pk == "county_fips":
            ph = ",".join("?" for _ in SAMPLE_COUNTIES)
            sconn.execute(
                f'INSERT INTO "{tbl}" SELECT * FROM fed."{tbl}" WHERE county_fips IN ({ph})',
                SAMPLE_COUNTIES,
            )
        elif tbl == "census_shapes_zcta_2020":
            ph = ",".join("?" for _ in SAMPLE_ZIPS)
            sconn.execute(
                f'INSERT INTO "{tbl}" SELECT * FROM fed."{tbl}" WHERE geo_id IN ({ph})',
                SAMPLE_ZIPS,
            )
        elif tbl == "census_shapes_place_2024":
            ph = ",".join("?" for _ in SAMPLE_PLACES)
            sconn.execute(
                f'INSERT INTO "{tbl}" SELECT * FROM fed."{tbl}" WHERE geo_id IN ({ph})',
                SAMPLE_PLACES,
            )
        elif tbl == "census_shapes_state_2024":
            ph = ",".join("?" for _ in SAMPLE_STATES)
            sconn.execute(
                f'INSERT INTO "{tbl}" SELECT * FROM fed."{tbl}" WHERE geo_id IN ({ph})',
                SAMPLE_STATES,
            )
        elif tbl == "census_shapes_county_2024":
            ph = ",".join("?" for _ in SAMPLE_COUNTIES)
            sconn.execute(
                f'INSERT INTO "{tbl}" SELECT * FROM fed."{tbl}" WHERE geo_id IN ({ph})',
                SAMPLE_COUNTIES,
            )
    sconn.commit()
    sconn.execute("DETACH DATABASE fed")
    sconn.execute("VACUUM")
    sconn.commit()

    # Exact generated inventory of sample_us_data.db
    sample_zips_union = set()
    sample_places_union = set()
    for tbl in tables:
        cols = [r[1] for r in sconn.execute(f'PRAGMA table_info("{tbl}")')]
        if cols[0] == "zip_code":
            sample_zips_union.update(r[0] for r in sconn.execute(f'SELECT zip_code FROM "{tbl}"'))
        elif cols[0] == "place_geoid":
            sample_places_union.update(
                r[0] for r in sconn.execute(f'SELECT place_geoid FROM "{tbl}"')
            )
    sample_inv = {
        "file": "sample_us_data.db",
        "size_bytes": sample_db.stat().st_size,
        "sha256": _sha256_file(sample_db),
        "table_count": len(tables),
        "zip_union_count": len(sample_zips_union),
        "zip_union_keys": sorted(sample_zips_union),
        "acs_2024_zcta_rows": sconn.execute("SELECT COUNT(*) FROM acs5_2024").fetchone()[0],
        "place_union_count": len(sample_places_union),
        "place_union_keys": sorted(sample_places_union),
        "acs_2024_place_rows": sconn.execute("SELECT COUNT(*) FROM acs5_place_2024").fetchone()[0],
        "state_keys": SAMPLE_STATES,
        "county_keys": SAMPLE_COUNTIES,
    }
    sconn.close()
    fconn.close()

    manifest = {
        "schema_version": "2.0",
        "generated_at_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "code_commit": commit_sha,
        "moe_policy": "uniform_zero_cell_pruning_all_71_acs_metrics_and_complement_high_school+",
        "snapshot": {
            "db_filename": fed_db.name,
            "db_size_bytes": fed_db.stat().st_size,
            "db_sha256": _sha256_file(fed_db),
            "gzip_filename": fed_gz.name,
            "gzip_size_bytes": fed_gz.stat().st_size,
            "gzip_sha256": _sha256_file(fed_gz),
            "public_download_url": "https://kripon.com/us/api/snapshot/us_federal.db.gz",
            "public_manifest_url": "https://kripon.com/us/api/snapshot/federal_manifest.json",
            "excluded_tables": [
                "zip_data", "zip_percentiles", "scraped_columns", "scraper_state"
            ],
            "table_count": len(tables),
        },
        "sample_fixture": sample_inv,
        "tables": table_digests,
    }
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    # Remove uncompressed duplicate copy from snapshots dir to save disk; .db.gz is served
    fed_db.unlink()
    return manifest


def main():
    commit_sha = sys.argv[1] if len(sys.argv) > 1 else "HEAD"
    cfg = yaml.safe_load(CFG_PATH.read_text(encoding="utf-8"))
    api_key = cfg["census"]["api_key"]
    conn = sqlite3.connect(str(DB_PATH))
    client = httpx.Client(timeout=120, follow_redirects=True)
    try:
        out = {
            "state_passthrough_3": audit_state_passthrough_3(conn, client, api_key),
            "missing_prefix_hs_4slices": compute_missing_prefix_hs(conn, client, api_key),
            "pop_strat_and_state_oob": audit_pop_strat_and_state_oob(conn, client, api_key),
            "factual_details": audit_factual_details(conn),
        }
    finally:
        client.close()
        conn.close()
    manifest = build_frozen_snapshot_and_fixture(commit_sha)
    out["snapshot_summary"] = manifest["snapshot"]
    out["sample_fixture"] = manifest["sample_fixture"]
    Path("/tmp/sigir_r3_audit.json").write_text(json.dumps(out, indent=2), encoding="utf-8")
    print(json.dumps({
        "state_passthrough_3": {k: v for k, v in out["state_passthrough_3"].items()
                                if k != "per_metric"},
        "missing_prefix_hs_4slices": out["missing_prefix_hs_4slices"],
        "snapshot_summary": out["snapshot_summary"],
        "sample_fixture": out["sample_fixture"],
    }, indent=2))


if __name__ == "__main__":
    main()
