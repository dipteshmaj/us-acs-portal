"""Primary-source data (Census Bureau, IRS): catalog and CSV export."""

import csv
import io
import json
import re
import zipfile

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import FileResponse, Response, StreamingResponse

from .. import database
from ..database import get_db
from ..sources import catalog, store
from ..sources.three11 import export_rows as three11_export
from ..sources.three11 import queries as three11_queries
from .locations import require_export_access

router = APIRouter(prefix="/api", tags=["sources"])

# Per-table geography columns; exported once as state/county_fips instead.
GEO_ATTRS = {"state", "state_fips", "county_fips"}


def _acs_moe_method(metric: dict) -> str:
    """Classify the 90% MOE propagation method for an ACS metric."""
    kind = metric["kind"]
    if kind == "value":
        return "published"
    if kind == "sum":
        return "approx_sum_pruned"
    if kind == "percent":
        if metric.get("moe_complement"):
            return "approx_complement_pruned"
        return "approx_proportion_pruned"
    return "approx_ratio_pruned"


def _acs_tables(metric: dict) -> list:
    cols = (
        metric.get("num", [])
        + metric.get("den", [])
        + metric.get("moe_complement", [])
    )
    return sorted({c.lstrip("-").split("_", 1)[0] for c in cols})


@router.get("/sources")
def list_sources():
    """Imported datasets/years, metric definitions, mapping, attribution."""
    conn = get_db()
    try:
        imports = store.imports(conn)
    finally:
        conn.close()
    acs = catalog.acs_metrics()
    used_api = any("api.census.gov" in (r["source_url"] or "")
                   for r in imports)
    metric_details = {
        name: {
            "label": m.get("label", ""),
            "kind": m["kind"],
            "geo": m.get("geo", "zcta"),
            "moe_method": _acs_moe_method(m),
            "tables": _acs_tables(m),
        }
        for name, m in acs.items()
    }
    metric_details["population_density"] = {
        "label": "Population per square mile of land area (B01003 / Gazetteer or Cartographic land area)",
        "kind": "derived_density",
        "geo": "zcta",
        "moe_method": "linear_area_scale",
        "tables": ["B01003"],
    }
    return {
        "datasets": [
            {"dataset": d, "name": catalog.DATASETS[d],
             "years": sorted({r["year"] for r in imports
                              if r["dataset"] == d})}
            for d in catalog.DATASET_ORDER
        ],
        "imports": imports,
        "metrics": {
            "census_geo": catalog.CENSUS_GEO_METRICS,
            "acs5": {n: m.get("label", "") for n, m in acs.items()},
            "irs_soi": catalog.IRS_METRICS,
        },
        "acs_metric_details": metric_details,
        "comparability_notes": {
            "zcta_boundary_transition": (
                "ACS 2011-2020 use 2010 ZCTAs (Census Data API); "
                "ACS 2021-2024 use 2020 ZCTAs (table-based summary files)."
            ),
            "population_density_area_basis": (
                "All years divide population by 2024 Gazetteer (2020 ZCTAs) "
                "or 2024 Cartographic Boundary land area (NULL for retired "
                "geographies such as legacy Connecticut counties 2011-2021)."
            ),
            "currency_basis": (
                "ACS monetary indicators are nominal final-year dollars; "
                "IRS SOI monetary amounts are nominal tax-year dollars."
            ),
            "state_assignment_precedence": (
                "ZIP CSV rows assign one static state via precedence "
                "census_geo -> irs_soi -> acs5."
            ),
            "irs_2006_suppression": (
                "IRS 2006 has 42.95% NULL avg_agi due to bracket-cell "
                "suppression propagation; 2008 omits 9,646 lower-AGI ZIPs."
            ),
        },
        "city_data_mapping": {
            col: {"dataset": d, "year": y, "column": c}
            for col, (d, y, c) in catalog.city_data_mapping().items()
        },
        "city_data_unmapped": {
            "cost_of_living_index":
                "city-data.com's own index; no public source",
            **catalog.acs_unmapped(),
        },
        "attribution": catalog.ATTRIBUTION
        + ([catalog.CENSUS_API_NOTICE] if used_api else []),
    }


