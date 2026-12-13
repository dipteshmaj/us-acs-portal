"""Comprehensive live audit for SIGIR 2027 Resources Track revision of paper/acs.

Runs on kripon-vm against live `/data/us/backend/data/us_data.db` and writes
structured results to `sigir_r2_audit.json`.
"""

import csv
import io
import json
import math
import os
import random
import sqlite3
import statistics
import sys
import urllib.request
import zipfile
from collections import Counter, defaultdict

import shapely.geometry
import xlrd
import yaml

sys.path.insert(0, "/data/us/backend")
from app.routers.sources import export_plan  # pylint: disable=import-error,wrong-import-position
from app.sources import catalog, irs, store  # pylint: disable=import-error,wrong-import-position

DB_PATH = "/data/us/backend/data/us_data.db"


def get_api_key() -> str:
    if os.environ.get("CENSUS_API_KEY"):
        return os.environ["CENSUS_API_KEY"]
    with open("/data/us/backend/config.yaml", encoding="utf-8") as fh:
        cfg = yaml.safe_load(fh)
    c = cfg.get("census") or {}
    return c.get("api_key") or c.get("key") or ""


def fetch_bytes(url: str, timeout: int = 90) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "kripon-audit/2.0"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def fetch_json(url: str, timeout: int = 90):
    return json.loads(fetch_bytes(url, timeout=timeout).decode("utf-8"))


def decode_est(raw):
    if raw is None or raw == "":
        return None
    v = float(raw)
    return None if v <= -1e8 else v


def decode_moe(raw):
    if raw is None or raw == "":
        return None
    v = float(raw)
    if v == -555555555.0:
        return 0.0
    return None if v < 0 else v


def p_idx(sorted_vals: list, q: float):
    if not sorted_vals:
        return None
    idx = min(int(q * len(sorted_vals)), len(sorted_vals) - 1)
    return sorted_vals[idx]


