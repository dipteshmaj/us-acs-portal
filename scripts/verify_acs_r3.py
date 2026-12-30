"""Reproduce extended Round 3 ACS/IRS/Spatial/Oracle checks for paper/acs.

Run against the released database:

    python scripts/verify_acs_r3.py --db us_federal_20261213_r2.db \
        --out verification/verify_acs_r3.json
"""

import argparse
import json
import math
import re
import sqlite3
import statistics
import sys
from pathlib import Path

from shapely.geometry import shape
from shapely.ops import transform

ROOT = next(p for p in Path(__file__).resolve().parents
            if (p / "backend" / "app").is_dir())
sys.path.insert(0, str(ROOT / "backend"))

# pylint: disable=wrong-import-position,import-error
from app.routers import sources as src_router  # noqa: E402
from app.sources import catalog  # noqa: E402

CSV_COLUMN = re.compile(r"^(.+)_(acs5|irs_soi|census_geo)_(\d{4})(_moe)?$")
# Each case: how the ZIP code or city is unusual, and the keys to export.
EDGE_ZIPS = (
    ("both ends of a range are included", ("01001", "01005")),
    ("Gazetteer and IRS disagree on the state", ("03579", "03579")),
    ("Puerto Rico (ACS but no IRS)", ("00601", "00601")),
    ("IRS only", ("00501", "00501")),
    ("Gazetteer only", ("00604", "00604")),
    ("ZCTA retired after 2010", ("00936", "00936")),
)
EDGE_PLACES = (
    ("city no longer in the 2024 boundaries", "0205200"),
    ("Nashua, NH", "3350260"),
    ("Pittsburgh, PA", "4261000"),
)


def _albers_conus(lon: float, lat: float) -> tuple:
    """CONUS Albers Equal-Area Conic projection (29.5N/45.5N, 23N/-96W)."""
    phi1, phi2 = math.radians(29.5), math.radians(45.5)
    phi0, lam0 = math.radians(23.0), math.radians(-96.0)
    n = 0.5 * (math.sin(phi1) + math.sin(phi2))
    c_val = math.cos(phi1) ** 2 + 2.0 * n * math.sin(phi1)
    rho0 = math.sqrt(c_val - 2.0 * n * math.sin(phi0)) / n
    radius = 6371008.8
    phi, lam = math.radians(lat), math.radians(lon)
    rho = math.sqrt(max(0.0, c_val - 2.0 * n * math.sin(phi))) / n
    theta = n * (lam - lam0)
    return radius * rho * math.sin(theta), radius * (
        rho0 - rho * math.cos(theta)
    )


def _audit_irs_20yr(con: sqlite3.Connection) -> dict:
    zcta20 = {
        r[0] for r in con.execute("SELECT geo_id FROM census_shapes_zcta_2020")
    }
    out = {}
    for yr in range(2004, 2024):
        tbl = f"irs_soi_{yr}"
        cols = [r[1] for r in con.execute(f'PRAGMA table_info("{tbl}")')]
        w_col = next((c for c in cols if "wage" in c and "avg" in c), None)
        i_col = next((c for c in cols if "int" in c and "avg" in c), None)
        d_col = next((c for c in cols if "div" in c and "avg" in c), None)
        sel = (
            f'zip_code, returns, avg_agi, {w_col or "NULL"}, '
            f'{i_col or "NULL"}, {d_col or "NULL"}'
        )
        rows = con.execute(f'SELECT {sel} FROM "{tbl}"').fetchall()
        in_z = sum(1 for r in rows if r[0] in zcta20)
        tot_ret = sum(r[1] or 0 for r in rows)
        in_ret = sum(r[1] or 0 for r in rows if r[0] in zcta20)

        def _med(idx, data=rows):
            vals = [r[idx] for r in data if r[idx] is not None]
            return round(statistics.median(vals)) if vals else None

        out[yr] = {
            "n_zips": len(rows),
            "in_zcta20": in_z,
            "pct_zips_in_zcta20": round(100 * in_z / len(rows), 2) if rows else 0,
            "pct_returns_in_zcta20": (
                round(100 * in_ret / tot_ret, 4) if tot_ret else 0
            ),
            "unmatched_returns": int(tot_ret - in_ret),
            "med_avg_agi": _med(2),
            "med_avg_wages": _med(3),
            "med_avg_interest": _med(4),
            "med_avg_dividends": _med(5),
        }
    return out


