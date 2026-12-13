"""
Primary-source datasets imported alongside the city-data.com scraper.

Each dataset/year is stored in its own table (SQLite allows at most 2000
columns per table, so years can't all live in zip_data):
  census_geo_<year>   Census Gazetteer ZCTA files (+ 2020 state/county)
  census_shapes_state_<year>, census_shapes_county_<year>,
  census_shapes_place_<year>, census_shapes_zcta_<year>
                      Census cartographic boundaries (GeoJSON) for the map
  acs5_<year>         ACS 5-year estimates per ZCTA, each with a _moe column
  acs5_place_<year>   ACS 5-year estimates per Census Place (city/town/CDP)
  acs5_county_<year>  ACS 5-year estimates per county
  acs5_state_<year>   ACS 5-year estimates per state
  irs_soi_<year>      IRS Statistics of Income ZIP data per ZIP code
  irs_soi_state_<year>
source_imports records what was imported, when, and from where.
"""

import json
from pathlib import Path

DATASETS = {
    "census_geo": (
        "U.S. Census Bureau, Gazetteer files for ZIP Code Tabulation Areas "
        "(decennial census)"
    ),
    "census_shapes": (
        "U.S. Census Bureau, cartographic boundary files (states, counties, "
        "places, ZIP Code Tabulation Areas)"
    ),
    "acs5": (
        "U.S. Census Bureau, American Community Survey 5-year estimates"
    ),
    "irs_soi": (
        "Internal Revenue Service, Statistics of Income, Individual Income "
        "Tax ZIP Code Data"
    ),
}
DATASET_ORDER = ["census_geo", "census_shapes", "acs5", "irs_soi"]

ATTRIBUTION = [
    "Census data: U.S. Census Bureau, American Community Survey 5-year "
    "estimates and Gazetteer files.",
    "Tax data: Internal Revenue Service, Statistics of Income, Individual "
    "Income Tax ZIP Code Data.",
    "Not endorsed or certified by the U.S. Census Bureau or the IRS.",
]
# Required by the Census Data API terms when any data came from the API.
CENSUS_API_NOTICE = (
    "This product uses the Census Bureau Data API but is not endorsed or "
    "certified by the Census Bureau."
)

# State FIPS code -> USPS abbreviation (50 states, DC, Puerto Rico).
STATE_FIPS = {
    "01": "AL", "02": "AK", "04": "AZ", "05": "AR", "06": "CA", "08": "CO",
    "09": "CT", "10": "DE", "11": "DC", "12": "FL", "13": "GA", "15": "HI",
    "16": "ID", "17": "IL", "18": "IN", "19": "IA", "20": "KS", "21": "KY",
    "22": "LA", "23": "ME", "24": "MD", "25": "MA", "26": "MI", "27": "MN",
    "28": "MS", "29": "MO", "30": "MT", "31": "NE", "32": "NV", "33": "NH",
    "34": "NJ", "35": "NM", "36": "NY", "37": "NC", "38": "ND", "39": "OH",
    "40": "OK", "41": "OR", "42": "PA", "44": "RI", "45": "SC", "46": "SD",
    "47": "TN", "48": "TX", "49": "UT", "50": "VT", "51": "VA", "53": "WA",
    "54": "WV", "55": "WI", "56": "WY", "72": "PR",
}
USPS_TO_FIPS = {v: k for k, v in STATE_FIPS.items()}

CENSUS_GEO_METRICS = {
    "population": "Total population (decennial census; 2000 and 2010)",
    "housing_units": "Total housing units (decennial census; 2000, 2010)",
    "land_area": "Land area (square miles)",
    "water_area": "Water area (square miles)",
    "latitude": "Internal point latitude",
    "longitude": "Internal point longitude",
}

IRS_METRICS = {
    "returns": "Number of individual income tax returns",
    "avg_agi": "Average adjusted gross income per return ($)",
    "avg_wages": "Average salaries and wages, returns reporting them ($)",
    "pct_returns_with_wages": "% of returns reporting salaries and wages",
    "avg_taxable_interest":
        "Average taxable interest, returns reporting it ($)",
    "pct_returns_with_taxable_interest":
        "% of returns reporting taxable interest",
    "avg_dividends": "Average ordinary dividends, returns reporting them ($)",
    "pct_returns_with_dividends": "% of returns reporting ordinary dividends",
}

ACS_SPEC_PATH = Path(__file__).resolve().parent / "acs_metrics.json"


def _acs_spec() -> dict:
    with open(ACS_SPEC_PATH, "r", encoding="utf-8") as f:
        return json.load(f)["metrics"]


def acs_metrics() -> dict:
    """ACS metric formulas (validated against city-data.com columns)."""
    return {
        name: m for name, m in _acs_spec().items()
        if m.get("status") in ("mapped", "approximate")
    }


def acs_unmapped() -> dict:
    """city-data.com columns with no ACS equivalent: column -> reason."""
    return {
        name: m.get("reason", "")
        for name, m in _acs_spec().items() if m.get("status") == "unmapped"
    }


def city_data_mapping() -> dict:
    """
    city-data.com zip_data column -> (dataset, year or None for the latest
    year, primary-source column). Year-less city-data columns map to the ACS
    metric of the same name.
    """
    mapping = {
        "population_2000": ("census_geo", 2000, "population"),
        "population_2010": ("census_geo", 2010, "population"),
        "land_area": ("census_geo", 2010, "land_area"),
        "water_area": ("census_geo", 2010, "water_area"),
        "population_density": ("acs5", None, "population_density"),
    }
    for year in (2004, 2012, 2020):
        mapping[f"AGI_{year}_here"] = ("irs_soi", year, "avg_agi")
        mapping[f"AGI_{year}_state"] = ("irs_soi", year, "avg_agi_state")
        mapping[f"taxable_interest_{year}"] = (
            "irs_soi", year, "avg_taxable_interest"
        )
    for name in acs_metrics():
        key = "population_<year>" if name == "population" else name
        mapping[key] = ("acs5", None, name)
    return mapping
