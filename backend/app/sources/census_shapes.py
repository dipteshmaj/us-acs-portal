"""
Census cartographic boundary files (generalized TIGER/Line): state, county,
place (city/town/CDP) and ZIP Code Tabulation Area (ZCTA) outlines for the
map, as GeoJSON with coordinates rounded to ~11 m.

States and counties are kept at two resolutions: 1:5,000,000 for maps of one
state and 1:20,000,000 for national maps (a fraction of the size). Territories
other than Puerto Rico are left out, and Alaska's Aleutian islands east of
the antimeridian are shifted west so they don't wrap around the map.

Place (city) and ZCTA outlines come in one detailed 1:500,000 resolution and
are simplified here to ~50 m for close views and ~200 m for whole states.
"""

import io
import json
import zipfile
from collections import Counter

from . import fetch
from .catalog import STATE_FIPS

URL = ("https://www2.census.gov/geo/tiger/GENZ{year}/shp/"
       "cb_{year}_us_{level}_{res}.zip")
ZCTA_URL = ("https://www2.census.gov/geo/tiger/GENZ{year}/shp/"
            "cb_{year}_us_zcta520_500k.zip")
PLACE_URL = ("https://www2.census.gov/geo/tiger/GENZ{year}/shp/"
             "cb_{year}_us_place_500k.zip")
STATE_COUNTY_YEARS = (2024,)
ZCTA_YEARS = (2020,)
YEARS = tuple(sorted(STATE_COUNTY_YEARS + ZCTA_YEARS))
ZCTA_TOLERANCE = 0.0005       # degrees, ~50 m
ZCTA_TOLERANCE_LO = 0.002     # ~200 m
SQ_M_PER_SQ_MI = 2589988.110336

COLUMNS = [
    ("geo_id", "TEXT"), ("name", "TEXT"), ("state_fips", "TEXT"),
    ("state", "TEXT"), ("land_area", "NUMERIC"), ("water_area", "NUMERIC"),
    ("geojson", "TEXT"), ("geojson_lo", "TEXT"),
]
PLACE_COLUMNS = COLUMNS + [("latitude", "NUMERIC"), ("longitude", "NUMERIC")]


def _round(coords, shift):
    if isinstance(coords[0], (int, float)):
        lon = coords[0] - 360 if shift and coords[0] > 0 else coords[0]
        return [round(lon, 4), round(coords[1], 4)]
    return [_round(c, shift) for c in coords]


def read_shapefile(data: bytes) -> list:
    """Zipped shapefile -> [(record dict, GeoJSON geometry dict)]."""
    import shapefile  # pylint: disable=import-outside-toplevel
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        stem = next(n for n in z.namelist() if n.endswith(".shp"))[:-4]
        reader = shapefile.Reader(
            shp=io.BytesIO(z.read(stem + ".shp")),
            shx=io.BytesIO(z.read(stem + ".shx")),
            dbf=io.BytesIO(z.read(stem + ".dbf")),
        )
        return [(sr.record.as_dict(), sr.shape.__geo_interface__)
                for sr in reader.iterShapeRecords()]


def geometry_json(record: dict, geometry: dict) -> str:
    """Compact GeoJSON geometry text (Alaska shifted west of 180°)."""
    shift = record["STATEFP"] == "02"
    return json.dumps(
        {"type": geometry["type"],
         "coordinates": _round(geometry["coordinates"], shift)},
        separators=(",", ":"),
    )


def rows_for(level: str, features: list, lo_features=None) -> list:
    """Table rows for one level; `lo_features` adds low-resolution outlines."""
    lo = {rec["GEOID"]: geometry_json(rec, geom)
          for rec, geom in (lo_features or [])}
    rows = []
    for rec, geom in features:
        if rec["STATEFP"] not in STATE_FIPS:
            continue
        name = rec["NAME"] if level == "state" else rec["NAMELSAD"]
        rows.append((
            rec["GEOID"], name, rec["STATEFP"], STATE_FIPS[rec["STATEFP"]],
            round(rec["ALAND"] / SQ_M_PER_SQ_MI, 3),
            round(rec["AWATER"] / SQ_M_PER_SQ_MI, 3),
            geometry_json(rec, geom), lo.get(rec["GEOID"]),
        ))
    return sorted(rows)