def export_plan(conn, read_only: bool = False) -> dict:
    """
    Which tables and columns the export reads, in output order: datasets in
    catalog order, ZIP-level then state-level metrics, each metric's years
    ascending, every estimate followed by its margin of error.
    """
    imports = store.imports(conn, read_only=read_only)
    rank = {d: i for i, d in enumerate(catalog.DATASET_ORDER)}
    # ZIP-level tables, plus state tables for city-data.com's "_state"
    # comparison columns (county tables and map outlines aren't exported).
    zip_tables = [r for r in imports if r["geo"] in ("zcta", "zip")
                  and r["dataset"] != "census_shapes"]
    state_tables = [r for r in imports if r["geo"] == "state"
                    and r["dataset"] in ("acs5", "irs_soi")]
    metric_rank = {}
    entries = []
    for level, tables in ((0, zip_tables), (1, state_tables)):
        for ti, r in sorted(enumerate(tables), key=lambda t: -t[1]["year"]):
            for ci, col in enumerate(store.table_columns(conn,
                                                         r["table_name"])):
                if ci == 0 or col in GEO_ATTRS:
                    continue
                moe = col.endswith("_moe")
                base = col[:-4] if moe else col
                if level == 1 and not base.endswith("_state"):
                    continue
                key = (r["dataset"], level, base)
                metric_rank.setdefault(key, len(metric_rank))
                name = f"{base}_{r['dataset']}_{r['year']}"
                entries.append((
                    (rank[r["dataset"]], level, metric_rank[key],
                     r["year"], moe),
                    level, ti, ci, name + ("_moe" if moe else ""),
                ))
    entries.sort()

    def geo_col(name, tables, dataset_order):
        found = []
        for ti, r in enumerate(tables):
            cols = store.table_columns(conn, r["table_name"])
            if name in cols:
                found.append((dataset_order.index(r["dataset"]),
                              -r["year"], ti, cols.index(name)))
        return [(f[2], f[3]) for f in sorted(found)]

    state_rows = []
    for r in state_tables:
        rows = conn.execute(f'SELECT * FROM "{r["table_name"]}"').fetchall()
        state_rows.append({row[0]: row for row in rows})
    return {
        "zip_tables": [r["table_name"] for r in zip_tables],
        "state_rows": state_rows,
        "columns": [(level, ti, ci) for _, level, ti, ci, _ in entries],
        "header": ["zip_code", "state", "county_fips"]
        + [name for *_, name in entries],
        "state_fips_from": geo_col("state_fips", zip_tables,
                                   ["census_geo", "irs_soi", "acs5"]),
        "county_from": geo_col("county_fips", zip_tables, ["census_geo"]),
    }


def export_rows(conn, plan: dict, start: str, end: str):
    """Merge the sorted per-table ZIP rows into one row per ZIP code."""
    cursors = [
        conn.execute(f'SELECT * FROM "{t}" WHERE zip_code BETWEEN ? AND ? '
                     "ORDER BY zip_code", (start, end))
        for t in plan["zip_tables"]
    ]
    heads = [next(c, None) for c in cursors]

    def first(current, sources):
        for ti, ci in sources:
            if current[ti] is not None and current[ti][ci] is not None:
                return current[ti][ci]
        return None

    while any(h is not None for h in heads):
        zip_code = min(h[0] for h in heads if h is not None)
        current = [None] * len(heads)
        for i, h in enumerate(heads):
            if h is not None and h[0] == zip_code:
                current[i] = h
                heads[i] = next(cursors[i], None)
        fips = first(current, plan["state_fips_from"])
        row = [zip_code, catalog.STATE_FIPS.get(fips),
               first(current, plan["county_from"])]
        for level, ti, ci in plan["columns"]:
            if level == 0:
                src = current[ti]
            else:
                src = plan["state_rows"][ti].get(fips)
            row.append(src[ci] if src is not None else None)
        yield row


def _stream_zip_csv(start: str, end: str, filename: str,
                    extra_headers: dict = None):
    """Stream one consistent read-transaction snapshot of [start, end]."""
    def generate():
        # Starlette's iterate_in_threadpool resumes successive chunks across
        # pool threads (never concurrently on the same iterator).
        conn = get_db(check_same_thread=False)
        try:
            conn.execute("BEGIN")
            plan = export_plan(conn, read_only=True)
            buf = io.StringIO()
            writer = csv.writer(buf)
            writer.writerow(plan["header"])
            for row in export_rows(conn, plan, start, end):
                writer.writerow(row)
                if buf.tell() > 65536:
                    yield buf.getvalue()
                    buf.seek(0)
                    buf.truncate(0)
            yield buf.getvalue()
        finally:
            conn.rollback()
            conn.close()

    headers = {"Content-Disposition": f'attachment; filename="{filename}"'}
    if extra_headers:
        headers.update(extra_headers)
    return StreamingResponse(generate(), media_type="text/csv",
                             headers=headers)


