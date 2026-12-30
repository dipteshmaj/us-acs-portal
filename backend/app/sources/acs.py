"""
American Community Survey (ACS) 5-year estimates.

Years 2021+ come from the Census Bureau's table-based summary files (bulk
downloads, no API key). Each table file covers every geography, so it is
streamed and only ZCTA (GEO_ID 860Z200US.....), county (0500000US.....) and
state (0400000US..) rows are kept. Earlier years (2011-2020) need the Census
Data API and a free key.

Metric formulas live in acs_metrics.json (see catalog.acs_metrics); each is a
value, sum, percent (a proportion), ratio or ratio_percent of ACS variables
written TABLE_ROW (e.g. B19013_001). Margins of error (90%) are propagated
with the Census Bureau's standard approximations for sums, proportions and
ratios.
"""

import logging
import math
from array import array

import httpx

from . import fetch
from .catalog import STATE_FIPS

logger = logging.getLogger(__name__)

BULK_URL = (
    "https://www2.census.gov/programs-surveys/acs/summary_file/{year}/"
    "table-based-SF/data/5YRData/acsdt5y{year}-{table}.dat"
)
API_URL = "https://api.census.gov/data/{year}/acs/acs5"
GROUPS_URL = "https://api.census.gov/data/{year}/acs/acs5/groups/{table}.json"
FIRST_BULK_YEAR = 2021
FIRST_API_YEAR = 2011
ZCTA_PREFIX = "860Z200US"
PLACE_PREFIX = "1600000US"
STATE_PREFIX = "0400000US"
COUNTY_PREFIX = "0500000US"
NAN = float("nan")
API_VARS_PER_CALL = 24      # x2 (estimate + MOE) stays under the 50 limit


def _terms(names) -> list:
    """["B1_001", "-B1_002"] -> [(1, "B1_001"), (-1, "B1_002")]."""
    return [(-1, n[1:]) if n.startswith("-") else (1, n) for n in names]


def variables(metrics: dict) -> set:
    """All ACS variables (TABLE_ROW) used by the metric formulas."""
    names = set()
    for m in metrics.values():
        cols = m.get("num", []) + m.get("den", []) + m.get("moe_complement", [])
        for _, var in _terms(cols):
            names.add(var)
    return names


def parse_estimate(text) -> float:
    """Summary-file estimate; negative sentinels (no data) become NaN."""
    if text is None or str(text).strip() == "":
        return NAN
    value = float(text)
    return NAN if value <= -100000000 else value


def parse_moe(text) -> float:
    """MOE; -555555555 means 'controlled, exact' (0); other sentinels NaN."""
    if text is None or str(text).strip() == "":
        return NAN
    value = float(text)
    if value == -555555555:
        return 0.0
    return NAN if value < 0 else value


def evaluate(metric: dict, est, moe):
    """Apply one formula; est/moe map a variable to a float. -> (e, m)."""
    def total(terms, prune_zeros: bool = False):
        e = m2 = 0.0
        zero_max_m = 0.0
        has_zero = False
        for sign, var in terms:
            v_e = est(var)
            v_m = moe(var)
            e += sign * v_e
            if prune_zeros and v_e == 0.0:
                if math.isnan(v_m):
                    m2 = NAN
                elif not has_zero or v_m > zero_max_m:
                    zero_max_m = v_m
                    has_zero = True
            else:
                m2 += v_m ** 2
        if prune_zeros and has_zero:
            m2 += zero_max_m ** 2
        return e, math.sqrt(m2)

    kind = metric["kind"]
    num_terms = _terms(metric["num"])
    num_e, num_m = total(num_terms, prune_zeros=len(num_terms) > 1)
    if kind in ("value", "sum"):
        return num_e, num_m
    den_terms = _terms(metric["den"])
    den_e, den_m = total(den_terms, prune_zeros=len(den_terms) > 1)
    if math.isnan(den_e) or den_e == 0:
        return NAN, NAN
    r = num_e / den_e
    comp_vars = metric.get("moe_complement")
    if kind == "percent" and comp_vars:
        # Complement q = L / Y has identical variance Var(1 - q) = Var(q)
        # while avoiding severe omitted-covariance inflation across majority cells.
        comp_terms = _terms(comp_vars)
        comp_e, comp_m = total(comp_terms, prune_zeros=len(comp_terms) > 1)
        q = comp_e / den_e
        under = comp_m ** 2 - q ** 2 * den_m ** 2
        if under < 0:
            under = comp_m ** 2 + q ** 2 * den_m ** 2
        m = math.sqrt(under) / den_e
        return 100 * r, 100 * m
    under = num_m ** 2 - r ** 2 * den_m ** 2
    if kind != "percent" or under < 0:
        under = num_m ** 2 + r ** 2 * den_m ** 2
    m = math.sqrt(under) / den_e
    if kind in ("percent", "ratio_percent"):
        return 100 * r, 100 * m
    return r, m


