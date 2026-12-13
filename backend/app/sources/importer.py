"""
Import primary-source datasets (Census Gazetteer, ACS 5-year, IRS SOI) into
the portal database, one table per dataset and year (see catalog.py).

    cd backend
    python -m app.sources.importer                 # import every missing year
    python -m app.sources.importer --list          # show imported tables
    python -m app.sources.importer --dataset acs5 --year 2024 --force

The scheduler also runs import_missing() monthly to pick up new releases.
ACS years before 2021 come from the Census Data API, which needs a free key
(https://api.census.gov/data/key_signup.html) in US_CENSUS_API_KEY or
census.api_key in backend/config.yaml.
"""

import argparse
import logging
import os
import re
from datetime import datetime, timezone

import httpx

from .. import auth
from ..database import get_db
from . import acs, catalog, census_geo, census_shapes, fetch, irs, store

logger = logging.getLogger(__name__)
_KEY_PARAM = re.compile(r"key=[^&\s\"']+")


class _HideApiKey(logging.Filter):  # pylint: disable=too-few-public-methods
    """httpx logs every request URL; the Census API key is a URL parameter."""

    def filter(self, record):
        if isinstance(record.args, tuple):
            record.args = tuple(
                _KEY_PARAM.sub("key=<hidden>", str(a))
                if isinstance(a, (str, httpx.URL)) else a
                for a in record.args)
        return True


logging.getLogger("httpx").addFilter(_HideApiKey())


def census_api_key() -> str:
    """Census Data API key from the environment or config.yaml (or '')."""
    return (os.environ.get("US_CENSUS_API_KEY")
            or (auth.config().get("census") or {}).get("api_key", ""))


def api_get_json(url: str, params: dict):
    r = httpx.get(url, params=params, headers=fetch.HEADERS,
                  timeout=fetch.TIMEOUT)
    if r.status_code != 200:
        # httpx's own message holds the full URL, API key included.
        raise httpx.HTTPStatusError(f"HTTP {r.status_code} from {url}",
                                    request=r.request, response=r)
    return r.json()


def candidates(dataset: str, now_year: int, api_key: str) -> list:
    """Years that may exist for a dataset."""
    if dataset == "census_geo":
        return list(census_geo.YEARS)
    if dataset == "census_shapes":
        return list(census_shapes.YEARS)
    if dataset == "irs_soi":
        return irs.candidate_years(now_year)
    first = acs.FIRST_API_YEAR if api_key else acs.FIRST_BULK_YEAR
    return list(range(first, now_year))


def is_published(dataset: str, year: int, api_key: str) -> bool:
    """Whether a year can be downloaded now."""
    if dataset == "census_geo":
        return True
    if dataset == "census_shapes":
        return fetch.exists(census_shapes.published_url(year))
    if dataset == "irs_soi":
        return fetch.exists(irs.url_for(year))
    if year >= acs.FIRST_BULK_YEAR:
        return fetch.exists(acs.BULK_URL.format(year=year, table="b01003"))
    return bool(api_key)