def audit_irs_cohorts_and_eras(conn: sqlite3.Connection) -> dict:
    """Exact 20-yr NULL-AGI inventory, 3-way 2006-2008 transitions, 5-era raw checks."""
    all_zips = set()
    yearly = {}
    agi_maps = {}
    for yr in range(2004, 2024):
        rows = conn.execute(
            f"SELECT zip_code, returns, avg_agi, avg_wages, "
            f"avg_taxable_interest, avg_dividends FROM irs_soi_{yr}"
        ).fetchall()
        m = {r[0]: r[1:] for r in rows}
        agi_maps[yr] = m
        all_zips.update(m.keys())
        non_null_agi = [r[2] for r in rows if r[2] is not None]
        null_agi = sum(1 for r in rows if r[2] is None)
        yearly[str(yr)] = {
            "rows": len(rows),
            "null_agi": null_agi,
            "null_agi_pct": round(100.0 * null_agi / len(rows), 2) if rows else 0.0,
            "median_agi_non_null": (
                round(statistics.median(non_null_agi), 1) if non_null_agi else None
            ),
        }

    def transition(y1: int, y2: int) -> dict:
        m1, m2 = agi_maps[y1], agi_maps[y2]
        keys = set(m1) | set(m2)
        assert len(keys) <= len(all_zips), "Pairwise union exceeds all-years union!"
        cats = Counter()
        for z in keys:
            s1 = (
                "absent" if z not in m1
                else ("present_null_agi" if m1[z][1] is None else "present_numeric_agi")
            )
            s2 = (
                "absent" if z not in m2
                else ("present_null_agi" if m2[z][1] is None else "present_numeric_agi")
            )
            cats[f"{s1} -> {s2}"] += 1
        shared_keys = set(m1) & set(m2)
        shared_num = [z for z in shared_keys if m1[z][1] is not None and m2[z][1] is not None]
        return {
            "y1_rows": len(m1),
            "y2_rows": len(m2),
            "pairwise_union": len(keys),
            "shared_row_presence": len(shared_keys),
            "absent_in_y1_present_in_y2": len(set(m2) - set(m1)),
            "present_in_y1_absent_in_y2": len(set(m1) - set(m2)),
            "shared_numeric_agi": len(shared_num),
            "median_agi_shared_numeric_y1": round(
                statistics.median(m1[z][1] for z in shared_num), 1
            ),
            "median_agi_shared_numeric_y2": round(
                statistics.median(m2[z][1] for z in shared_num), 1
            ),
            "matrix": dict(sorted(cats.items())),
        }

    # Fixed 3-year numeric cohort 2006 & 2007 & 2008
    c060708 = [
        z for z in (set(agi_maps[2006]) & set(agi_maps[2007]) & set(agi_maps[2008]))
        if agi_maps[2006][z][1] is not None
        and agi_maps[2007][z][1] is not None
        and agi_maps[2008][z][1] is not None
    ]
    fixed_06_08 = {
        "n": len(c060708),
        "med_2006": round(statistics.median(agi_maps[2006][z][1] for z in c060708), 1),
        "med_2007": round(statistics.median(agi_maps[2007][z][1] for z in c060708), 1),
        "med_2008": round(statistics.median(agi_maps[2008][z][1] for z in c060708), 1),
    }

    # Independent raw verification across all 5 IRS format eras (01001, 15213, 90210)
    era_checks = {}
    targets = {"01001": "MA", "15213": "PA", "90210": "CA"}

    # Era 1: 2004 XLS (inside 2004zipcode.zip)
    try:
        with zipfile.ZipFile(io.BytesIO(fetch_bytes(irs.url_for(2004)))) as z2004:
            era_2004 = {}
            for zc, st in targets.items():
                member = next(
                    n for n in z2004.namelist()
                    if n.lower().endswith(f"{st.lower()}.xls")
                )
                wb = xlrd.open_workbook(file_contents=z2004.read(member))
                sh = wb.sheet_by_index(0)
                rows_xls = [sh.row_values(i) for i in range(sh.nrows)]
                head = next(
                    i for i, r in enumerate(rows_xls)
                    if any(str(c).strip() == "Number of returns" for c in r)
                )
                groups = {str(c).strip().lower(): i for i, c in enumerate(rows_xls[head])}
                i_n1 = groups["number of returns"]
                i_agi = groups["adjusted gross income"]
                i_w = groups["salaries and wages"]
                for r in rows_xls[head + 1:]:
                    try:
                        k = f"{int(float(str(r[0]).strip())):05d}"
                    except ValueError:
                        continue
                    if k == zc:
                        n1 = int(float(r[i_n1]))
                        agi = round(float(r[i_agi]) * 1000 / n1)
                        nw = int(float(r[i_w]))
                        w = round(float(r[i_w + 1]) * 1000 / nw)
                        db_r = conn.execute(
                            "SELECT returns, avg_agi, avg_wages FROM irs_soi_2004 WHERE zip_code=?",
                            (zc,),
                        ).fetchone()
                        era_2004[zc] = {
                            "raw": [n1, agi, w],
                            "db": list(db_r),
                            "match": [n1, agi, w] == list(db_r),
                        }
                        break
        era_checks["2004_xls"] = era_2004
    except Exception as exc:
        era_checks["2004_xls_err"] = str(exc)

    # Era 2 (2006 class csv *1000), Era 3 (2007/2008 class csv *1)
    for yr, member, unit in (
        (2006, "zipcode06.csv", 1000),
        (2007, "zipcode07.csv", 1),
        (2008, "08zpall.csv", 1),
    ):
        try:
            with zipfile.ZipFile(io.BytesIO(fetch_bytes(irs.url_for(yr)))) as zf:
                mname = next(n for n in zf.namelist() if n.lower().endswith(member))
                text = zf.read(mname).decode("latin-1")
            rdr = csv.DictReader(io.StringIO(text))
            sums = defaultdict(lambda: [0.0, 0.0, 0.0, 0.0])
            for row in rdr:
                norm = {k.strip().upper(): v.strip() for k, v in row.items() if k}
                if norm.get("AGI_CLASS") not in {"1", "2", "3", "4", "5", "6", "7"}:
                    continue
                zc = norm["ZIPCODE"].zfill(5)
                if zc not in targets:
                    continue
                for idx_f, col in enumerate(("N1", "A00100", "N00200", "A00200")):
                    raw_v = norm.get(col, "").replace(",", "")
                    if not raw_v or raw_v == "*":
                        sums[zc][idx_f] = None
                    elif sums[zc][idx_f] is not None:
                        v = float(raw_v)
                        sums[zc][idx_f] += (v * unit if col[0] == "A" else v)
            res = {}
            for zc in targets:
                n1, a_agi, n_w, a_w = sums[zc]
                calc = [
                    int(n1) if n1 is not None else None,
                    round(a_agi / n1) if (a_agi is not None and n1) else None,
                    round(a_w / n_w) if (a_w is not None and n_w) else None,
                ]
                db_r = conn.execute(
                    f"SELECT returns, avg_agi, avg_wages FROM irs_soi_{yr} WHERE zip_code=?",
                    (zc,),
                ).fetchone()
                res[zc] = {"raw": calc, "db": list(db_r), "match": calc == list(db_r)}
            era_checks[f"{yr}_class_csv"] = res
        except Exception as exc:
            era_checks[f"{yr}_err"] = str(exc)

    # Era 4 (2009 zipped noagi CSV)
    try:
        with zipfile.ZipFile(io.BytesIO(fetch_bytes(irs.url_for(2009)))) as zf:
            mname = next(
                n for n in zf.namelist()
                if "noagi" in n.lower() and n.lower().endswith(".csv")
            )
            text_09 = zf.read(mname).decode("latin-1")
        rdr = csv.DictReader(io.StringIO(text_09))
        res = {}
        for row in rdr:
            norm = {k.strip().upper(): v.strip() for k, v in row.items() if k}
            zc = norm["ZIPCODE"].zfill(5)
            if zc in targets:
                n1 = int(float(norm["N1"]))
                agi = round(float(norm["A00100"]) * 1000 / n1)
                nw = float(norm["N00200"])
                w = round(float(norm["A00200"]) * 1000 / nw)
                db_r = conn.execute(
                    "SELECT returns, avg_agi, avg_wages FROM irs_soi_2009 WHERE zip_code=?",
                    (zc,),
                ).fetchone()
                res[zc] = {"raw": [n1, agi, w], "db": list(db_r), "match": [n1, agi, w] == list(db_r)}
        era_checks["2009_zipped_csv"] = res
    except Exception as exc:
        era_checks["2009_err"] = str(exc)

    # Era 5 (2022 flat CSV)
    try:
        rdr = csv.DictReader(io.StringIO(fetch_bytes(irs.url_for(2022)).decode("latin-1")))
        res = {}
        for row in rdr:
            norm = {k.strip().upper(): v.strip() for k, v in row.items() if k}
            zc = norm["ZIPCODE"].zfill(5)
            if zc in targets:
                n1 = int(float(norm["N1"]))
                agi = round(float(norm["A00100"]) * 1000 / n1)
                nw = float(norm["N00200"])
                w = round(float(norm["A00200"]) * 1000 / nw)
                db_r = conn.execute(
                    "SELECT returns, avg_agi, avg_wages FROM irs_soi_2022 WHERE zip_code=?",
                    (zc,),
                ).fetchone()
                res[zc] = {"raw": [n1, agi, w], "db": list(db_r), "match": [n1, agi, w] == list(db_r)}
        era_checks["2022_flat_csv"] = res
    except Exception as exc:
        era_checks["2022_err"] = str(exc)

    return {
        "all_years_unique_zips": len(all_zips),
        "yearly": yearly,
        "transition_2006_2007": transition(2006, 2007),
        "transition_2007_2008": transition(2007, 2008),
        "fixed_cohort_2006_2008": fixed_06_08,
        "independent_5_era_checks": era_checks,
    }


