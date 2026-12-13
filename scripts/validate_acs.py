"""Reproduce Table III ACS primary-source validation and ZIP key partition.

Run against the production SQLite database (`us_data.db`) with a Census API key
via `--api-key` or `CENSUS_API_KEY`:

    python paper/acs/scripts/validate_acs.py --db data/us_data.db
"""

import argparse
import json
import os
import sqlite3
import statistics
import urllib.request

PASS_THROUGH_SPECS = [
    ("population", "B01003_001E", "B01003_001M"),
    ("median_household_income", "B19013_001E", "B19013_001M"),
    ("median_house_value_here", "B25077_001E", "B25077_001M"),
]

DERIVED_SPECS = [
    ("bachelors+", "acs/acs5/subject", "S1501_C02_015E", "S1501_C02_015M"),
    ("high_school+", "acs/acs5/subject", "S1501_C02_014E", "S1501_C02_014M"),
    ("unemployed", "acs/acs5/subject", "S2301_C04_001E", "S2301_C04_001M"),
    ("percent_renters_here", "acs/acs5/profile", "DP04_0047PE", "DP04_0047PM"),
    (
        "income_below_poverty_level",
        "acs/acs5/subject",
        "S1701_C03_001E",
        "S1701_C03_001M",
    ),
]

STRATA = [
    ("2024 Bulk State", 2024, "acs5_state_2024", "state_fips", "state:*"),
    ("2024 Bulk County", 2024, "acs5_county_2024", "county_fips", "county:*"),
    ("2024 Bulk Place", 2024, "acs5_place_2024", "place_geoid", "place:*"),
    (
        "2024 Bulk ZCTA",
        2024,
        "acs5_2024",
        "zip_code",
        "zip%20code%20tabulation%20area:*",
    ),
    (
        "2019 API ZCTA",
        2019,
        "acs5_2019",
        "zip_code",
        "zip%20code%20tabulation%20area:*",
    ),
]


def fetch_json(url: str) -> list:
    """Fetch JSON array from a Census Bureau API endpoint."""
    req = urllib.request.Request(url, headers={"User-Agent": "kripon-val/1.0"})
    with urllib.request.urlopen(req, timeout=60) as resp:
        return json.loads(resp.read().decode("utf-8"))


def decode_est(raw):
    """Decode Census estimate string; sentinels <= -1e8 map to None."""
    if raw is None or raw == "":
        return None
    val = float(raw)
    return None if val <= -1e8 else val


def decode_moe(raw):
    """Decode Census MOE string; -555555555 -> 0.0, other negatives -> None."""
    if raw is None or raw == "":
        return None
    val = float(raw)
    if val == -555555555.0:
        return 0.0
    return None if val < 0 else val


def zip_venn(conn: sqlite3.Connection) -> dict:
    """Compute exact three-source 5-digit ZIP/ZCTA key partition."""
    acs_z = set()
    for yr in range(2011, 2025):
        acs_z.update(r[0] for r in conn.execute(f"SELECT zip_code FROM acs5_{yr}"))
    irs_z = set()
    for yr in range(2004, 2024):
        irs_z.update(r[0] for r in conn.execute(f"SELECT zip_code FROM irs_soi_{yr}"))
    gaz_z = set()
    for yr in (2000, 2010, 2020):
        gaz_z.update(
            r[0] for r in conn.execute(f"SELECT zip_code FROM census_geo_{yr}")
        )
    return {
        "total": len(acs_z | irs_z | gaz_z),
        "all_three": len(acs_z & irs_z & gaz_z),
        "acs_gaz_only": len((acs_z & gaz_z) - irs_z),
        "irs_gaz_only": len((irs_z & gaz_z) - acs_z),
        "irs_only": len(irs_z - acs_z - gaz_z),
        "gaz_only": len(gaz_z - acs_z - irs_z),
    }


def check_pass_through(conn: sqlite3.Connection, key_q: str) -> None:
    """Verify bit-exact decoded pass-through estimates, MOEs, and NULLs."""
    vlist = ",".join(f"{e},{m}" for _, e, m in PASS_THROUGH_SPECS)
    url = (
        "https://api.census.gov/data/2024/acs/acs5"
        f"?get={vlist}&for=zip%20code%20tabulation%20area:*{key_q}"
    )
    rows = fetch_json(url)
    hdr = rows[0]
    api_map = {r[-1]: dict(zip(hdr, r)) for r in rows[1:]}
    sel = ", ".join(f'"{c}", "{c}_moe"' for c, _, _ in PASS_THROUGH_SPECS)
    db_rows = {
        r[0]: r[1:] for r in conn.execute(f"SELECT zip_code, {sel} FROM acs5_2024")
    }
    for idx, (col, e_var, m_var) in enumerate(PASS_THROUGH_SPECS):
        counts = [0, 0, 0, 0, 0, 0]  # est ok/null/mis, moe ok/null/mis
        for zcta, vals in db_rows.items():
            api_row = api_map.get(zcta)
            if not api_row:
                continue
            ae, de = decode_est(api_row[e_var]), vals[2 * idx]
            if ae is None and de is None:
                counts[1] += 1
            elif ae is not None and de is not None and ae == float(de):
                counts[0] += 1
            else:
                counts[2] += 1
            am, dm = decode_moe(api_row[m_var]), vals[2 * idx + 1]
            if am is None and dm is None:
                counts[4] += 1
            elif am is not None and dm is not None and am == float(dm):
                counts[3] += 1
            else:
                counts[5] += 1
        print(
            f"PASS_THROUGH {col}: est(ok={counts[0]}, null={counts[1]}, "
            f"mis={counts[2]}) moe(ok={counts[3]}, null={counts[4]}, "
            f"mis={counts[5]})"
        )