@router.get("/export/sources/sample")
def export_sources_sample():
    """
    Login-free public sample (Pittsburgh ZIP range 15201-15295, 50 rows x
    2,325 columns) using the exact same streaming merge-join engine as
    `/api/export/sources` for open review and reproducibility checks.
    """
    return _stream_zip_csv(
        "15201",
        "15295",
        "us_zips_15201_15295_sample.csv",
        extra_headers={"Cache-Control": "public, max-age=3600"},
    )


@router.get("/export/sources")
def export_sources(
    min_zip: str = Query(..., description="Start of zip range (inclusive)"),
    max_zip: str = Query(..., description="End of zip range (inclusive)"),
    _: None = Depends(require_export_access),
):
    """
    Stream every imported primary-source value for ZIP codes in
    [min_zip, max_zip] as CSV: one column per metric and year
    (<metric>_<dataset>_<year>, then <...>_moe for ACS margins of error).
    """
    start = min_zip.strip().zfill(5)
    end = max_zip.strip().zfill(5)
    if not (start.isdigit() and end.isdigit()):
        raise HTTPException(status_code=400,
                            detail="Zip codes must be numeric")
    if start > end:
        start, end = end, start
    filename = f"us_zips_{start}_{end}_primary_sources.csv"
    return _stream_zip_csv(start, end, filename)


def city_export_plan(conn, include_311: bool = True,
                     read_only: bool = False) -> dict:
    """Tables and columns for the per-city Census CSV export."""
    imports = store.imports(conn, read_only=read_only)
    shape_table = store.latest_table(
        conn, "census_shapes", "place", read_only=read_only
    )
    acs_tables = sorted(
        (r for r in imports if r["dataset"] == "acs5" and r["geo"] == "place"),
        key=lambda r: r["year"],
    )
    if not shape_table and not acs_tables:
        raise HTTPException(503, "city data hasn't been imported")
    metric_rank = {}
    entries = []
    pop_col = None
    for ti, r in enumerate(acs_tables):
        cols = store.table_columns(conn, r["table_name"])
        for ci, col in enumerate(cols):
            if ci == 0 or col in GEO_ATTRS:
                continue
            moe = col.endswith("_moe")
            base = col[:-4] if moe else col
            metric_rank.setdefault(base, len(metric_rank))
            name = f"{base}_acs5_{r['year']}" + ("_moe" if moe else "")
            entries.append(((metric_rank[base], r["year"], moe), ti, ci, name))
        if ti == len(acs_tables) - 1 and "population" in cols:
            pop_col = (ti, cols.index("population"))
    entries.sort()
    if include_311:
        three11_headers, three11_by_city = three11_queries.city_export_columns()
    else:
        three11_headers, three11_by_city = [], {}
    return {
        "shape_table": shape_table,
        "acs_tables": [r["table_name"] for r in acs_tables],
        "columns": [(ti, ci) for _, ti, ci, _ in entries],
        "pop_col": pop_col,
        "three11_headers": three11_headers,
        "three11_by_city": three11_by_city,
        "header": ["place_geoid", "city", "state", "land_area", "water_area",
                   "latitude", "longitude"] + [n for *_, n in entries]
        + three11_headers,
    }