def audit_all_38_passthroughs(conn: sqlite3.Connection, key_q: str) -> dict:
    """Validate ALL 38 pass-through (kind='value') metrics on 2024 ZCTAs."""
    metrics_cfg = catalog.acs_metrics()
    val_metrics = [
        (name, m["num"][0])
        for name, m in metrics_cfg.items()
        if m["kind"] == "value" and m.get("geo") == "zcta"
    ]
    # Also note state-only value metrics if any
    state_val_metrics = [
        (name, m["num"][0])
        for name, m in metrics_cfg.items()
        if m["kind"] == "value" and m.get("geo") == "state"
    ]
    api_map = defaultdict(dict)
    # Batch 20 variables per call (40 E+M)
    for i in range(0, len(val_metrics), 20):
        batch = val_metrics[i:i + 20]
        vlist = ",".join(f"{v}E,{v}M" for _, v in batch)
        url = (
            "https://api.census.gov/data/2024/acs/acs5"
            f"?get={vlist}&for=zip%20code%20tabulation%20area:*{key_q}"
        )
        rows = fetch_json(url)
        hdr = rows[0]
        for r in rows[1:]:
            rec = dict(zip(hdr, r))
            z = rec["zip code tabulation area"]
            api_map[z].update(rec)

    sel = ", ".join(f'"{c}", "{c}_moe"' for c, _ in val_metrics)
    db_rows = {
        r[0]: r[1:]
        for r in conn.execute(f"SELECT zip_code, {sel} FROM acs5_2024")
    }
    results = {}
    all_perfect = True
    for idx, (col, var) in enumerate(val_metrics):
        est_ok = est_null = est_mis = 0
        moe_ok = moe_null = moe_mis = 0
        for z, vals in db_rows.items():
            rec = api_map.get(z)
            if not rec:
                continue
            ae, de = decode_est(rec.get(f"{var}E")), vals[2 * idx]
            if ae is None and de is None:
                est_null += 1
            elif ae is not None and de is not None and abs(ae - float(de)) <= 1e-6:
                est_ok += 1
            else:
                est_mis += 1
            am, dm = decode_moe(rec.get(f"{var}M")), vals[2 * idx + 1]
            if am is None and dm is None:
                moe_null += 1
            elif am is not None and dm is not None and abs(am - float(dm)) <= 1e-6:
                moe_ok += 1
            else:
                moe_mis += 1
        if est_mis or moe_mis:
            all_perfect = False
        results[col] = {
            "var": var,
            "est_ok": est_ok, "est_null": est_null, "est_mis": est_mis,
            "moe_ok": moe_ok, "moe_null": moe_null, "moe_mis": moe_mis,
        }
    return {
        "n_zcta_value_metrics": len(val_metrics),
        "n_state_only_value_metrics": len(state_val_metrics),
        "state_only_value_metrics": [n for n, _ in state_val_metrics],
        "all_exact_match": all_perfect,
        "total_est_ok": sum(v["est_ok"] for v in results.values()),
        "total_est_null": sum(v["est_null"] for v in results.values()),
        "total_est_mis": sum(v["est_mis"] for v in results.values()),
        "total_moe_ok": sum(v["moe_ok"] for v in results.values()),
        "total_moe_null": sum(v["moe_null"] for v in results.values()),
        "total_moe_mis": sum(v["moe_mis"] for v in results.values()),
        "per_metric": results,
    }