def _clean(value, kind):
    if value is None or math.isnan(value):
        return None
    if kind in ("value", "sum"):
        return int(value) if float(value).is_integer() else round(value, 2)
    return round(value, 2)


class Values:
    """Estimates and MOEs of the needed variables for a list of geographies."""

    def __init__(self, geos: list):
        self.geos = geos
        self.index = {g: i for i, g in enumerate(geos)}
        self.est = {}
        self.moe = {}

    def column(self, var: str):
        """Arrays (estimate, MOE) for a variable, created on first use."""
        if var not in self.est:
            self.est[var] = array("d", [NAN]) * len(self.geos)
            self.moe[var] = array("d", [NAN]) * len(self.geos)
        return self.est[var], self.moe[var]

    def rows(self, metrics: dict, key_extra=None) -> list:
        """One row per geography: [geo, (extra...), metric, moe, ...]."""
        out = []
        for i, geo in enumerate(self.geos):
            def est(var, i=i):
                col = self.est.get(var)
                return col[i] if col is not None else NAN

            def moe(var, i=i):
                col = self.moe.get(var)
                return col[i] if col is not None else NAN

            row = [geo] + (key_extra(geo) if key_extra else [])
            for m in metrics.values():
                e, mo = evaluate(m, est, moe)
                row += [_clean(e, m["kind"]), _clean(mo, m["kind"])]
            out.append(row)
        return out


def _split_metrics(metrics: dict):
    zcta = {n: m for n, m in metrics.items()
            if m.get("geo", "zcta") != "state"}
    state = {n: m for n, m in metrics.items() if m.get("geo") == "state"}
    return zcta, state


def _tables(metrics: dict) -> dict:
    """{table: sorted rows} for the variables used by the metrics."""
    tables = {}
    for var in variables(metrics):
        table, row = var.split("_")
        tables.setdefault(table, set()).add(row)
    return {t: sorted(r) for t, r in sorted(tables.items())}


def _add_population_density(columns, rows, land_area):
    """Append population_density (+ MOE) = population / land area."""
    if not land_area or "population" not in [c for c, _ in columns]:
        return
    i_pop = [c for c, _ in columns].index("population")
    columns += [("population_density", "NUMERIC"),
                ("population_density_moe", "NUMERIC")]
    for row in rows:
        land = land_area.get(row[0])
        pop, pop_moe = row[i_pop], row[i_pop + 1]
        if land and pop is not None:
            row.append(round(pop / land, 2))
            row.append(round(pop_moe / land, 2) if pop_moe is not None
                       else None)
        else:
            row += [None, None]


def _level_table(key, extra, vals, metrics, land, key_extra=None):
    columns = [(key, "TEXT")] + extra
    for name in metrics:
        columns += [(name, "NUMERIC"), (f"{name}_moe", "NUMERIC")]
    rows = vals.rows(metrics, key_extra) if vals else []
    _add_population_density(columns, rows, land)
    return columns, rows


def _result(vals: dict, metrics: dict, land: dict, url: str) -> dict:
    """
    Tables per level: ZCTAs, places (cities) and counties get every
    ZCTA-level metric; states get those too plus the "_state" metrics.
    """
    zcta_m, state_m = _split_metrics(metrics)
    state_name = [("state", "TEXT")]
    return {
        "zcta": _level_table("zip_code", [], vals.get("zcta"), zcta_m,
                             land.get("zcta")),
        "place": _level_table(
            "place_geoid", state_name, vals.get("place"), zcta_m,
            land.get("place"), key_extra=lambda g: [STATE_FIPS.get(g[:2])]),
        "county": _level_table(
            "county_fips", state_name, vals.get("county"), zcta_m,
            land.get("county"), key_extra=lambda g: [STATE_FIPS.get(g[:2])]),
        "state": _level_table(
            "state_fips", state_name, vals.get("state"),
            {**zcta_m, **state_m}, land.get("state"),
            key_extra=lambda g: [STATE_FIPS.get(g)]),
        "url": url,
    }


PREFIXES = {"zcta": ZCTA_PREFIX, "place": PLACE_PREFIX,
            "county": COUNTY_PREFIX, "state": STATE_PREFIX}