def city_export_rows(conn, plan: dict, state: str = None,
                     min_pop: int = None):
    """Merge sorted city shape + per-year ACS tables into one row per city."""
    meta = {}
    if plan["shape_table"]:
        sql = ("SELECT geo_id, name, state, land_area, water_area, "
               f'latitude, longitude FROM "{plan["shape_table"]}"')
        params = ()
        if state:
            sql += " WHERE state_fips = ?"
            params = (state,)
        meta = {row[0]: tuple(row[1:]) for row in conn.execute(sql, params)}
    cursors = []
    for t in plan["acs_tables"]:
        if state:
            c = conn.execute(
                f'SELECT * FROM "{t}" WHERE place_geoid LIKE ? '
                "ORDER BY place_geoid", (f"{state}%",))
        else:
            c = conn.execute(f'SELECT * FROM "{t}" ORDER BY place_geoid')
        cursors.append(c)
    heads = [next(c, None) for c in cursors]
    pop_col = plan["pop_col"]
    while any(h is not None for h in heads):
        gid = min(h[0] for h in heads if h is not None)
        current = [None] * len(heads)
        for i, h in enumerate(heads):
            if h is not None and h[0] == gid:
                current[i] = h
                heads[i] = next(cursors[i], None)
        if min_pop and pop_col is not None:
            ti, ci = pop_col
            pop = current[ti][ci] if current[ti] is not None else None
            if pop is None or pop < min_pop:
                continue
        info = meta.get(gid)
        if info:
            prefix = [gid, *info]
        else:
            prefix = [gid, None, catalog.STATE_FIPS.get(gid[:2]),
                      None, None, None, None]
        vals = [current[ti][ci] if current[ti] is not None else None
                for ti, ci in plan["columns"]]
        t_headers = plan.get("three11_headers") or []
        if t_headers:
            t_vals = plan["three11_by_city"].get(gid) or [None] * len(t_headers)
            yield prefix + vals + t_vals
        else:
            yield prefix + vals


def _stream_city_csv(state: str, min_pop: int, include_311: bool,
                     filename: str, extra_headers: dict = None):
    """Stream one consistent read-transaction snapshot of city CSV rows."""
    # Pre-check availability synchronously so 503 surfaces before headers flush;
    # check_same_thread=False allows Starlette threadpool chunk handoff.
    conn = get_db(check_same_thread=False)
    try:
        conn.execute("BEGIN")
        plan = city_export_plan(conn, include_311=include_311, read_only=True)
    except HTTPException:
        conn.rollback()
        conn.close()
        raise

    def generate():
        try:
            buf = io.StringIO()
            writer = csv.writer(buf)
            writer.writerow(plan["header"])
            for row in city_export_rows(conn, plan, state, min_pop):
                writer.writerow(row)
                if buf.tell() > 65536:
                    yield buf.getvalue()
                    buf.seek(0)
                    buf.truncate(0)
            yield buf.getvalue()
        finally:
            conn.rollback()
            conn.close()

    headers = {"Content-Disposition": f'attachment; filename="{filename}"'}
    if extra_headers:
        headers.update(extra_headers)
    return StreamingResponse(generate(), media_type="text/csv",
                             headers=headers)


@router.get("/export/cities/sample")
def export_cities_sample():
    """
    Login-free public federal-only city sample (Pennsylvania cities with
    2024 ACS population >= 50,000, 1,799 columns, zero municipal 311 columns)
    for open review and reproducibility checks.
    """
    return _stream_city_csv(
        "42",
        50000,
        False,
        "us_cities_pa_50k_federal_sample.csv",
        extra_headers={"Cache-Control": "public, max-age=3600"},
    )


@router.get("/export/cities")
def export_cities(
    state: str = Query(None, description="2-digit state FIPS code"),
    min_pop: int = Query(None, ge=0, description="minimum latest population"),
    include_311: bool = Query(
        True, description="Include 40 city-level 311 summary and availability columns"
    ),
    _: None = Depends(require_export_access),
):
    """
    Stream every imported Census Bureau value for cities (optionally filtered
    by state and minimum population) as CSV.
    """
    if state is not None and (not state.isdigit() or len(state) != 2):
        raise HTTPException(400, "state is a 2-digit FIPS code")
    suffix = catalog.STATE_FIPS.get(state, state).lower() if state else "all"
    filename = f"us_cities_{suffix}_census.csv"
    return _stream_city_csv(state, min_pop, include_311, filename)


def _csv_bytes(headers: list, rows: list) -> bytes:
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(headers)
    writer.writerows(rows)
    return buf.getvalue().encode("utf-8")


def _slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", (name or "city").lower()).strip("_")


_PII_FIELD_TOKENS = three11_queries.PII_FIELD_TOKENS
_is_redistribution_restricted = three11_queries.is_redistribution_restricted