def _fetch_level_map(yr, endpoint, vlist, geo_for, pk, key_q):
    url = f"https://api.census.gov/data/{yr}/{endpoint}?get={vlist}&for={geo_for}{key_q}"
    rows = fetch_json(url)
    hdr = rows[0]
    out = {}
    for row in rows[1:]:
        rec = dict(zip(hdr, row))
        if pk == "state_fips":
            k = rec["state"]
        elif pk == "county_fips":
            k = rec["state"] + rec["county"]
        elif pk == "place_geoid":
            k = rec["state"] + rec["place"]
        else:
            k = rec["zip code tabulation area"]
        out[k] = rec
    return out


def audit_expanded_acs_matrix_and_ablations(conn: sqlite3.Connection, key_q: str) -> dict:
    """Validate across schema/path transitions + exact MOE denominators + 4-arm ablation."""
    # Exact variable codes per era (verified against Census API groups)
    # 2019-2024: S1501_C02_015 (bach+), S1501_C02_014 (hs+), S2301_C04_001 (unemp),
    #            DP04_0047P (renters), S1701_C03_001 (poverty)
    # 2015:      S1501_C02_015 (bach+), S1501_C02_014 (hs+), S2301_C04_001 (unemp),
    #            DP04_0047P (renters), S1701_C03_001 (poverty)
    # 2012:      S1501_C01_015 (bach+), S1501_C01_014 (hs+), S2301_C04_001 (unemp),
    #            DP04_0046P (renters), S1701_C03_001 (poverty)
    specs_modern = [
        ("bachelors+", "acs/acs5/subject", "S1501_C02_015E", "S1501_C02_015M"),
        ("high_school+", "acs/acs5/subject", "S1501_C02_014E", "S1501_C02_014M"),
        ("unemployed", "acs/acs5/subject", "S2301_C04_001E", "S2301_C04_001M"),
        ("percent_renters_here", "acs/acs5/profile", "DP04_0047PE", "DP04_0047PM"),
        ("income_below_poverty_level", "acs/acs5/subject", "S1701_C03_001E", "S1701_C03_001M"),
    ]
    specs_2012 = [
        ("bachelors+", "acs/acs5/subject", "S1501_C01_015E", "S1501_C01_015M"),
        ("high_school+", "acs/acs5/subject", "S1501_C01_014E", "S1501_C01_014M"),
        ("unemployed", "acs/acs5/subject", "S2301_C04_001E", "S2301_C04_001M"),
        ("percent_renters_here", "acs/acs5/profile", "DP04_0046PE", "DP04_0046PM"),
        ("income_below_poverty_level", "acs/acs5/subject", "S1701_C03_001E", "S1701_C03_001M"),
    ]

    slices = [
        ("2024 Bulk State", 2024, "acs5_state_2024", "state_fips", "state:*", specs_modern),
        ("2024 Bulk County", 2024, "acs5_county_2024", "county_fips", "county:*", specs_modern),
        ("2024 Bulk Place", 2024, "acs5_place_2024", "place_geoid", "place:*", specs_modern),
        ("2024 Bulk ZCTA", 2024, "acs5_2024", "zip_code", "zip%20code%20tabulation%20area:*", specs_modern),
        ("2021 Bulk ZCTA", 2021, "acs5_2021", "zip_code", "zip%20code%20tabulation%20area:*", specs_modern),
        ("2020 API ZCTA", 2020, "acs5_2020", "zip_code", "zip%20code%20tabulation%20area:*", specs_modern),
        ("2019 API ZCTA", 2019, "acs5_2019", "zip_code", "zip%20code%20tabulation%20area:*", specs_modern),
        ("2015 API ZCTA", 2015, "acs5_2015", "zip_code", "zip%20code%20tabulation%20area:*", specs_modern),
        ("2012 API ZCTA", 2012, "acs5_2012", "zip_code", "zip%20code%20tabulation%20area:*", specs_2012),
    ]

    matrix = {}
    pop_strat_2024_zcta = {}

    # Load 2024 ZCTA population for stratification
    pop_2024 = dict(conn.execute("SELECT zip_code, population FROM acs5_2024").fetchall())

    for label, yr, tbl, pk, geo_for, specs in slices:
        by_ep = defaultdict(list)
        for col, ep, ev, mv in specs:
            by_ep[ep].append((col, ev, mv))
        api_by_ep = {}
        for ep, items in by_ep.items():
            vlist = ",".join(f"{e},{m}" for _, e, m in items)
            api_by_ep[ep] = _fetch_level_map(yr, ep, vlist, geo_for, pk, key_q)

        slice_res = {}
        for col, ep, ev, mv in specs:
            api = api_by_ep[ep]
            db_rows = {
                r[0]: (r[1], r[2])
                for r in conn.execute(f'SELECT "{pk}", "{col}", "{col}_moe" FROM "{tbl}"')
            }
            n_est_ok = n_est_pairs = n_both_null = n_portal_only = n_census_only = 0
            max_err = 0.0
            n_moe_valid = n_off_moe_zero = n_off_moe_null = n_db_moe_null = 0
            ratios = []
            diffs = []
            strat_buckets = defaultdict(list)
            for gid, (de, dm) in db_rows.items():
                rec = api.get(gid)
                if not rec:
                    continue
                ae, am = decode_est(rec.get(ev)), decode_moe(rec.get(mv))
                if ae is None and de is None:
                    n_both_null += 1
                    continue
                if de is not None and ae is None:
                    n_portal_only += 1
                    continue
                if de is None and ae is not None:
                    n_census_only += 1
                    continue
                n_est_pairs += 1
                err = abs(float(de) - ae)
                max_err = max(max_err, err)
                if err <= 0.0500001:
                    n_est_ok += 1
                if am is None:
                    n_off_moe_null += 1
                elif am == 0.0:
                    n_off_moe_zero += 1
                elif dm is None:
                    n_db_moe_null += 1
                else:
                    n_moe_valid += 1
                    rat = float(dm) / am
                    dif = abs(float(dm) - am)
                    ratios.append(rat)
                    diffs.append(dif)
                    if label == "2024 Bulk ZCTA":
                        p = pop_2024.get(gid) or 0
                        b = (
                            "<1k" if p < 1000
                            else ("1k-10k" if p < 10000
                                  else ("10k-50k" if p < 50000 else "50k+"))
                        )
                        strat_buckets[b].append((rat, dif))

            ratios.sort()
            diffs.sort()
            lt08 = sum(1 for r in ratios if r < 0.8)
            gt125 = sum(1 for r in ratios if r > 1.25)
            slice_res[col] = {
                "n_est_pairs": n_est_pairs,
                "n_est_match_005": n_est_ok,
                "match_pct": round(100.0 * n_est_ok / n_est_pairs, 3) if n_est_pairs else 0.0,
                "max_err": round(max_err, 4),
                "n_both_null": n_both_null,
                "n_portal_only": n_portal_only,
                "n_census_only": n_census_only,
                "n_moe_valid": n_moe_valid,
                "n_off_moe_zero": n_off_moe_zero,
                "n_off_moe_null": n_off_moe_null,
                "n_db_moe_null": n_db_moe_null,
                "moe_p05": round(p_idx(ratios, 0.05), 3) if ratios else None,
                "moe_med": round(statistics.median(ratios), 3) if ratios else None,
                "moe_p95": round(p_idx(ratios, 0.95), 3) if ratios else None,
                "p95_abs_diff_pp": round(p_idx(diffs, 0.95), 2) if diffs else None,
                "pct_lt_0_8": round(100.0 * lt08 / len(ratios), 2) if ratios else None,
                "pct_gt_1_25": round(100.0 * gt125 / len(ratios), 2) if ratios else None,
                "pct_outside_08_125": round(
                    100.0 * (lt08 + gt125) / len(ratios), 2
                ) if ratios else None,
            }
            if label == "2024 Bulk ZCTA":
                pop_strat_2024_zcta[col] = {}
                for b in ("<1k", "1k-10k", "10k-50k", "50k+"):
                    pairs = strat_buckets.get(b, [])
                    rs = sorted(x[0] for x in pairs)
                    ds = sorted(x[1] for x in pairs)
                    out_b = sum(1 for r in rs if r < 0.8 or r > 1.25)
                    pop_strat_2024_zcta[col][b] = {
                        "n": len(pairs),
                        "med_ratio": round(statistics.median(rs), 3) if rs else None,
                        "p05_ratio": round(p_idx(rs, 0.05), 3) if rs else None,
                        "p95_ratio": round(p_idx(rs, 0.95), 3) if rs else None,
                        "p95_diff_pp": round(p_idx(ds, 0.95), 2) if ds else None,
                        "pct_outside": round(100.0 * out_b / len(rs), 1) if rs else None,
                    }
        matrix[label] = slice_res

    # 4-arm ablation on high_school+ (2024 ZCTA & State) + bachelors+ pruning test (2024 ZCTA & Place)
    def fetch_b15003(geo_for, pk):
        all_vars = [f"B15003_{i:03d}" for i in range(1, 26)]
        merged = defaultdict(dict)
        for i in range(0, len(all_vars), 20):
            batch = all_vars[i:i + 20]
            vlist = ",".join(f"{v}E,{v}M" for v in batch)
            part = _fetch_level_map(2024, "acs/acs5", vlist, geo_for, pk, key_q)
            for k, rec in part.items():
                merged[k].update(rec)
        return merged

    def eval_prop_arm(b_rec, num_vars, prune_zeros):
        den_e = decode_est(b_rec.get("B15003_001E"))
        den_m = decode_moe(b_rec.get("B15003_001M"))
        if den_e is None or den_e == 0 or den_m is None:
            return None, False
        num_e = 0.0
        m2 = 0.0
        zmax = 0.0
        has_z = False
        for v in num_vars:
            ve = decode_est(b_rec.get(f"{v}E"))
            vm = decode_moe(b_rec.get(f"{v}M"))
            if ve is None or vm is None:
                return None, False
            num_e += ve
            if prune_zeros and ve == 0.0:
                if not has_z or vm > zmax:
                    zmax = vm
                    has_z = True
            else:
                m2 += vm ** 2
        if prune_zeros and has_z:
            m2 += zmax ** 2
        p = num_e / den_e
        under = m2 - (p ** 2) * (den_m ** 2)
        fb = under < 0
        if fb:
            under = m2 + (p ** 2) * (den_m ** 2)
        return 100.0 * math.sqrt(under) / den_e, fb

    grad_vars = [f"B15003_{i:03d}" for i in range(17, 26)]
    comp_vars = [f"B15003_{i:03d}" for i in range(2, 17)]
    bach_vars = [f"B15003_{i:03d}" for i in range(22, 26)]

    ablations = {}
    for lvl, geo_for, pk in (
        ("2024_State", "state:*", "state_fips"),
        ("2024_County", "county:*", "county_fips"),
        ("2024_Place", "place:*", "place_geoid"),
        ("2024_ZCTA", "zip%20code%20tabulation%20area:*", "zip_code"),
    ):
        b15 = fetch_b15003(geo_for, pk)
        s15 = _fetch_level_map(
            2024, "acs/acs5/subject",
            "S1501_C02_014M,S1501_C02_015M", geo_for, pk, key_q,
        )
        arms = {
            "hs_1_grad_unpruned": (grad_vars, False, "S1501_C02_014M"),
            "hs_2_grad_pruned": (grad_vars, True, "S1501_C02_014M"),
            "hs_3_comp_unpruned": (comp_vars, False, "S1501_C02_014M"),
            "hs_4_comp_pruned": (comp_vars, True, "S1501_C02_014M"),
            "bach_unpruned": (bach_vars, False, "S1501_C02_015M"),
            "bach_pruned": (bach_vars, True, "S1501_C02_015M"),
        }
        lvl_out = {}
        for aname, (vset, prune, sm_col) in arms.items():
            rs, ds = [], []
            fbs = 0
            for k, rec in b15.items():
                srec = s15.get(k)
                if not srec:
                    continue
                am = decode_moe(srec.get(sm_col))
                if am is None or am <= 0:
                    continue
                dm, fb = eval_prop_arm(rec, vset, prune)
                if dm is None:
                    continue
                if fb:
                    fbs += 1
                rs.append(dm / am)
                ds.append(abs(dm - am))
            rs.sort()
            ds.sort()
            out_band = sum(1 for r in rs if r < 0.8 or r > 1.25)
            lvl_out[aname] = {
                "n": len(rs),
                "med_ratio": round(statistics.median(rs), 3) if rs else None,
                "p95_diff_pp": round(p_idx(ds, 0.95), 2) if ds else None,
                "fallback_pct": round(100.0 * fbs / len(rs), 2) if rs else None,
                "pct_outside": round(100.0 * out_band / len(rs), 2) if rs else None,
            }
        ablations[lvl] = lvl_out

    return {
        "matrix_9_slices": matrix,
        "pop_strat_2024_zcta": pop_strat_2024_zcta,
        "ablations_4arm_and_bachelors": ablations,
    }