def build_bulk(year: int, metrics: dict, land=None,
               get_lines=fetch.get_lines, levels=None) -> dict:
    """
    One ACS year from the table-based summary files.
    -> {"zcta"|"place"|"county"|"state": (columns, rows), "url": url pattern}.
    `land` maps level -> {geo id: land area (sq mi)} for population density.
    """
    active = {k: v for k, v in PREFIXES.items()
              if levels is None or k in levels}
    vals = None
    for table, rows_needed in _tables(metrics).items():
        url = BULK_URL.format(year=year, table=table.lower())
        try:
            lines = get_lines(
                url, keep=lambda ln: ln.startswith(tuple(active.values())),
            )
        except httpx.HTTPStatusError as e:
            if e.response.status_code != 404:
                raise
            # e.g. 2021 has no race-iterated B25077x files: leave those
            # metrics empty for the year instead of failing it.
            logger.warning("ACS %s: %s not published, skipped", year, table)
            continue
        header = [h.strip() for h in lines[0].split("|")]
        if vals is None:
            geos = [line.split("|", 1)[0] for line in lines[1:]]
            vals = {level: Values(sorted(g[len(prefix):] for g in geos
                                         if g.startswith(prefix)))
                    for level, prefix in active.items()}
        by_prefix = {prefix: vals[level] for level, prefix in active.items()}
        targets = []
        for row in rows_needed:
            var = f"{table}_{row}"
            e_name, m_name = f"{table}_E{row}", f"{table}_M{row}"
            if e_name not in header:
                logger.warning("ACS %s: %s not in %s", year, e_name, url)
                continue
            i_m = header.index(m_name) if m_name in header else None
            targets.append((var, header.index(e_name), i_m))
        columns = {
            prefix: [(i_e, i_m) + level_vals.column(var)
                     for var, i_e, i_m in targets]
            for prefix, level_vals in by_prefix.items()
        }
        for line in lines[1:]:
            p = line.split("|")
            prefix = p[0][:9]   # every prefix is 9 characters long
            level_vals = by_prefix.get(prefix)
            i = level_vals.index.get(p[0][9:]) if level_vals else None
            if i is None:
                continue
            for i_e, i_m, est, mo in columns[prefix]:
                est[i] = parse_estimate(p[i_e])
                mo[i] = parse_moe(p[i_m]) if i_m is not None else NAN
        logger.info("ACS %s: read %s (%d rows)", year, table, len(lines) - 1)
    pattern = BULK_URL.format(year=year, table="<table>")
    return _result(vals or {}, metrics, land or {}, pattern)


def build_api(year: int, metrics: dict, key: str, get_json,
              land=None, levels=None) -> dict:
    """
    One ACS year from the Census Data API (needs a key); same result as
    build_bulk. get_json(url, params) -> parsed JSON. Tables and variables
    a year doesn't have (checked via the keyless groups metadata, which
    answers 404 for a table not published that year) are skipped.
    """
    wanted = sorted(variables(metrics))
    present = set()
    for table in sorted({v.split("_")[0] for v in wanted}):
        try:
            groups = get_json(GROUPS_URL.format(year=year, table=table), {})
        except httpx.HTTPStatusError as e:
            if e.response.status_code != 404:
                raise
            # e.g. C16001 starts in 2016: leave its metrics empty that year
            logger.warning("ACS %s: %s not published, skipped", year, table)
            continue
        present |= {k[:-1] for k in groups.get("variables", {})
                    if k.endswith("E")}
    wanted = [v for v in wanted if v in present]
    zcta_for = {"for": "zip code tabulation area:*"}
    if year <= 2019:
        zcta_for["in"] = "state:*"
    geo_requests = {
        "zcta": (zcta_for,
                 lambda h, r: r[h.index("zip code tabulation area")]),
        "place": ({"for": "place:*", "in": "state:*"},
                  lambda h, r: r[h.index("state")] + r[h.index("place")]),
        "county": ({"for": "county:*", "in": "state:*"},
                   lambda h, r: r[h.index("state")] + r[h.index("county")]),
        "state": ({"for": "state:*"}, lambda h, r: r[h.index("state")]),
    }
    vals = {}
    for level, (geo_params, geo_id) in geo_requests.items():
        if levels is not None and level not in levels:
            continue
        merged = {}
        for start in range(0, len(wanted), API_VARS_PER_CALL):
            chunk = wanted[start:start + API_VARS_PER_CALL]
            get = ",".join(f"{v}E,{v}M" for v in chunk)
            data = get_json(API_URL.format(year=year),
                            {"get": get, "key": key, **geo_params})
            header = data[0]
            for r in data[1:]:
                merged.setdefault(geo_id(header, r), {}).update(zip(header, r))
        level_vals = Values(sorted(merged))
        for var in wanted:
            est, mo = level_vals.column(var)
            for geo, i in level_vals.index.items():
                est[i] = parse_estimate(merged[geo].get(f"{var}E"))
                mo[i] = parse_moe(merged[geo].get(f"{var}M"))
        vals[level] = level_vals
    return _result(vals, metrics, land or {}, API_URL.format(year=year))