@router.get("/export/city/{place_geoid}/311")
def export_city_311(
    place_geoid: str,
    _: None = Depends(require_export_access),
):
    """
    Download the complete 311 research bundle (ZIP of CSVs) for one city:
    normalized metrics, every raw attribute (common + city-unique) with
    empirical profiles, historical schema-drift attributes, all multi-year
    source tables, and full raw-to-canonical category counts.
    """
    if not (place_geoid.isdigit() and len(place_geoid) == 7):
        raise HTTPException(400, "a city GEOID is 7 digits")
    bundle = three11_queries.city_research_bundle(place_geoid)
    if bundle is None:
        raise HTTPException(404, f"no 311 data for city {place_geoid}")

    src = bundle["source"]
    if _is_redistribution_restricted(src, bundle.get("attributes")):
        raise HTTPException(
            403,
            "311 research bundle download disabled for this city pending "
            "upstream publisher redistribution or PII clearance",
        )
    if (
        src.get("dataset_scope") in ("portal_no_open_data",
                                     "dashboard_or_aggregate_only")
        or (not bundle.get("common_metrics") and not bundle.get("attributes"))
    ):
        raise HTTPException(
            404,
            "this municipality does not publish downloadable per-call 311 "
            "open data",
        )
    arch = bundle.get("archive") or {}
    mem = io.BytesIO()
    with zipfile.ZipFile(mem, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        readme = (
            f"US Data Portal (kripon.com/us) - 311 Research Bundle\n"
            f"Jurisdiction: {src['jurisdiction']}, {src.get('state', '')} "
            f"(Census Place GEOID: {place_geoid})\n"
            f"Source ID: {src['source_id']}\n"
            f"Dataset: {src['dataset_name']}\n"
            f"Dataset URL: {src['dataset_url']}\n"
            f"Platform: {src['platform']} ({src['access_method']})\n"
            f"Dataset Scope: {src['dataset_scope']}\n"
            f"Three-digit 311 Voice: {src.get('voice_311')} "
            f"({src.get('voice_311_scope') or ''})\n"
            f"Analyzed Year: {arch.get('year')}\n"
            f"Total Annual Requests: {arch.get('total_year_rows')}\n"
            f"Rows Analyzed/Archived: {arch.get('rows_analyzed')}\n\n"
            f"Files included:\n"
            f"- metrics_normalized.csv: Cross-city common 311 metrics & "
            f"national 311-city percentiles.\n"
            f"- attributes_all.csv: Every raw column found in this city's "
            f"311 dataset (both common and city-unique), with fill rates, "
            f"distinct counts, top observed values, and numeric summaries.\n"
            f"- attributes_historical_drift.csv: Columns present only in "
            f"earlier tables/years (within-city schema drift).\n"
            f"- source_tables.csv: All multi-year source tables harvested.\n"
            f"- category_counts.csv: All raw complaint categories mapped to "
            f"our 14-bucket canonical urban-issue taxonomy.\n"
            f"- metrics_history.csv: Normalized cross-city 311 metrics across "
            f"all archived years retained for longitudinal research.\n"
            f"- archives_history.csv: Annual snapshot inventory (sampling "
            f"mode, archived row counts, and archive timestamps).\n"
        )
        zf.writestr("README.txt", readme.encode("utf-8"))

        zf.writestr("metrics_normalized.csv", _csv_bytes(
            ["metric_key", "metric_scope", "metric_label", "value_num",
             "value_text", "unit", "national_311_pct", "sample_n",
             "source_url"],
            [[m["metric_key"], m["metric_scope"], m["metric_label"],
              m.get("value_num"), m.get("value_text"), m.get("unit"),
              m.get("pct"), m.get("sample_n"), m.get("source_url")]
             for m in bundle["common_metrics"]],
        ))

        zf.writestr("attributes_all.csv", _csv_bytes(
            ["raw_name", "raw_type", "canonical_field", "is_unique",
             "non_null_rate", "distinct_count", "distinct_capped",
             "top_values_json", "numeric_stats_json", "sample_values_json",
             "description"],
            [[a["raw_name"], a.get("raw_type"), a.get("canonical_field"),
              a["is_unique"], a.get("non_null_rate"), a.get("distinct_count"),
              a.get("distinct_capped"),
              json.dumps(a["top_values"], ensure_ascii=False)
              if (a.get("top_values") is not None
                  and a.get("canonical_field") in _SAFE_PARQUET_SLOTS) else "",
              json.dumps(a["numeric_stats"], ensure_ascii=False)
              if a.get("numeric_stats") is not None else "",
              json.dumps(a["sample_values"], ensure_ascii=False)
              if (a.get("sample_values") is not None
                  and a.get("canonical_field") in _SAFE_PARQUET_SLOTS) else "",
              a.get("description") or ""]
             for a in bundle["attributes"]],
        ))

        zf.writestr("attributes_historical_drift.csv", _csv_bytes(
            ["raw_name", "canonical_field", "years"],
            [[h["raw_name"], h.get("canonical_field"), h.get("years")]
             for h in bundle["historical_only_attributes"]],
        ))

        zf.writestr("source_tables.csv", _csv_bytes(
            ["table_key", "year_label", "table_name", "table_url", "format",
             "row_count", "field_count", "http_status"],
            [[t["table_key"], t["year_label"], t.get("table_name"),
              t["table_url"], t.get("format"), t.get("row_count"),
              t.get("field_count"), t.get("http_status")]
             for t in bundle["tables"]],
        ))

        zf.writestr("category_counts.csv", _csv_bytes(
            ["raw_category", "canonical_category", "canonical_label",
             "request_count", "share_pct"],
            [[c["raw_category"], c.get("canonical_category"),
              c.get("canonical_label"), c["request_count"], c.get("share_pct")]
             for c in bundle["top_categories"]
             if three11_queries._is_safe_public_category(  # pylint: disable=protected-access
                 c["raw_category"], c["request_count"]
             )],
        ))

        zf.writestr("metrics_history.csv", _csv_bytes(
            ["year", "metric_key", "metric_scope", "metric_label",
             "value_num", "value_text", "unit", "sample_n", "source_url"],
            [[m["year"], m["metric_key"], m["metric_scope"], m["metric_label"],
              m.get("value_num"), m.get("value_text"), m.get("unit"),
              m.get("sample_n"), m.get("source_url")]
             for m in (bundle.get("metrics_history") or [])],
        ))

        zf.writestr("archives_history.csv", _csv_bytes(
            ["year", "table_key", "sampling_mode", "rows_archived",
             "total_year_rows", "file_bytes", "archived_at"],
            [[a["year"], a["table_key"], a["sampling_mode"],
              a["rows_archived"], a.get("total_year_rows"),
              a.get("file_bytes"), a.get("archived_at")]
             for a in (bundle.get("archives_history") or [])],
        ))

    fname = f"{_slug(src['jurisdiction'])}_{place_geoid}_311_research.zip"
    return Response(
        mem.getvalue(),
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{fname}"'},
    )


_SAFE_PARQUET_SLOTS = frozenset({
    "request_id", "created_at", "closed_at", "updated_at", "reopened_at",
    "due_at", "sla_ontime", "days_open", "status", "priority", "category",
    "subcategory", "agency", "channel", "city", "state", "zip_code",
    "county", "neighborhood", "ward_district", "latitude", "longitude",
    "comments_count", "gis_object_id",
})
_SYNTHETIC_SAFE_COLS = frozenset({"_geom_lat", "_geom_lon"})


def _redacted_parquet_bytes(path, attributes: list) -> bytes:
    """Return a structured Parquet derivative keeping only allow-listed slots."""
    # pylint: disable=import-outside-toplevel
    import pyarrow.parquet as pq

    allowed = set(_SYNTHETIC_SAFE_COLS)
    for attr in attributes or ():
        raw = attr.get("raw_name") or ""
        tok = re.sub(r"[^a-z0-9]+", "_", raw.lower()).strip("_")
        if (
            attr.get("canonical_field") in _SAFE_PARQUET_SLOTS
            and tok not in _PII_FIELD_TOKENS
        ):
            allowed.add(raw)
    schema = pq.read_schema(str(path))
    keep = [name for name in schema.names if name in allowed]
    tbl = pq.read_table(str(path), columns=keep)
    buf = io.BytesIO()
    pq.write_table(tbl, buf, compression="zstd")
    return buf.getvalue()


_VERIFIED_OPEN_LICENSE_GEOIDS = three11_queries.VERIFIED_OPEN_LICENSE_GEOIDS


def _resolve_city_311_rows(place_geoid: str, year: int = None):
    """Validate and resolve (path, bundle, arch_year) for per-call 311 export."""
    if not (place_geoid.isdigit() and len(place_geoid) == 7):
        raise HTTPException(400, "a city GEOID is 7 digits")
    bundle = three11_queries.city_research_bundle(place_geoid)
    if bundle is not None and _is_redistribution_restricted(
        bundle["source"], bundle.get("attributes")
    ):
        raise HTTPException(
            403,
            "per-call 311 download disabled for this city pending "
            "upstream publisher redistribution or PII clearance",
        )
    found = three11_queries.city_parquet_archive(place_geoid, year=year)
    if found is None or bundle is None:
        raise HTTPException(
            404, f"no per-call 311 archive for city {place_geoid}"
        )
    path, name, arch_year = found
    fields = (
        three11_queries.city_archive_fields(place_geoid, year=arch_year)
        or bundle.get("attributes")
        or []
    )
    return path, name, arch_year, bundle, fields


@router.get("/export/city/{place_geoid}/311/csv")
def export_city_311_csv(
    place_geoid: str,
    year: int = Query(
        None, ge=2000, le=2100,
        description="Optional archived calendar year (defaults to latest complete year)",
    ),
    _: None = Depends(require_export_access),
):
    """Stream constant-schema normalized per-call 311 service requests as CSV."""
    path, name, arch_year, bundle, fields = _resolve_city_311_rows(
        place_geoid, year
    )
    src = bundle["source"]
    fname = f"{_slug(name)}_{place_geoid}_311_{arch_year}.csv"
    src_url = src.get("dataset_url") or ""
    attr_val = (
        f"{src['jurisdiction']}, {src.get('state', '')} ({src_url})"
        if src_url else f"{src['jurisdiction']}, {src.get('state', '')}"
    )
    return StreamingResponse(
        three11_export.stream_normalized_csv(
            path,
            fields,
            place_geoid,
            src["jurisdiction"],
            src.get("state") or "",
            arch_year,
            source_attribution=attr_val[:300],
        ),
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="{fname}"',
            "X-311-Attribution": attr_val[:300],
        },
    )