def _simplified(outline, tolerance: float, shift: bool) -> str:
    # pylint: disable-next=import-outside-toplevel
    from shapely.geometry import mapping
    m = mapping(outline.simplify(tolerance, preserve_topology=True))
    return json.dumps(
        {"type": m["type"],
         "coordinates": _round(m["coordinates"], shift)},
        separators=(",", ":"))


def zcta_rows(features: list) -> list:
    """Table rows of ZCTA outlines, simplified at both resolutions."""
    # pylint: disable-next=import-outside-toplevel
    from shapely.geometry import shape
    rows = []
    for rec, geom in features:
        outline = shape(geom)
        rows.append((
            rec["GEOID20"], rec["GEOID20"], None, None,
            round(rec["ALAND20"] / SQ_M_PER_SQ_MI, 3),
            round(rec["AWATER20"] / SQ_M_PER_SQ_MI, 3),
            _simplified(outline, ZCTA_TOLERANCE, False),
            _simplified(outline, ZCTA_TOLERANCE_LO, False),
        ))
    return sorted(rows)


def place_rows(features: list) -> list:
    """Table rows of Census Place (city) outlines, simplified + point."""
    # pylint: disable-next=import-outside-toplevel
    from shapely.geometry import shape
    kept = [(rec, geom) for rec, geom in features
            if rec["STATEFP"] in STATE_FIPS]
    counts = Counter((rec["STATEFP"], rec["NAME"]) for rec, _ in kept)
    rows = []
    for rec, geom in kept:
        outline = shape(geom)
        shift = rec["STATEFP"] == "02"
        pt = outline.representative_point()
        lon = pt.x - 360 if shift and pt.x > 0 else pt.x
        name = rec["NAMELSAD"] if counts[(rec["STATEFP"], rec["NAME"])] > 1 \
            else rec["NAME"]
        rows.append((
            rec["GEOID"], name, rec["STATEFP"], STATE_FIPS[rec["STATEFP"]],
            round(rec["ALAND"] / SQ_M_PER_SQ_MI, 3),
            round(rec["AWATER"] / SQ_M_PER_SQ_MI, 3),
            _simplified(outline, ZCTA_TOLERANCE, shift),
            _simplified(outline, ZCTA_TOLERANCE_LO, shift),
            round(pt.y, 4), round(lon, 4),
        ))
    return sorted(rows)


def published_url(year: int) -> str:
    """A file whose presence means the year's outlines are out."""
    if year in ZCTA_YEARS:
        return ZCTA_URL.format(year=year)
    return URL.format(year=year, level="state", res="5m")


def build(year: int, levels=None) -> dict:
    """
    {level: (columns, rows, url)}: ZCTAs in census years; states, counties
    and places (cities) in the others. `levels` restricts which to fetch.
    """
    want = set(levels) if levels else None

    def wanted(level):
        return want is None or level in want

    def fetch_level(level, res):
        url = URL.format(year=year, level=level, res=res)
        return read_shapefile(fetch.get_bytes(url)), url

    out = {}
    if year in ZCTA_YEARS and wanted("zcta"):
        url = ZCTA_URL.format(year=year)
        out["zcta"] = (COLUMNS, zcta_rows(read_shapefile(
            fetch.get_bytes(url))), url)
    if year in STATE_COUNTY_YEARS:
        if wanted("state"):
            states, state_url = fetch_level("state", "5m")
            states_lo, _ = fetch_level("state", "20m")
            out["state"] = (COLUMNS, rows_for("state", states, states_lo),
                            state_url)
        if wanted("county"):
            counties, county_url = fetch_level("county", "5m")
            counties_lo, _ = fetch_level("county", "20m")
            out["county"] = (COLUMNS, rows_for("county", counties,
                                               counties_lo), county_url)
        if wanted("place"):
            url = PLACE_URL.format(year=year)
            out["place"] = (PLACE_COLUMNS, place_rows(read_shapefile(
                fetch.get_bytes(url))), url)
    return out
