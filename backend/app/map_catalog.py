"""
What the map can show: places (levels), metric groups, metrics and their
sources. Values come from the primary-source tables (see sources/catalog.py);
which years exist at which level is read from source_imports at request time.
"""

import re

from .sources import catalog as source_catalog
from .sources.three11 import queries as three11_queries

LEVELS = [
    {"id": "state", "label": "State", "plural": "States", "depth": 0,
     "has_shapes": True},
    {"id": "county", "label": "County", "plural": "Counties", "depth": 1,
     "has_shapes": True},
    {"id": "city", "label": "City", "plural": "Cities", "depth": 2,
     "has_shapes": True, "needs_area": True},
    {"id": "zip", "label": "ZIP code", "plural": "ZIP codes", "depth": 3,
     "has_shapes": True, "needs_area": True},
]

GROUPS = [
    {"id": "population", "label": "Population"},
    {"id": "race", "label": "Race & origin"},
    {"id": "households", "label": "Households & family"},
    {"id": "income", "label": "Income & poverty"},
    {"id": "work", "label": "Jobs & commute"},
    {"id": "taxes", "label": "Tax returns (IRS)"},
    {"id": "housing", "label": "Housing"},
    {"id": "education", "label": "Education"},
    {"id": "geography", "label": "Geography"},
    {"id": "three11", "label": "311 service requests"},
]

SOURCES = {
    "acs5": {"name": "ACS 5-year estimates, U.S. Census Bureau",
             "homepage": "https://www.census.gov/programs-surveys/acs"},
    "irs_soi": {
        "name": "IRS Statistics of Income, ZIP Code data",
        "homepage": "https://www.irs.gov/statistics/"
                    "soi-tax-stats-individual-income-tax-statistics-"
                    "zip-code-data-soi"},
    "census_geo": {
        "name": "Decennial census (Census Gazetteer files)",
        "homepage": "https://www.census.gov/geographies/reference-files/"
                    "time-series/geo/gazetteer-files.html"},
    "census_shapes": {
        "name": "Cartographic boundary files, U.S. Census Bureau",
        "homepage": "https://www.census.gov/geographies/mapping-files/"
                    "time-series/geo/cartographic-boundary.html"},
    "three11": {
        "name": "Municipal 311 open datasets (normalized across US cities)",
        "homepage": "https://github.com/dipteshmaj/us/tree/main/docs/01_311"},
}

PALETTES = {
    "blues": ["#f7fbff", "#c6dbef", "#6baed6", "#2171b5", "#08306b"],
    "greens": ["#f7fcf5", "#c7e9c0", "#74c476", "#238b45", "#00441b"],
    "teal": ["#f7fcfd", "#ccece6", "#66c2a4", "#238b45", "#00441b"],
    "reds": ["#fff5f0", "#fcbba1", "#fb6a4a", "#cb181d", "#67000d"],
    "oranges": ["#fff5eb", "#fdd0a2", "#fd8d3c", "#d94801", "#7f2704"],
    "purples": ["#fcfbfd", "#dadaeb", "#9e9ac8", "#6a51a3", "#3f007d"],
    "yellow_brown": ["#ffffd4", "#fed98e", "#fe9929", "#d95f0e", "#993404"],
    "pinks": ["#fff7f3", "#fde0dd", "#fa9fb5", "#c51b8a", "#7a0177"],
    "heat": ["#fde047", "#fbbf24", "#f97316", "#b91c1c", "#7f1d1d"],
}