@router.get("/export/city/{place_geoid}/311/raw")
def export_city_311_raw(
    place_geoid: str,
    year: int = Query(
        None, ge=2000, le=2100,
        description="Optional archived calendar year (defaults to latest complete year)",
    ),
    _: None = Depends(require_export_access),
):
    """Download constant-schema normalized per-call 311 service requests as Parquet."""
    path, name, arch_year, bundle, fields = _resolve_city_311_rows(
        place_geoid, year
    )
    src = bundle["source"]
    payload = three11_export.build_normalized_parquet_bytes(
        path,
        fields,
        place_geoid,
        src["jurisdiction"],
        src.get("state") or "",
        arch_year,
        source_meta=src,
    )
    fname = f"{_slug(name)}_{place_geoid}_311_{arch_year}.parquet"
    return Response(
        payload,
        media_type="application/octet-stream",
        headers={"Content-Disposition": f'attachment; filename="{fname}"'},
    )


@router.get("/export/311/cities")
def list_downloadable_311_cities():
    """Catalog of official open-data US cities available for per-call 311 download."""
    return {"cities": three11_export.downloadable_cities()}


@router.get("/export/311/rows")
def export_multi_city_311_rows(
    cities: str = Query(
        ...,
        description="Comma-separated 7-digit place GEOIDs, or 'all' for all non-ODbL downloadable cities",
    ),
    fmt: str = Query(
        "csv",
        alias="format",
        pattern="^(csv|parquet)$",
        description="Output format: 'csv' or 'parquet'",
    ),
    year: int = Query(
        None, ge=2000, le=2100,
        description="Optional archived calendar year (defaults to latest complete year)",
    ),
    _: None = Depends(require_export_access),
):
    """Stream constant 26-column normalized per-call 311 rows for 1+ selected cities."""
    raw = (cities or "").strip()
    if not raw:
        raise HTTPException(400, "select at least one city GEOID (or 'all')")
    if raw.lower() == "all":
        avail = three11_export.downloadable_cities()
        geoids = [c["place_geoid"] for c in avail if not c.get("odbl")]
        if not geoids:
            raise HTTPException(404, "no downloadable per-call 311 archives available")
    else:
        geoids = []
        seen = set()
        for part in raw.split(","):
            gid = part.strip()
            if gid and gid not in seen:
                seen.add(gid)
                geoids.append(gid)
        if not geoids:
            raise HTTPException(400, "select at least one city GEOID (or 'all')")
        if len(geoids) > 1 and any(
            g in three11_export.ODBL_PLACE_GEOIDS for g in geoids
        ):
            raise HTTPException(
                400,
                "ODbL 1.0 share-alike cities (Somerville, MA) must be "
                "downloaded individually rather than combined with other cities",
            )

    specs = []
    for gid in geoids:
        path, _, arch_year, bundle, fields = _resolve_city_311_rows(gid, year)
        src = bundle["source"]
        src_url = src.get("dataset_url") or ""
        attr_val = (
            f"{src['jurisdiction']}, {src.get('state', '')} ({src_url})"
            if src_url else f"{src['jurisdiction']}, {src.get('state', '')}"
        )
        specs.append({
            "parquet_path": path,
            "fields": fields,
            "place_geoid": gid,
            "city": src["jurisdiction"],
            "state": src.get("state") or "",
            "year": arch_year,
            "source_attribution": attr_val[:300],
            "source_meta": src,
        })

    ext = "parquet" if fmt == "parquet" else "csv"
    if len(specs) == 1:
        s0 = specs[0]
        fname = f"{_slug(s0['city'])}_{s0['place_geoid']}_311_{s0['year']}.{ext}"
    elif raw.lower() == "all":
        fname = f"us_311_all_{len(specs)}_cities.{ext}"
    elif len(specs) <= 3:
        slugs = "_".join(_slug(s["city"]) for s in specs)
        fname = f"us_311_{slugs}.{ext}"
    else:
        fname = f"us_311_{len(specs)}_cities.{ext}"

    if fmt == "parquet":
        return StreamingResponse(
            three11_export.stream_multi_city_parquet(specs),
            media_type="application/octet-stream",
            headers={"Content-Disposition": f'attachment; filename="{fname}"'},
        )
    return StreamingResponse(
        three11_export.stream_multi_city_csv(specs),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{fname}"'},
    )