def _audit_state_overlap(con: sqlite3.Connection) -> tuple:
    gaz_st = {}
    for tbl in ("census_geo_2020", "census_geo_2010", "census_geo_2000"):
        for zcode, sfips in con.execute(
            f'SELECT zip_code, state_fips FROM "{tbl}"'
        ):
            if zcode not in gaz_st or gaz_st[zcode] is None:
                gaz_st[zcode] = sfips
    irs_st = {}
    for yr in range(2023, 2003, -1):
        for zcode, sfips in con.execute(
            f'SELECT zip_code, state_fips FROM "irs_soi_{yr}"'
        ):
            if zcode not in irs_st or irs_st[zcode] is None:
                irs_st[zcode] = sfips
    ov_all = set(gaz_st) & set(irs_st)
    both_nn = [z for z in ov_all if gaz_st[z] and irs_st[z]]
    disagree = sorted(
        (z, gaz_st[z], irs_st[z]) for z in both_nn if gaz_st[z] != irs_st[z]
    )
    summary = {
        "overlap_all_keys": len(ov_all),
        "both_nonnull": len(both_nn),
        "gaz_null_state": sum(
            1 for z in ov_all if not gaz_st[z] and irs_st[z]
        ),
        "irs_null_state": sum(
            1 for z in ov_all if gaz_st[z] and not irs_st[z]
        ),
        "disagree_count": len(disagree),
        "disagree_sample": disagree[:5],
    }
    return summary, disagree


def _audit_spatial_albers(con: sqlite3.Connection) -> dict:
    zpop = {
        r[0]: r[1]
        for r in con.execute(
            "SELECT zip_code, population FROM acs5_2024 "
            "WHERE population IS NOT NULL"
        )
    }
    zgeoms = []
    for gid, gj in con.execute(
        "SELECT geo_id, geojson FROM census_shapes_zcta_2020 "
        "WHERE geojson IS NOT NULL"
    ):
        if gid.startswith(("32", "33", "34")):
            geom = transform(_albers_conus, shape(json.loads(gj)))
            if not geom.is_valid:
                geom = geom.buffer(0)
            zgeoms.append((gid, geom, geom.area))
    out = {}
    for name, pgeo in (("Orlando", "1253000"), ("Miami", "1245000")):
        gj = con.execute(
            "SELECT geojson FROM census_shapes_place_2024 WHERE geo_id=?",
            (pgeo,),
        ).fetchone()[0]
        ppop = con.execute(
            "SELECT population FROM acs5_place_2024 WHERE place_geoid=?",
            (pgeo,),
        ).fetchone()[0]
        pgeom = transform(_albers_conus, shape(json.loads(gj)))
        if not pgeom.is_valid:
            pgeom = pgeom.buffer(0)
        pos_pop = maj_pop = pos_n = maj_n = 0
        for zg, gg, ga in zgeoms:
            if not pgeom.intersects(gg):
                continue
            inter = pgeom.intersection(gg).area
            if inter > 0.0:
                pos_n += 1
                pos_pop += zpop.get(zg, 0)
                if ga > 0 and inter / ga >= 0.5:
                    maj_n += 1
                    maj_pop += zpop.get(zg, 0)
        out[name] = {
            "place_pop": ppop,
            "pos_area_zctas": pos_n,
            "pos_area_pop": pos_pop,
            "pos_area_pct_diff": round(100 * (pos_pop - ppop) / ppop, 1),
            "maj50_zctas": maj_n,
            "maj50_pop": maj_pop,
            "maj50_pct_diff": round(100 * (maj_pop - ppop) / ppop, 1),
        }
    return out


def _audit_independent_oracle(con: sqlite3.Connection, disagree: list) -> dict:
    plan = src_router.export_plan(con)
    hdr = plan["header"]
    rng_rows = list(src_router.export_rows(con, plan, "01001", "01005"))
    rng_zips = [r[0] for r in rng_rows]
    r01001 = dict(zip(hdr, rng_rows[0]))
    raw = con.execute(
        'SELECT population, "high_school+", "high_school+_moe" '
        'FROM acs5_2024 WHERE zip_code="01001"'
    ).fetchone()
    conf_z, conf_gaz_f, conf_irs_f = disagree[0]
    conf_row = dict(
        zip(hdr, next(src_router.export_rows(con, plan, conf_z, conf_z)))
    )
    st24 = con.execute(
        "SELECT percent_renters_state FROM acs5_state_2024 WHERE state_fips=?",
        (conf_gaz_f,),
    ).fetchone()[0]
    st15 = con.execute(
        "SELECT percent_renters_state FROM acs5_state_2015 WHERE state_fips=?",
        (conf_gaz_f,),
    ).fetchone()[0]
    return {
        "zip_csv_width": len(hdr),
        "range_endpoints_inclusive": (
            "01001" in rng_zips
            and "01005" in rng_zips
            and rng_zips == sorted(rng_zips)
        ),
        "delivered_01001_matches_raw_sql": (
            r01001["population_acs5_2024"] == raw[0]
            and r01001["high_school+_acs5_2024"] == raw[1]
            and r01001["high_school+_acs5_2024_moe"] == raw[2]
        ),
        "conflicting_state_key": {
            "zip": conf_z,
            "gaz_fips": conf_gaz_f,
            "irs_fips": conf_irs_f,
            "emitted_state": conf_row["state"],
            "st24_match": conf_row["percent_renters_state_acs5_2024"] == st24,
            "st15_match": conf_row["percent_renters_state_acs5_2015"] == st15,
        },
    }