def _fetch_level_map(
    yr: int, endpoint: str, vlist: str, geo_for: str, pk: str, key_q: str
) -> dict:
    # pylint: disable=too-many-arguments,too-many-positional-arguments
    url = f"https://api.census.gov/data/{yr}/{endpoint}?get={vlist}&for={geo_for}{key_q}"
    rows = fetch_json(url)
    hdr = rows[0]
    out = {}
    for row in rows[1:]:
        rec = dict(zip(hdr, row))
        if pk == "state_fips":
            key = rec["state"]
        elif pk == "county_fips":
            key = rec["state"] + rec["county"]
        elif pk == "place_geoid":
            key = rec["state"] + rec["place"]
        else:
            key = rec["zip code tabulation area"]
        out[key] = rec
    return out


def _eval_metric_stratum(db_rows: dict, amap: dict, idx: int, ev: str, mv: str) -> tuple:
    # pylint: disable=too-many-arguments,too-many-positional-arguments
    n_elig = n_match = 0
    max_err = 0.0
    ratios, deltas = [], []
    for key, vals in db_rows.items():
        de, dm = vals[2 * idx], vals[2 * idx + 1]
        api_row = amap.get(key)
        ae = decode_est(api_row.get(ev)) if api_row else None
        am = decode_moe(api_row.get(mv)) if api_row else None
        if de is None or ae is None:
            continue
        n_elig += 1
        err = abs(float(de) - ae)
        max_err = max(max_err, err)
        if err <= 0.0500001:
            n_match += 1
        if dm is not None and am is not None:
            deltas.append(abs(float(dm) - am))
            if am > 0:
                ratios.append(float(dm) / am)
    deltas.sort()
    p95 = deltas[int(0.95 * (len(deltas) - 1))] if deltas else 0.0
    med_r = statistics.median(ratios) if ratios else 0.0
    return n_elig, n_match, max_err, med_r, p95


def check_table_iii(conn: sqlite3.Connection, key_q: str) -> None:
    """Evaluate all 25 strata (5 metrics x 5 path/level blocks) for Table III."""
    subj_vars = (
        "S1501_C02_015E,S1501_C02_015M,S1501_C02_014E,S1501_C02_014M,"
        "S2301_C04_001E,S2301_C04_001M,S1701_C03_001E,S1701_C03_001M"
    )
    prof_vars = "DP04_0047PE,DP04_0047PM"
    sel = ", ".join(f'"{m}", "{m}_moe"' for m, *_ in DERIVED_SPECS)
    grand_n = 0
    for label, yr, tbl, pk, geo_for in STRATA:
        db_rows = {
            r[0]: r[1:] for r in conn.execute(f'SELECT "{pk}", {sel} FROM "{tbl}"')
        }
        subj_map = _fetch_level_map(
            yr, "acs/acs5/subject", subj_vars, geo_for, pk, key_q
        )
        prof_map = _fetch_level_map(
            yr, "acs/acs5/profile", prof_vars, geo_for, pk, key_q
        )
        for idx, (metric, ep, ev, mv) in enumerate(DERIVED_SPECS):
            amap = subj_map if "subject" in ep else prof_map
            n_elig, n_match, max_err, med_r, p95 = _eval_metric_stratum(
                db_rows, amap, idx, ev, mv
            )
            grand_n += n_elig
            print(
                f"{label:17s} | {metric:26s} | n={n_elig:6d} | "
                f"match={100*n_match/n_elig:6.2f}% | maxE={max_err:.4f} | "
                f"medR={med_r:.2f} | p95D={p95:.2f}"
            )
    print(f"GRAND_N={grand_n}")


def main() -> None:
    """CLI entry point."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", default="backend/data/us_data.db")
    parser.add_argument("--api-key", default=os.environ.get("CENSUS_API_KEY", ""))
    args = parser.parse_args()
    key_q = f"&key={args.api_key}" if args.api_key else ""
    conn = sqlite3.connect(args.db)
    print("ZIP_VENN:", json.dumps(zip_venn(conn)))
    check_pass_through(conn, key_q)
    check_table_iii(conn, key_q)
    conn.close()


if __name__ == "__main__":
    main()
