"""
Census Gazetteer files for ZIP Code Tabulation Areas (ZCTAs).

2000 and 2010 include decennial census population and housing units. 2020
(the ZCTAs defined for 2020, which ACS uses) has no counts, so it is enriched
with each ZCTA's state and county (the county holding most of its land area)
from the 2020 ZCTA-to-county relationship file.
"""

import io
import zipfile
from collections import defaultdict

from . import fetch
from .catalog import STATE_FIPS, USPS_TO_FIPS

BASE = "https://www2.census.gov/geo/docs/maps-data/data"
URLS = {
    2000: f"{BASE}/gazetteer/zcta5.zip",
    2010: f"{BASE}/gazetteer/Gaz_zcta_national.zip",
    # The 2020 Gazetteer still lists the 2010 ZCTAs (plus 24); the 2021-2024
    # files list all 33,791 ZCTAs defined for 2020.
    2020: f"{BASE}/gazetteer/2024_Gazetteer/2024_Gaz_zcta_national.zip",
}
REL_2020 = f"{BASE}/rel2020/zcta520/tab20_zcta520_county20_natl.txt"
YEARS = sorted(URLS)

COLUMNS = [
    ("zip_code", "TEXT"), ("population", "NUMERIC"),
    ("housing_units", "NUMERIC"), ("land_area", "NUMERIC"),
    ("water_area", "NUMERIC"), ("latitude", "NUMERIC"),
    ("longitude", "NUMERIC"), ("state", "TEXT"), ("state_fips", "TEXT"),
    ("county_fips", "TEXT"),
]


def _num(text):
    text = text.strip()
    if not text:
        return None
    value = float(text)
    return int(value) if value.is_integer() else value


def _unzip_text(data: bytes) -> str:
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        name = next(n for n in z.namelist() if not n.endswith("/"))
        return z.read(name).decode("latin-1")


def parse_2000(text: str) -> list:
    """
    Fixed-width zcta5.txt; skips non-numeric codes (water/unpopulated).
    ZCTAs crossing a state line are listed once per state part: counts and
    areas are summed; state and internal point come from the largest part.
    """
    parts = defaultdict(list)
    for line in text.splitlines():
        zcta = line[2:7]
        if zcta.isdigit():
            parts[zcta].append(line)
    rows = []
    for zcta, lines in sorted(parts.items()):
        main = max(lines, key=lambda ln: float(ln[112:124]))
        usps = main[0:2]

        def total(a, b, lines=lines):
            return _num(str(round(sum(float(ln[a:b]) for ln in lines), 6)))

        rows.append((
            zcta, total(66, 75), total(75, 84), total(112, 124),
            total(124, 136), _num(main[136:146]), _num(main[146:157]),
            usps, USPS_TO_FIPS.get(usps), None,
        ))
    return rows


def parse_tab(text: str, counties=None) -> list:
    """Tab-delimited 2010/2020 Gazetteer; `counties`: zcta -> county FIPS."""
    lines = text.splitlines()
    header = [c.strip() for c in lines[0].split("\t")]
    rows = []
    for line in lines[1:]:
        d = dict(zip(header, (c.strip() for c in line.split("\t"))))
        zcta = d.get("GEOID", "")
        if not zcta.isdigit():
            continue
        county = (counties or {}).get(zcta)
        fips = county[:2] if county else None
        rows.append((
            zcta, _num(d.get("POP10", "")), _num(d.get("HU10", "")),
            _num(d["ALAND_SQMI"]), _num(d["AWATER_SQMI"]),
            _num(d["INTPTLAT"]), _num(d["INTPTLONG"]),
            STATE_FIPS.get(fips), fips, county,
        ))
    return rows


def dominant_counties(text: str) -> dict:
    """ZCTA -> county FIPS with the largest share of the ZCTA's land."""
    lines = text.lstrip("\ufeff").splitlines()
    header = lines[0].split("|")
    i_zcta = header.index("GEOID_ZCTA5_20")
    i_county = header.index("GEOID_COUNTY_20")
    i_land = header.index("AREALAND_PART")
    best = defaultdict(lambda: (-1, None))
    for line in lines[1:]:
        p = line.split("|")
        zcta, county = p[i_zcta], p[i_county]
        if not zcta:
            continue
        land = int(p[i_land] or 0)
        if land > best[zcta][0]:
            best[zcta] = (land, county)
    return {z: c for z, (_, c) in best.items()}


def build(year: int):
    """Download and parse one Gazetteer year -> (columns, rows, url)."""
    text = _unzip_text(fetch.get_bytes(URLS[year]))
    if year == 2000:
        rows = parse_2000(text)
    elif year == 2020:
        rel = fetch.get_bytes(REL_2020).decode("utf-8")
        rows = parse_tab(text, dominant_counties(rel))
    else:
        rows = parse_tab(text)
    return COLUMNS, rows, URLS[year]