# Formats: count (people, homes...), currency (US$), percent, decimal
# (`decimals` places). Units follow the value in tooltips.
# (id, label, group, format, unit, palette, decimals)
_ACS = [
    ("population", "Population", "population", "count", "people", "heat", 0),
    ("population_density", "Population density", "geography", "count",
     "people/sq mi", "heat", 0),
    ("median_age", "Median age", "population", "decimal", "years",
     "oranges", 1),
    ("males", "Males", "population", "count", "people", "blues", 0),
    ("females", "Females", "population", "count", "people", "pinks", 0),
    ("white", "White (non-Hispanic)", "race", "count", "people", "blues", 0),
    ("black", "Black (non-Hispanic)", "race", "count", "people",
     "purples", 0),
    ("asian", "Asian (non-Hispanic)", "race", "count", "people", "teal", 0),
    ("hispanic", "Hispanic or Latino", "race", "count", "people",
     "oranges", 0),
    ("2+_races", "Two or more races", "race", "count", "people", "pinks", 0),
    ("other_race", "Some other race", "race", "count", "people",
     "yellow_brown", 0),
    ("american_indian", "American Indian & Alaska Native", "race", "count",
     "people", "oranges", 0),
    ("foreign_born", "Foreign-born residents", "race", "count", "people",
     "teal", 0),
    ("pct_english_speaking", "Speak only English at home", "race",
     "percent", "", "greens", 1),
    ("households", "Households", "households", "count", "households",
     "blues", 0),
    ("avg_household_size", "Average household size", "households",
     "decimal", "people", "purples", 2),
    ("pct_family_households", "Family households", "households", "percent",
     "", "greens", 1),
    ("pct_unmarried_households", "Unmarried-partner households",
     "households", "percent", "", "purples", 1),
    ("never_married", "Never married", "households", "percent", "",
     "purples", 1),
    ("now_married", "Married", "households", "percent", "", "greens", 1),
    ("separated", "Separated", "households", "percent", "", "oranges", 1),
    ("widowed", "Widowed", "households", "percent", "", "oranges", 1),
    ("divorced", "Divorced", "households", "percent", "", "reds", 1),
    ("women_gave_birth", "Women who gave birth (past year)", "households",
     "count", "women", "pinks", 0),
    ("women_no_birth", "Women 15-50 with no birth (past year)",
     "households", "count", "women", "blues", 0),
    ("median_household_income", "Median household income", "income",
     "currency", "", "greens", 0),
    ("income_below_poverty_level", "Below the poverty line", "income",
     "percent", "", "reds", 1),
    ("income_below_50_pct_poverty_level", "Below half the poverty line",
     "income", "percent", "", "reds", 1),
    ("food_stamps", "Households on SNAP (food stamps)", "income", "count",
     "households", "reds", 0),
    ("no_food_stamps", "Households not on SNAP", "income", "count",
     "households", "greens", 0),
    ("unemployed", "Unemployment rate", "work", "percent", "", "reds", 1),
    ("work_commute", "Average commute", "work", "decimal", "minutes",
     "yellow_brown", 1),
    ("median_house_value_here", "Median home value", "housing", "currency",
     "", "reds", 0),
    ("houses_and_condos", "Housing units", "housing", "count", "homes",
     "blues", 0),
    ("renter_occupied_apartments", "Renter-occupied homes", "housing",
     "count", "homes", "purples", 0),
    ("percent_renters_here", "Renters", "housing", "percent", "",
     "purples", 1),
    ("houses_with_mortgage", "Owner homes with a mortgage", "housing",
     "count", "homes", "oranges", 0),
    ("houses_without_mortgage", "Owner homes without a mortgage",
     "housing", "count", "homes", "greens", 0),
    ("housing_costs_mortgage", "Monthly owner costs (with mortgage)",
     "housing", "currency", "/month", "reds", 0),
    ("housing_costs_no_mortgage", "Monthly owner costs (no mortgage)",
     "housing", "currency", "/month", "oranges", 0),
    ("property_tax_paid_here", "Property tax rate", "housing", "percent",
     "of home value", "oranges", 2),
    ("median_property_tax_mortgage", "Property tax (with mortgage)",
     "housing", "currency", "/year", "reds", 0),
    ("median_property_tax_no_mortgage", "Property tax (no mortgage)",
     "housing", "currency", "/year", "reds", 0),
    ("room_count_house_here", "Rooms per owner home", "housing", "decimal",
     "rooms", "teal", 1),
    ("room_count_apartments_here", "Rooms per rented home", "housing",
     "decimal", "rooms", "purples", 1),
    ("detached_house_value", "Detached house value (mean)", "housing",
     "currency", "", "reds", 0),
    ("attached_house_value", "Townhouse value (mean)", "housing",
     "currency", "", "oranges", 0),
    ("2_unit_house_value", "2-unit home value (mean)", "housing",
     "currency", "", "yellow_brown", 0),
    ("3_4_unit_house_value", "3-4 unit home value (mean)", "housing",
     "currency", "", "yellow_brown", 0),
    ("5+_unit_house_value", "5+ unit home value (mean)", "housing",
     "currency", "", "purples", 0),
    ("white_house_value", "Home value, White householders", "housing",
     "currency", "", "blues", 0),
    ("black_house_value", "Home value, Black householders", "housing",
     "currency", "", "purples", 0),
    ("hispanic_house_value", "Home value, Hispanic householders",
     "housing", "currency", "", "oranges", 0),
    ("other_race_house_value", "Home value, other-race householders",
     "housing", "currency", "", "yellow_brown", 0),
    ("mixed_race_house_value", "Home value, multiracial householders",
     "housing", "currency", "", "pinks", 0),
    ("high_school+", "High school or higher", "education", "percent", "",
     "greens", 1),
    ("bachelors+", "Bachelor's degree or higher", "education", "percent",
     "", "teal", 1),
    ("graduate+", "Graduate degree", "education", "percent", "",
     "purples", 1),
    ("student_private_1_8_here", "Private school students, grades 1-8",
     "education", "count", "students", "blues", 0),
    ("pct_student_private_1_8_here", "Private school share, grades 1-8",
     "education", "percent", "", "blues", 1),
    ("student_private_9_12_here", "Private school students, grades 9-12",
     "education", "count", "students", "purples", 0),
    ("pct_student_private_9_12_here", "Private school share, grades 9-12",
     "education", "percent", "", "purples", 1),
    ("student_undergrad_here", "Private college undergraduates",
     "education", "count", "students", "oranges", 0),
    ("pct_student_undergrad_here", "Private share of undergraduates",
     "education", "percent", "", "oranges", 1),
]