def land_areas(conn, year: int) -> dict:
    """
    {level: {geo id: land area (sq mi)}} for one ACS year. ZCTAs use the
    Gazetteer of that decade's ZCTA definitions (ACS 2011-2020: 2010 ZCTAs,
    2021+: 2020 ZCTAs), else the newest imported; counties and states the
    newest boundary files.
    """
    gazetteers = {r["year"]: r["table_name"] for r in store.imports(conn)
                  if r["dataset"] == "census_geo" and r["geo"] == "zcta"}
    tables = {
        "zcta": gazetteers.get((year - 1) // 10 * 10)
        or store.latest_table(conn, "census_geo", "zcta"),
        "place": store.latest_table(conn, "census_shapes", "place"),
        "county": store.latest_table(conn, "census_shapes", "county"),
        "state": store.latest_table(conn, "census_shapes", "state"),
    }
    land = {}
    for level, table in tables.items():
        key = "zip_code" if level == "zcta" else "geo_id"
        land[level] = dict(conn.execute(
            f'SELECT {key}, land_area FROM "{table}"').fetchall()
        ) if table else {}
    return land


def _save(conn, dataset, year, geo, table, columns, rows, url):
    store.replace_table(conn, table, columns, rows)
    store.record_import(conn, dataset, year, geo, table, len(rows), url)
    logger.info("Imported %s (%d rows) from %s", table, len(rows), url)
    return table, len(rows)


def import_year(conn, dataset: str, year: int, api_key: str = "",
                geo: str = None) -> list:
    """Download, parse and store one dataset year. -> [(table, rows)]."""
    if dataset == "census_geo":
        columns, rows, url = census_geo.build(year)
        return [_save(conn, dataset, year, "zcta", f"census_geo_{year}",
                      columns, rows, url)]
    if dataset == "census_shapes":
        levels = (geo,) if geo else None
        return [_save(conn, dataset, year, level,
                      f"census_shapes_{level}_{year}", columns, rows, url)
                for level, (columns, rows, url)
                in census_shapes.build(year, levels=levels).items()]
    if dataset == "irs_soi":
        zips, states, url = irs.build(year)
        saved = [_save(conn, dataset, year, "zip", f"irs_soi_{year}",
                       irs.ZIP_COLUMNS, zips, url)]
        if states:  # 2005-2008 files have no state totals
            saved.append(_save(conn, dataset, year, "state",
                               f"irs_soi_state_{year}", irs.STATE_COLUMNS,
                               states, url))
        return saved
    metrics = catalog.acs_metrics()
    land = land_areas(conn, year)
    levels = (geo,) if geo else None
    if year >= acs.FIRST_BULK_YEAR:
        result = acs.build_bulk(year, metrics, land, levels=levels)
    else:
        result = acs.build_api(year, metrics, api_key, api_get_json, land,
                               levels=levels)
    tables = {"zcta": f"acs5_{year}", "place": f"acs5_place_{year}",
              "county": f"acs5_county_{year}", "state": f"acs5_state_{year}"}
    return [_save(conn, dataset, year, level, table, *result[level],
                  result["url"])
            for level, table in tables.items()
            if levels is None or level in levels]


def import_missing(datasets=None, years=None, force=False,
                   geo: str = None) -> list:
    """Import every published dataset year not imported yet."""
    now_year = datetime.now(timezone.utc).year
    api_key = census_api_key()
    conn = get_db()
    try:
        store.backfill_columns(conn)
        done = {(r["dataset"], r["year"]) for r in store.imports(conn)
                if geo is None or r["geo"] == geo}
        results = []
        for dataset in datasets or catalog.DATASET_ORDER:
            for year in candidates(dataset, now_year, api_key):
                if years and year not in years:
                    continue
                if (dataset, year) in done and not force:
                    continue
                if not is_published(dataset, year, api_key):
                    continue
                try:
                    tables = import_year(conn, dataset, year, api_key, geo=geo) \
                        if geo else import_year(conn, dataset, year, api_key)
                    results.append({"dataset": dataset, "year": year,
                                    "tables": tables})
                except Exception as e:  # keep importing the other years
                    logger.error("Import of %s %s failed: %s", dataset,
                                 year, e, exc_info=True)
                    results.append({"dataset": dataset, "year": year,
                                    "error": str(e)})
        return results
    finally:
        conn.close()


def main(argv=None) -> None:
    """Command-line entry point."""
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    parser.add_argument("--dataset", action="append",
                        choices=catalog.DATASET_ORDER)
    parser.add_argument("--year", action="append", type=int)
    parser.add_argument("--geo", help="import only one geography (e.g. place)")
    parser.add_argument("--force", action="store_true",
                        help="re-import years that are already imported")
    parser.add_argument("--list", action="store_true",
                        help="show imported tables and exit")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s %(name)s %(levelname)s "
                               "%(message)s")
    if args.list:
        conn = get_db()
        try:
            for r in store.imports(conn):
                print(f"{r['table_name']:24s} {r['rows']:>7} rows  "
                      f"{r['imported_at'][:19]}  {r['source_url']}")
        finally:
            conn.close()
        return
    for result in import_missing(args.dataset, args.year, args.force,
                                 geo=args.geo):
        print(result)


if __name__ == "__main__":
    main()