class _Tables:  # pylint: disable=too-few-public-methods
    """Rows read straight from their tables, without the exporter's code."""

    def __init__(self, con: sqlite3.Connection):
        self.con = con
        self.columns = {}

    def value(self, column: str, key: str, state_fips: str, zip_level: bool):
        """What a CSV column should hold for a ZIP code or city."""
        metric, dataset, year, moe = CSV_COLUMN.match(column).groups()
        metric += moe or ""
        table = f"{dataset}_{year}" if zip_level else f"{dataset}_place_{year}"
        if metric not in self._names(table):
            table, key = f"{dataset}_state_{year}", state_fips
        row = self.con.execute(
            f'SELECT "{metric}" FROM "{table}" WHERE "{self._names(table)[0]}" = ?',
            (key,)).fetchone()
        return row[0] if row else None

    def _names(self, table: str) -> list:
        if table not in self.columns:
            self.columns[table] = [
                r[1] for r in self.con.execute(f'PRAGMA table_info("{table}")')]
        return self.columns[table]


def _audit_edge_cases(con: sqlite3.Connection) -> dict:
    """Compare every data column of nine unusual rows with its own table."""
    tables = _Tables(con)
    plan = src_router.export_plan(con)
    cities = src_router.city_export_plan(con, include_311=False)
    runs = [(why, True, plan["header"],
             list(src_router.export_rows(con, plan, *ends)), ends)
            for why, ends in EDGE_ZIPS]
    wanted = {key for _, key in EDGE_PLACES}
    found = {r[0]: r for r in src_router.city_export_rows(con, cities)
             if r[0] in wanted}
    runs += [(why, False, cities["header"], [found[key]], (key, key))
             for why, key in EDGE_PLACES]
    cases = []
    for why, zip_level, header, rows, ends in runs:
        compared = wrong = 0
        for row in rows:
            record = dict(zip(header, row))
            fips = catalog.USPS_TO_FIPS.get(record["state"])
            for column in filter(CSV_COLUMN.match, header):
                compared += 1
                wrong += record[column] != tables.value(
                    column, row[0], fips, zip_level)
        cases.append({
            "case": why, "first": ends[0], "last": ends[1], "rows": len(rows),
            "ends_included": (rows[0][0], rows[-1][0]) == ends,
            "values_compared": compared, "mismatches": wrong})
    return {"passed": sum(c["ends_included"] and not c["mismatches"]
                          for c in cases), "of": len(cases), "cases": cases}


def _audit_zip_keys(con: sqlite3.Connection) -> dict:
    """How the 5-digit keys of the three ZIP-level sources overlap."""
    keys = {"acs5": set(), "irs_soi": set(), "census_geo": set()}
    for table, dataset in con.execute(
            "SELECT table_name, dataset FROM source_imports "
            "WHERE geo IN ('zcta', 'zip') AND dataset != 'census_shapes'"):
        keys[dataset] |= {r[0] for r in con.execute(f'SELECT zip_code FROM "{table}"')}
    acs, irs, gaz = keys["acs5"], keys["irs_soi"], keys["census_geo"]
    return {
        "union": len(acs | irs | gaz), "acs": len(acs), "irs": len(irs),
        "gazetteer": len(gaz), "all_three": len(acs & irs & gaz),
        "acs_and_gazetteer_only": len((acs & gaz) - irs),
        "irs_and_gazetteer_only": len((irs & gaz) - acs),
        "acs_and_irs_only": len((acs & irs) - gaz),
        "irs_only": len(irs - acs - gaz), "acs_only": len(acs - irs - gaz),
        "gazetteer_only": len(gaz - acs - irs), "irs_without_acs": len(irs - acs),
    }


def main() -> None:
    """Run extended Round 3 ACS/IRS/Spatial/Oracle verification suite."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", required=True)
    parser.add_argument("--out", required=True)
    args = parser.parse_args()

    con = sqlite3.connect(args.db)
    ov_summary, disagree = _audit_state_overlap(con)
    result = {
        "irs_all_years": _audit_irs_20yr(con),
        "zip_keys": _audit_zip_keys(con),
        "state_overlap_audit": ov_summary,
        "spatial_albers_audit": _audit_spatial_albers(con),
        "independent_csv_oracle": _audit_independent_oracle(con, disagree),
        "csv_edge_cases": _audit_edge_cases(con),
    }
    Path(args.out).write_text(json.dumps(result, indent=2), encoding="utf-8")
    con.close()


if __name__ == "__main__":
    main()