_SNAPSHOT_VERSION_RE = re.compile(r"^v[0-9]{4}\.[0-9]{2}\.[0-9]{2}(?:-[a-z0-9]+)?$")
_SNAPSHOT_FILE_RE = re.compile(
    r"^(?:federal_manifest\.json|us_federal_[0-9]{8}(?:_[a-z0-9]+)?\.db\.gz)$"
)


def _snapshot_dir():
    return database.DB_PATH.parent / "snapshots"


def _serve_snapshot_file(snap_dir, filename: str, immutable: bool = False):
    path = snap_dir / filename
    if not path.is_file():
        raise HTTPException(404, "federal snapshot artifact not published")
    cache = (
        "public, max-age=31536000, immutable"
        if immutable else "public, max-age=3600"
    )
    headers = {"Cache-Control": cache}
    if filename.endswith(".json"):
        return FileResponse(
            path,
            media_type="application/json",
            filename=filename,
            headers=headers,
        )
    manifest_path = snap_dir / "federal_manifest.json"
    if manifest_path.is_file():
        try:
            meta = json.loads(manifest_path.read_text(encoding="utf-8"))
            digest = (meta.get("snapshot") or {}).get("gzip_sha256")
            if digest:
                headers["X-Content-SHA256"] = digest
        except (OSError, ValueError):
            pass
    return FileResponse(
        path,
        media_type="application/gzip",
        filename=filename,
        headers=headers,
    )