def audit_warehouse_and_schema(conn: sqlite3.Connection) -> dict:
    """Exact counts for 172 all-NULL cols, historical Places, density NULLs, DB size, map recall."""
    # 1. 172 all-NULL ZIP columns attributed to exact (dataset, year, table)
    plan = export_plan(conn)
    filled_by_tbl = {}
    for r in conn.execute("SELECT table_name, column_name, filled FROM source_columns"):
        filled_by_tbl[(r[0], r[1])] = r[2]

    null_cols = []
    null_by_table = Counter()
    # Map plan["columns"] to table_name + raw column
    imports_list = store.imports(conn)
    zip_tables = [r for r in imports_list if r["geo"] in ("zcta", "zip") and r["dataset"] != "census_shapes"]
    state_tables = [r for r in imports_list if r["geo"] == "state" and r["dataset"] in ("acs5", "irs_soi")]
    for hdr_name, (lvl, ti, ci) in zip(plan["header"][3:], plan["columns"]):
        tbl = zip_tables[ti]["table_name"] if lvl == 0 else state_tables[ti]["table_name"]
        raw_col = store.table_columns(conn, tbl)[ci]
        if filled_by_tbl.get((tbl, raw_col), 1) == 0:
            null_cols.append((tbl, raw_col, hdr_name))
            null_by_table[tbl] += 1

    # 2. Exact historical-only Place GEOIDs count
    shape_geoids = {
        r[0] for r in conn.execute("SELECT geo_id FROM census_shapes_place_2024")
    }
    union_place_geoids = set()
    for yr in range(2011, 2025):
        union_place_geoids.update(
            r[0] for r in conn.execute(f"SELECT place_geoid FROM acs5_place_{yr}")
        )
    hist_only_places = union_place_geoids - shape_geoids

    # 3. Exact NULL population_density across all 56 ACS tables + legacy CT counties
    density_nulls = {}
    ct_county_density = {}
    for r in imports_list:
        if r["dataset"] != "acs5":
            continue
        t = r["table_name"]
        tot, n_null = conn.execute(
            f'SELECT COUNT(*), SUM(CASE WHEN population_density IS NULL THEN 1 ELSE 0 END) FROM "{t}"'
        ).fetchone()
        if n_null:
            density_nulls[t] = {"total": tot, "null_density": n_null}
        if r["geo"] == "county":
            ct_tot, ct_null = conn.execute(
                f'SELECT COUNT(*), SUM(CASE WHEN population_density IS NULL THEN 1 ELSE 0 END) '
                f'FROM "{t}" WHERE county_fips LIKE "09%"'
            ).fetchone()
            ct_county_density[str(r["year"])] = {"ct_total": ct_tot, "ct_null": ct_null}

    # 4. Exact 72-metric inventory & 8 state comparators
    acs_m = catalog.acs_metrics()
    zcta_metrics = [k for k, v in acs_m.items() if v.get("geo") == "zcta"]
    state_only = [k for k, v in acs_m.items() if v.get("geo") == "state"]

    # 5. DB size breakdown (dbstat if available)
    db_size_bytes = os.path.getsize(DB_PATH)
    size_breakdown = {}
    try:
        for name, sz in conn.execute(
            "SELECT name, SUM(pgsize) FROM dbstat GROUP BY name"
        ):
            grp = (
                "legacy_zip_data" if name.startswith("zip_data") or name.startswith("scraped_")
                else ("census_shapes" if name.startswith("census_shapes")
                      else ("acs5" if name.startswith("acs5")
                            else ("irs_soi" if name.startswith("irs_soi")
                                  else ("census_geo" if name.startswith("census_geo") else "meta_other"))))
            )
            size_breakdown[grp] = size_breakdown.get(grp, 0) + sz
        size_breakdown = {k: round(v / 1e6, 2) for k, v in sorted(size_breakdown.items())}
    except sqlite3.Error as exc:
        size_breakdown = {"error": str(exc)}

    # 6. Map viewport interior-point recall vs true polygon intersection (50 random viewports)
    zcta_shapes = []
    for gid, lat, lon, gj in conn.execute(
        "SELECT s.geo_id, g.latitude, g.longitude, s.geojson_lo "
        "FROM census_shapes_zcta_2020 s "
        "JOIN census_geo_2020 g ON g.zip_code = s.geo_id "
        "WHERE s.geojson_lo IS NOT NULL AND g.latitude IS NOT NULL AND g.longitude IS NOT NULL"
    ):
        poly = shapely.geometry.shape(json.loads(gj))
        zcta_shapes.append((gid, lat, lon, poly.bounds, poly))
    rng = random.Random(42)
    recalls = []
    conus_z = [s for s in zcta_shapes if 25 <= s[1] <= 48 and -124 <= s[2] <= -68]
    for _ in range(50):
        _, clat, clon, _, _ = rng.choice(conus_z)
        south, north = clat - 0.25, clat + 0.25
        west, east = clon - 0.35, clon + 0.35
        vp = shapely.geometry.box(west, south, east, north)
        in_pt = 0
        true_int = 0
        for _, lat, lon, (minx, miny, maxx, maxy), poly in zcta_shapes:
            if maxx < west or minx > east or maxy < south or miny > north:
                continue
            if poly.intersects(vp):
                true_int += 1
                if south <= lat <= north and west <= lon <= east:
                    in_pt += 1
        if true_int > 0:
            recalls.append(in_pt / true_int)

    # 7. City-data.com metric count check (68 overlapping vs 35 tested)
    cd_map = catalog.city_data_mapping()
    zcols = set(store.table_columns(conn, "zip_data"))
    ev_with_exact = [k for k, v in acs_m.items() if "city_data_exact_share" in (v.get("evidence") or {})]

    return {
        "n_all_null_zip_cols": len(null_cols),
        "all_null_by_table": dict(sorted(null_by_table.items())),
        "place_union_geoids": len(union_place_geoids),
        "place_2024_shapes": len(shape_geoids),
        "historical_only_places_exact": len(hist_only_places),
        "density_nulls_by_table": density_nulls,
        "ct_county_density_by_year": ct_county_density,
        "n_zcta_acs_formulas": len(zcta_metrics),
        "n_state_only_acs_formulas": len(state_only),
        "state_only_acs_formulas": state_only,
        "db_file_mb": round(db_size_bytes / 1e6, 2),
        "db_size_breakdown_mb": size_breakdown,
        "viewport_recall_50_zcta_boxes": {
            "median_recall": round(statistics.median(recalls), 4),
            "min_recall": round(min(recalls), 4),
            "mean_recall": round(statistics.mean(recalls), 4),
        },
        "city_data_mapped_cols": len(cd_map),
        "zip_data_total_cols": len(zcols),
        "acs_metrics_with_city_data_exact_share": len(ev_with_exact),
    }


def main():
    key = get_api_key()
    key_q = f"&key={key}" if key else ""
    conn = sqlite3.connect(DB_PATH)
    out = {}
    print("1/4 Running IRS cohort & 5-era audit...", flush=True)
    out["irs"] = audit_irs_cohorts_and_eras(conn)
    print("2/4 Running ALL 38 pass-through metrics audit...", flush=True)
    out["passthrough_38"] = audit_all_38_passthroughs(conn, key_q)
    print("3/4 Running 9-slice ACS matrix + 4-arm ablation + pop stratification...", flush=True)
    out["acs_matrix"] = audit_expanded_acs_matrix_and_ablations(conn, key_q)
    print("4/4 Running warehouse, density, size, and map recall diagnostics...", flush=True)
    out["warehouse"] = audit_warehouse_and_schema(conn)
    conn.close()

    with open("/tmp/sigir_r2_audit.json", "w", encoding="utf-8") as fh:
        json.dump(out, fh, indent=2)
    print("DONE -> /tmp/sigir_r2_audit.json", flush=True)


if __name__ == "__main__":
    main()