_IRS = [
    ("avg_agi", "Average adjusted gross income", "currency", "", "greens"),
    ("returns", "Tax returns filed", "count", "returns", "blues"),
    ("avg_wages", "Average wages (returns with wages)", "currency", "",
     "greens"),
    ("pct_returns_with_wages", "Returns with wages", "percent", "", "teal"),
    ("avg_taxable_interest", "Average taxable interest", "currency", "",
     "purples"),
    ("pct_returns_with_taxable_interest", "Returns with taxable interest",
     "percent", "", "purples"),
    ("avg_dividends", "Average dividends", "currency", "", "oranges"),
    ("pct_returns_with_dividends", "Returns with dividends", "percent", "",
     "oranges"),
]

# Where each dataset's values live: dataset -> {map level: source_imports geo}
LEVEL_GEOS = {
    "acs5": {"state": "state", "county": "county", "city": "place",
             "zip": "zcta"},
    "irs_soi": {"state": "state", "zip": "zip"},
    "census_geo": {"zip": "zcta"},
    "census_shapes": {"state": "state", "county": "county", "city": "place"},
    "three11": {"city": "place"},
}

# Land and water area: ZIP codes from the Gazetteer files, states, counties
# and cities from the boundary files (both in square miles).
_AREAS = [
    ("land_area", "Land area", "Square miles of land.", "greens"),
    ("water_area", "Water area",
     "Square miles of water (lakes, rivers and coastal water).", "blues"),
]
_AREA_DATASETS = {"state": "census_shapes", "county": "census_shapes",
                  "city": "census_shapes", "zip": "census_geo"}


def _datasets(dataset: str) -> dict:
    """{level: dataset} for a metric found at every level of one dataset."""
    return dict.fromkeys(LEVEL_GEOS[dataset], dataset)


def _description(text: str) -> str:
    return re.sub(r"\b20\d\d dollars", "inflation-adjusted dollars", text)


def metrics() -> list:
    """
    Static metric definitions (without years), in display order.
    `datasets` maps each level to the dataset holding the metric there.
    """
    acs = source_catalog.acs_metrics()
    out = []
    for mid, label, group, fmt, unit, palette, decimals in _ACS:
        spec = acs.get(mid, {})
        description = (
            "People per square mile of land (ACS population / Census land "
            "area)." if mid == "population_density"
            else _description(spec.get("label", "")))
        out.append({"id": mid, "column": mid, "label": label,
                    "group": group, "format": fmt, "unit": unit,
                    "decimals": decimals, "colors": PALETTES[palette],
                    "description": description,
                    "datasets": _datasets("acs5")})
    for mid, label, fmt, unit, palette in _IRS:
        out.append({"id": f"irs_{mid}", "column": mid, "label": label,
                    "group": "taxes", "format": fmt, "unit": unit,
                    "decimals": 1 if fmt == "percent" else 0,
                    "colors": PALETTES[palette],
                    "description": source_catalog.IRS_METRICS[mid],
                    "datasets": _datasets("irs_soi")})
    out.append({"id": "census_population", "column": "population",
                "label": "Population (decennial census)",
                "group": "population", "format": "count", "unit": "people",
                "decimals": 0, "colors": PALETTES["heat"],
                "description": "People counted by the decennial census.",
                "datasets": _datasets("census_geo")})
    out.append({"id": "census_housing_units", "column": "housing_units",
                "label": "Housing units (decennial census)",
                "group": "housing", "format": "count", "unit": "homes",
                "decimals": 0, "colors": PALETTES["blues"],
                "description": "Housing units counted by the decennial "
                               "census.",
                "datasets": _datasets("census_geo")})
    for mid, label, description, palette in _AREAS:
        out.append({"id": mid, "column": mid, "label": label,
                    "group": "geography", "format": "decimal",
                    "unit": "sq mi", "decimals": 2,
                    "colors": PALETTES[palette], "description": description,
                    "datasets": dict(_AREA_DATASETS)})
    for (suffix, col, label, fmt, unit, palette, decimals,
         desc) in three11_queries.MAP_311_METRICS:
        out.append({"id": f"three11_{suffix}", "column": col, "label": label,
                    "group": "three11", "format": fmt, "unit": unit,
                    "decimals": decimals, "colors": PALETTES[palette],
                    "description": desc,
                    "datasets": {"city": "three11"}})
    return out


def metric(metric_id: str):
    """One metric definition, or None."""
    return next((m for m in metrics() if m["id"] == metric_id), None)


def where(m: dict, level: str):
    """(dataset, source_imports geo) holding a metric at a level, or None."""
    dataset = m["datasets"].get(level)
    return (dataset, LEVEL_GEOS[dataset][level]) if dataset else None


def column_at(m: dict, level: str) -> str:
    """Column holding the metric in a level's table (IRS states: _state)."""
    if level == "state" and m["datasets"].get(level) == "irs_soi":
        return f"{m['column']}_state"
    return m["column"]
