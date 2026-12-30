"""
Where each primary-source value is published, for links next to it: the ACS
table on data.census.gov filtered to the place (it shows "value" metrics
exactly; computed ones from the variables in their formula), or the file
we imported (IRS SOI, Census Gazetteer and boundary files).
"""

import functools
import json
from pathlib import Path

from .. import map_catalog
from . import catalog

PUBLISHED_PATH = Path(__file__).resolve().parent / "acs_published.json"

# 860XX00US<ZCTA> finds both the 2010 ZCTAs (ACS 2011-2020) and the 2020
# ones (2021+) on data.census.gov. The "all" geographies select every place
# of a level (too many to show: the page offers the table as a download).
# {product}: ACSDT5Y for detailed (B, C), ACSST5Y for subject (S) and
# ACSDP5Y for data profile (DP) tables.
ACS_TABLE_URL = "https://data.census.gov/table/{product}{year}.{table}?g={geo}"
ACS_GEO = {"zip": "860XX00US{id}", "city": "160XX00US{id}",
           "county": "0500000US{id}", "state": "0400000US{id}"}
ACS_ALL = {"zip": "010XX00US$8600000", "city": "010XX00US$1600000",
           "county": "010XX00US$0500000", "state": "010XX00US$0400000"}

IRS_FORMULAS = {
    "returns": "N1",
    "avg_agi": "A00100 × 1,000 ÷ N1",
    "avg_wages": "A00200 × 1,000 ÷ N00200",
    "pct_returns_with_wages": "N00200 ÷ N1 × 100",
    "avg_taxable_interest": "A00300 × 1,000 ÷ N00300",
    "pct_returns_with_taxable_interest": "N00300 ÷ N1 × 100",
    "avg_dividends": "A00600 × 1,000 ÷ N00600",
    "pct_returns_with_dividends": "N00600 ÷ N1 × 100",
}
SQ_MI = "÷ 2,589,988.11 (square meters per square mile)"
SHAPES_FORMULAS = {"land_area": f"ALAND {SQ_MI}",
                   "water_area": f"AWATER {SQ_MI}"}
DENSITY = {"num": ["B01003_001"], "kind": "density"}


@functools.lru_cache(maxsize=1)
def _acs_spec() -> dict:
    return catalog.acs_metrics()


@functools.lru_cache(maxsize=1)
def published() -> dict:
    """
    Computed ACS metrics the Census Bureau also publishes as is, in a
    subject or profile table row: {metric: {table, row, years}} (years the
    published value equals ours for every place; see acs_published.json).
    """
    with open(PUBLISHED_PATH, "r", encoding="utf-8") as f:
        metrics = json.load(f)["metrics"]
    return {m: {"table": v["table"], "row": v["row"],
                "years": sorted(int(y) for y in v["years"])}
            for m, v in metrics.items()}


def _sum(variables: list) -> str:
    """ "a + b - c" of variables; a leading "-" subtracts one."""
    text = ""
    for i, v in enumerate(variables):
        sign = " − " if v.startswith("-") else (" + " if i else "")
        text += (sign.lstrip() if i == 0 and v.startswith("-") else sign) \
            + v.lstrip("-")
    return f"({text})" if len(variables) > 1 else text


def acs_formula(column: str):
    """(formula, [tables], exact) of an ACS metric column."""
    spec = DENSITY if column == "population_density" \
        else _acs_spec().get(column)
    if not spec or not spec.get("num"):
        return None, [], False
    num, den = spec["num"], spec.get("den") or []
    tables = list(dict.fromkeys(v.lstrip("-").split("_")[0]
                                for v in num + den))
    kind = spec.get("kind")
    if kind == "density":
        return f"{num[0]} ÷ land area (sq mi)", tables, False
    if kind in ("percent", "ratio_percent"):
        return f"{_sum(num)} ÷ {_sum(den)} × 100", tables, False
    if kind == "ratio":
        return f"{_sum(num)} ÷ {_sum(den)}", tables, False
    return _sum(num).strip("()"), tables, kind == "value"


def formula(dataset: str, column: str):
    """(formula, [ACS tables], exact) behind a primary-source column."""
    if dataset == "acs5":
        return acs_formula(column)
    if dataset == "irs_soi":
        return IRS_FORMULAS.get(column.removesuffix("_state")), [], False
    if dataset == "census_shapes":
        return SHAPES_FORMULAS.get(column), [], False
    return None, [], True


def templates(imports: list, level_geos: dict) -> dict:
    """
    What pages need to link any value to its source: the data.census.gov
    table URL with the geography ids of one or all places of a level, and
    the URL of every imported file by "<dataset>:<level>" and year.
    """
    geo_level = {(dataset, geo): level
                 for dataset, levels in level_geos.items()
                 for level, geo in levels.items()}
    files = {}
    for r in imports:
        level = geo_level.get((r["dataset"], r["geo"]))
        if level and r["dataset"] != "acs5" and r["source_url"]:
            files.setdefault(f"{r['dataset']}:{level}", {})[
                str(r["year"])] = r["source_url"]
    return {"acs_table": ACS_TABLE_URL, "acs_geo": ACS_GEO,
            "acs_all": ACS_ALL, "files": files}


def describe(m: dict, levels) -> dict:
    """{level: {source, formula, tables, exact}} of a map catalog metric."""
    out = {}
    for level in levels:
        dataset = m["datasets"].get(level)
        if dataset:
            text, tables, exact = formula(
                dataset, map_catalog.column_at(m, level))
            out[level] = {"source": dataset, "formula": text,
                          "tables": tables, "exact": exact}
            if m["id"] == "population_density":
                out[level]["land"] = "census_geo" if level == "zip" \
                    else "census_shapes"
            if dataset == "acs5" and m["column"] in published():
                out[level]["published"] = published()[m["column"]]
    return out