@router.get("/snapshot/federal_manifest.json")
def download_federal_manifest():
    """Login-free SHA-256 manifest for the latest frozen federal snapshot."""
    return _serve_snapshot_file(_snapshot_dir(), "federal_manifest.json")


@router.get("/snapshot/us_federal.db.gz")
def download_federal_snapshot():
    """
    Login-free download of the latest frozen federal-only SQLite warehouse
    (100% U.S. Census Bureau and IRS public-domain tables; excludes legacy
    scraped zip_data and municipal 311 data) for open reproducibility.
    """
    snap_dir = _snapshot_dir()
    manifest_path = snap_dir / "federal_manifest.json"
    gz_name = "us_federal_20261213.db.gz"
    if manifest_path.is_file():
        try:
            meta = json.loads(manifest_path.read_text(encoding="utf-8"))
            gz_name = (meta.get("snapshot") or {}).get("gzip_filename") or gz_name
        except (OSError, ValueError):
            pass
    return _serve_snapshot_file(snap_dir, gz_name)


@router.get("/snapshot/{version}/{filename}")
def download_versioned_federal_snapshot(version: str, filename: str):
    """
    Immutable, versioned URL for frozen federal SQLite snapshots and manifests
    (never overwritten by subsequent annual ACS/IRS imports).
    """
    if (
        not _SNAPSHOT_VERSION_RE.match(version)
        or not _SNAPSHOT_FILE_RE.match(filename)
    ):
        raise HTTPException(404, "invalid snapshot version or filename")
    return _serve_snapshot_file(
        _snapshot_dir() / version, filename, immutable=True
    )
