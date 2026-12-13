"""
Tests for the primary-source importers (backend/app/sources) and the
/api/export/sources CSV. No network: downloads are replaced by fixtures.
"""

import csv
import io
import json
import logging
import math
import sqlite3
import sys
from pathlib import Path

import pytest
import httpx
from fastapi.testclient import TestClient

sys.path.insert(
    0, str(Path(__file__).resolve().parent.parent / "backend")
)

from app import database
from app.main import app
from app.routers import locations
from app.sources import (acs, census_geo, census_shapes, importer, irs,
                         links, store)

# Two real 2000 Gazetteer lines: 01001, and 38852 which crosses AL/MS.
GAZ_2000 = "\n".join([
    "MA01001 5-Digit ZCTA" + " " * 46 + "    16576     7279      31772937"
    "        122595   12.267600    0.047334 42.070610 -72.620290",
    "AL38852 5-Digit ZCTA" + " " * 46 + "       31        9       2710535"
    "             0    1.046548    0.000000 34.861111 -88.111111",
    "MS38852 5-Digit ZCTA" + " " * 46 + "     9084     4003     521000000"
    "       4000000  201.156808    1.544408 34.812345 -88.198765",
    "MA010HH 5-Digit ZCTA" + " " * 46 + "        0        0             0"
    "        100000    0.000000    0.038610 42.100000 -72.600000",
])


def _not_found(url):
    """The error httpx raises for a 404 (an unpublished table)."""
    request = httpx.Request("GET", url)
    return httpx.HTTPStatusError(
        "404", request=request, response=httpx.Response(404, request=request))


class TestCensusGeo:
    def test_2000_sums_state_parts_and_skips_water_codes(self):
        rows = {r[0]: r for r in census_geo.parse_2000(GAZ_2000)}
        assert set(rows) == {"01001", "38852"}
        assert rows["01001"][1:3] == (16576, 7279)
        zcta = rows["38852"]
        assert zcta[1] == 9115                      # 31 + 9084
        assert zcta[3] == pytest.approx(202.203356)  # land, sq mi
        assert zcta[7:9] == ("MS", "28")            # largest part's state

    def test_2020_state_and_county_from_largest_land_part(self):
        rel = (
            "\ufeffGEOID_ZCTA5_20|GEOID_COUNTY_20|AREALAND_PART\n"
            "59715|30031|701160150\n59715|30067|62626369\n"
            "|01003|5\n"
        )
        gaz = (
            "GEOID\tALAND_SQMI\tAWATER_SQMI\tINTPTLAT\tINTPTLONG\n"
            "59715\t462.6\t0.3\t45.7\t-110.9\n"
        )
        rows = census_geo.parse_tab(gaz, census_geo.dominant_counties(rel))
        assert len(rows) == 1
        row = rows[0]
        assert row[0] == "59715" and row[1] is None    # no 2020 counts
        assert row[7:] == ("MT", "30", "30031")


class TestIrs:
    def test_csv_averages_per_reporting_return_and_state_rows(self):
        text = (
            "STATEFIPS,STATE,ZIPCODE,AGI_STUB,N1,A00100,N00200,A00200,"
            "N00300,A00300,N00600,A00600\n"
            "25,MA,00000,0,1000,105130,800,80000,300,708.3,200,500\n"
            "25,MA,01001,0,9320,598810,7410,417584,3150,3713.9,1500,4500\n"
            "25,MA,01001,1,1,1,1,1,1,1,1,1\n"
            "25,MA,99999,0,5,5,5,5,5,5,5,5\n"
        )
        zips, states = irs.parse_csv(text)
        assert zips == [["01001", "25", 9320, 64250, 56354, 79.5, 1179,
                         33.8, 3000, 16.1]]
        assert states[0][:4] == ["25", "MA", 1000, 105130]

    def test_xls_rows_state_total_labelled_with_state_name(self):
        head = ["", "Number of returns", "Number of exemptions", "",
                "Adjusted Gross Income", "Salaries and Wages", "",
                "Taxable Interest", "", "Taxable Dividends", ""]
        rows = [
            ["Source: IRS"] + [""] * 10,
            head,
            ["ZIP Code &", "", "Total", "", "", "Number of returns",
             "Amount", "Number of returns", "Amount", "Number of returns",
             "Amount"],
            ["Gross Income", -1.0, -2.0, -3.0, -4.0, -5.0, -6.0, -7.0,
             -8.0, -9.0, -10.0],
            ["LOUISIANA", 1000.0, 0, 0, 62877.0, 800.0, 50000.0, 400.0,
             800.0, 100.0, 300.0],
            ["Under $10,000", 5.0, 0, 0, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0],
            [1001.0, 8417.0, 0, 0, 371383.0, 7060.0, 294216.0, 4729.0,
             5608.0, 2227.0, "*"],
        ]
        zips, state = irs.parse_xls_rows(rows, "LA")
        assert state[:4] == ["22", "LA", 1000, 62877]
        assert zips == [["01001", "22", 8417, 44123, 41674, 83.9, 1186,
                         56.2, None, 26.5]]

    def test_class_csv_sums_size_classes_in_dollar_units(self):
        text = (
            "state,zipcode,agi_class,n1,a00100,n00200,a00200\n"
            "MA,01001,1,1000,10000000,800,8000000\n"
            "MA,01001,2,1000,30000000,900,20000000\n"
            "MA,01001,1001,5,5,5,5\n"          # malformed (shifted) row
            "MA,00000,1,9,9,9,9\n"
        )
        (row,) = irs.parse_class_csv(text, unit=1)
        assert row[:6] == ["01001", "25", 2000, 20000, 16471, 85.0]
        assert row[6:] == [None, None, None, None]   # not in this file


class TestAcsFormulas:
    @staticmethod
    def _run(metric, values):
        return acs.evaluate(metric, lambda v: values[v][0],
                            lambda v: values[v][1])

    def test_value_sum_and_sentinels(self):
        vals = {"B1_001": (100.0, 10.0), "B1_002": (40.0, 3.0),
                "B1_003": (10.0, 4.0)}
        assert self._run({"kind": "value", "num": ["B1_001"]}, vals) == (
            100.0, 10.0)
        e, m = self._run({"kind": "sum", "num": ["B1_002", "-B1_003"]}, vals)
        assert (e, m) == (30.0, 5.0)
        assert math.isnan(acs.parse_estimate("-666666666"))
        assert acs.parse_moe("-555555555") == 0.0
        assert math.isnan(acs.parse_moe("-222222222"))

    def test_percent_uses_proportion_moe_and_ratio_fallback(self):
        # Proportion MOE: sqrt(MOE_n^2 - p^2 * MOE_d^2) / D
        e, m = self._run({"kind": "percent", "num": ["N"], "den": ["D"]},
                         {"N": (40.0, 8.0), "D": (100.0, 10.0)})
        assert e == 40.0 and m == pytest.approx(100 * math.sqrt(48) / 100)
        # Negative under the root -> Census guidance: use the ratio formula
        vals = {"N": (40.0, 3.0), "D": (100.0, 10.0), "Z": (0.0, 0.0)}
        _, m = self._run({"kind": "percent", "num": ["N"], "den": ["D"]},
                         vals)
        assert m == pytest.approx(5.0)
        e, m = self._run({"kind": "ratio", "num": ["N"], "den": ["D"]}, vals)
        assert e == 0.4 and m == pytest.approx(0.05)
        assert math.isnan(self._run(
            {"kind": "ratio", "num": ["N"], "den": ["Z"]}, vals)[0])

    def test_multi_cell_sum_applies_uniform_zero_cell_pruning(self):
        metric = {"kind": "percent", "num": ["A", "Z1", "Z2"], "den": ["D"]}
        vals = {
            "A": (20.0, 5.0),
            "Z1": (0.0, 12.0),
            "Z2": (0.0, 9.0),
            "D": (100.0, 10.0),
        }
        e, m = self._run(metric, vals)
        assert e == pytest.approx(20.0)
        # Only largest zero-cell MOE (12) is retained: num_m^2 = 5^2 + 12^2 = 169
        assert m == pytest.approx(100.0 * math.sqrt(169.0 - 0.04 * 100.0) / 100.0)

    def test_percent_complement_moe_prunes_zero_cells_and_keeps_estimate(self):
        # Estimate uses num/den (=90%), while MOE uses minority complement q=10%
        # with Handbook zero-cell pruning (only largest zero-cell MOE kept).
        metric = {
            "kind": "percent",
            "num": ["M1", "M2"],
            "moe_complement": ["L1", "Z1", "Z2"],
            "den": ["D"],
        }
        vals = {
            "M1": (50.0, 20.0), "M2": (40.0, 20.0),
            "L1": (10.0, 4.0), "Z1": (0.0, 12.0), "Z2": (0.0, 5.0),
            "D": (100.0, 10.0),
        }
        e, m = self._run(metric, vals)
        assert e == pytest.approx(90.0)
        # Complement sum MOE^2 = 4^2 + max(12, 5)^2 = 160; under = 160 - 0.1^2*100 = 159
        assert m == pytest.approx(100.0 * math.sqrt(159.0) / 100.0)

    def test_build_bulk_reads_zcta_county_and_state_rows(self):
        files = {
            "b01003": ["GEO_ID|B01003_E001|B01003_M001|",
                       "0400000US25|7000000|0|",
                       "0500000US25013|466000|0|",
                       "860Z200US01001|16234|1006|",
                       "860Z200US01002|-666666666|-222222222|"],
            "b25003": ["GEO_ID|B25003_E001|B25003_M001|B25003_E003|"
                       "B25003_M003",
                       "0400000US25|2700000|5000|1000000|4000",
                       "0500000US25013|180000|1000|60000|900",
                       "860Z200US01001|7000|200|1890|150"],
        }
        metrics = {
            "population": {"kind": "value", "num": ["B01003_001"]},
            "percent_renters_here": {"kind": "percent", "num": ["B25003_003"],
                                     "den": ["B25003_001"]},
            "percent_renters_state": {"kind": "percent", "geo": "state",
                                      "num": ["B25003_003"],
                                      "den": ["B25003_001"]},
        }

        def get_lines(url, keep):
            table = url.rsplit("-", 1)[1].split(".")[0]
            lines = files[table]
            return lines[:1] + [line for line in lines[1:] if keep(line)]

        land = {"zcta": {"01001": 11.5}, "county": {"25013": 617.6}}
        result = acs.build_bulk(2024, metrics, land=land, get_lines=get_lines)
        cols, rows = result["zcta"]
        assert [c for c, _ in cols] == [
            "zip_code", "population", "population_moe", "percent_renters_here",
            "percent_renters_here_moe", "population_density",
            "population_density_moe"]
        assert rows[0][:4] == ["01001", 16234, 1006, 27.0]
        assert rows[0][5:] == [1411.65, 87.48]
        assert rows[1] == ["01002"] + [None] * 6
        cols, rows = result["county"]
        assert [c for c, _ in cols][:3] == ["county_fips", "state",
                                            "population"]
        assert rows == [["25013", "MA", 466000, 0, 33.33, 0.46, 754.53, 0.0]]
        cols, rows = result["state"]
        assert [c for c, _ in cols] == [
            "state_fips", "state", "population", "population_moe",
            "percent_renters_here", "percent_renters_here_moe",
            "percent_renters_state", "percent_renters_state_moe"]
        assert rows[0][:5] == ["25", "MA", 7000000, 0, 37.04]
        assert rows[0][6] == 37.04

    def test_unpublished_table_leaves_its_metrics_empty(self):
        def get_lines(url, keep):
            if "b25077b" in url:
                raise _not_found(url)
            lines = ["GEO_ID|B01003_E001|B01003_M001",
                     "860Z200US01001|16234|1006"]
            return lines[:1] + [ln for ln in lines[1:] if keep(ln)]

        metrics = {
            "population": {"kind": "value", "num": ["B01003_001"]},
            "black_house_value": {"kind": "value", "num": ["B25077B_001"]},
        }
        result = acs.build_bulk(2021, metrics, get_lines=get_lines)
        assert result["zcta"][1] == [["01001", 16234, 1006, None, None]]

    def test_build_api_skips_unpublished_tables_and_nests_zctas(self):
        calls = []

        def get_json(url, params):
            calls.append((url, dict(params)))
            if url.endswith("groups/B01003.json"):
                return {"variables": {"B01003_001E": {}, "B01003_001M": {}}}
            if url.endswith(".json"):
                raise _not_found(url)             # B19013 absent that year
            if params["for"] == "state:*":
                return [["B01003_001E", "B01003_001M", "state"],
                        ["6547629", "0", "25"]]
            if params["for"] == "county:*":
                return [["B01003_001E", "B01003_001M", "state", "county"],
                        ["466000", "0", "25", "013"]]
            if params["for"] == "place:*":
                return [["B01003_001E", "B01003_001M", "state", "place"],
                        ["650000", "100", "25", "07000"]]
            return [["B01003_001E", "B01003_001M", "state",
                     "zip code tabulation area"],
                    ["16769", "523", "25", "01001"],
                    ["16769", "523", "09", "01001"]]   # in two states

        metrics = {
            "population": {"kind": "value", "num": ["B01003_001"]},
            "median_household_income": {"kind": "value",
                                        "num": ["B19013_001"]},
            "population_state": {"kind": "value", "geo": "state",
                                 "num": ["B01003_001"]},
        }
        result = acs.build_api(2015, metrics, "KEY", get_json)
        assert result["zcta"][1] == [["01001", 16769, 523, None, None]]
        assert result["place"][1] == [["2507000", "MA", 650000, 100, None,
                                       None]]
        assert result["county"][1] == [["25013", "MA", 466000, 0, None,
                                        None]]
        assert result["state"][1] == [["25", "MA", 6547629, 0, None, None,
                                       6547629, 0]]
        data_calls = [p for u, p in calls if not u.endswith(".json")]
        assert data_calls[0]["get"] == "B01003_001E,B01003_001M"
        assert data_calls[0]["in"] == "state:*" and data_calls[0]["key"]
        assert result["url"] == "https://api.census.gov/data/2015/acs/acs5"


def test_api_key_stays_out_of_logs_and_errors(monkeypatch, caplog):
    def fake_get(url, params, **_):
        request = httpx.Request("GET", url, params=params)
        logging.getLogger("httpx").info(
            'HTTP Request: %s %s "%s"', request.method, request.url,
            "HTTP/1.1 400 Bad Request")
        return httpx.Response(400, request=request)

    monkeypatch.setattr(importer.httpx, "get", fake_get)
    with caplog.at_level(logging.INFO, logger="httpx"):
        with pytest.raises(httpx.HTTPStatusError) as err:
            importer.api_get_json(
                "https://api.census.gov/data/2015/acs/acs5",
                {"get": "B01003_001E", "key": "SECRET"})
    assert err.value.response.status_code == 400
    assert "SECRET" not in str(err.value)
    assert "SECRET" not in caplog.text and "key=<hidden>" in caplog.text


def test_acs_density_uses_the_decades_zcta_land_areas(tmp_path):
    conn = sqlite3.connect(tmp_path / "db.sqlite")
    for year, land in ((2010, 10.0), (2020, 12.5)):
        store.replace_table(conn, f"census_geo_{year}", census_geo.COLUMNS, [
            ("01001", None, None, land, 0.1, 42.0, -72.6, "MA", "25",
             "25013")])
        store.record_import(conn, "census_geo", year, "zcta",
                            f"census_geo_{year}", 1, "u")
    assert importer.land_areas(conn, 2015)["zcta"] == {"01001": 10.0}
    assert importer.land_areas(conn, 2020)["zcta"] == {"01001": 10.0}
    assert importer.land_areas(conn, 2021)["zcta"] == {"01001": 12.5}


def test_import_records_which_columns_hold_values(tmp_path):
    conn = sqlite3.connect(tmp_path / "db.sqlite")
    cols = [("zip_code", "TEXT"), ("a", "NUMERIC"), ("b", "NUMERIC")]
    store.replace_table(conn, "t", cols, [("01001", 1.0, None)])
    store.record_import(conn, "acs5", 2015, "zcta", "t", 1, "u")
    assert store.filled_columns(conn, "t") == {"zip_code", "a"}
    conn.execute("DELETE FROM source_columns")    # imported before coverage
    conn.commit()
    assert store.filled_columns(conn, "t") is None
    assert store.backfill_columns(conn) == ["t"]
    assert store.filled_columns(conn, "t") == {"zip_code", "a"}
    assert store.backfill_columns(conn) == []


def test_replace_table_is_atomic_and_records_import(tmp_path):
    conn = sqlite3.connect(tmp_path / "db.sqlite")
    cols = [("zip_code", "TEXT"), ("v", "NUMERIC")]
    store.replace_table(conn, "t", cols, [("01001", 1.0)])
    store.replace_table(conn, "t", cols, [("01002", 2.5)])
    assert conn.execute("SELECT * FROM t").fetchall() == [("01002", 2.5)]
    assert not conn.execute(
        "SELECT name FROM sqlite_master WHERE name = 't__new'").fetchall()
    store.record_import(conn, "acs5", 2024, "zcta", "t", 1, "u")
    store.record_import(conn, "acs5", 2024, "zcta", "t", 2, "u2")
    (row,) = store.imports(conn)
    assert (row["rows"], row["source_url"]) == (2, "u2")


def _source_db(path):
    conn = sqlite3.connect(path)
    store.replace_table(
        conn, "census_geo_2020",
        census_geo.COLUMNS,
        [("01001", None, None, 11.5, 0.8, 42.0, -72.6, "MA", "25", "25013")])
    store.replace_table(
        conn, "acs5_2023",
        [("zip_code", "TEXT"), ("median_household_income", "NUMERIC"),
         ("median_household_income_moe", "NUMERIC")],
        [("01001", 71924, 9469)])
    store.replace_table(
        conn, "acs5_2024",
        [("zip_code", "TEXT"), ("median_household_income", "NUMERIC"),
         ("median_household_income_moe", "NUMERIC")],
        [("01001", 75342, 11300), ("01002", 60000, 5000)])
    store.replace_table(
        conn, "acs5_state_2024",
        [("state_fips", "TEXT"), ("state", "TEXT"),
         ("median_house_value_state", "NUMERIC"),
         ("median_house_value_state_moe", "NUMERIC")],
        [("25", "MA", 607400, 1500)])
    store.replace_table(conn, "irs_soi_2020", irs.ZIP_COLUMNS,
                        [["00501", "36"] + [10] * 8])
    store.replace_table(conn, "census_shapes_zcta_2020",
                        census_shapes.COLUMNS,
                        [("01001", "01001", None, None, 11.5, 0.8,
                          '{"type":"Point","coordinates":[0,0]}', None)])
    for dataset, year, geo, table in [
            ("census_geo", 2020, "zcta", "census_geo_2020"),
            ("acs5", 2023, "zcta", "acs5_2023"),
            ("acs5", 2024, "zcta", "acs5_2024"),
            ("acs5", 2024, "state", "acs5_state_2024"),
            ("irs_soi", 2020, "zip", "irs_soi_2020"),
            ("census_shapes", 2020, "zcta", "census_shapes_zcta_2020")]:
        store.record_import(conn, dataset, year, geo, table, 1, "u")
    conn.close()


@pytest.fixture
def client(tmp_path, monkeypatch):
    db_path = tmp_path / "us_data.db"
    _source_db(db_path)
    monkeypatch.setattr(database, "DB_PATH", db_path)
    app.dependency_overrides[locations.require_export_access] = lambda: None
    yield TestClient(app)
    app.dependency_overrides.clear()


class TestSourcesExport:
    def test_one_row_per_zip_with_years_and_moe_side_by_side(self, client):
        res = client.get("/api/export/sources",
                         params={"min_zip": "00000", "max_zip": "99999"})
        rows = list(csv.reader(io.StringIO(res.text)))
        header = rows[0]
        assert header[:3] == ["zip_code", "state", "county_fips"]
        i = header.index("median_household_income_acs5_2023")
        assert header[i:i + 4] == [
            "median_household_income_acs5_2023",
            "median_household_income_acs5_2023_moe",
            "median_household_income_acs5_2024",
            "median_household_income_acs5_2024_moe"]
        assert "median_house_value_state_acs5_2024" in header
        assert "returns_irs_soi_2020" in header
        assert not [c for c in header if "geojson" in c]   # no map outlines
        by_zip = {r[0]: dict(zip(header, r)) for r in rows[1:]}
        assert sorted(by_zip) == ["00501", "01001", "01002"]
        z = by_zip["01001"]
        assert (z["state"], z["county_fips"]) == ("MA", "25013")
        assert z["median_household_income_acs5_2024"] == "75342"
        assert z["median_house_value_state_acs5_2024"] == "607400"
        assert by_zip["00501"]["state"] == "NY"     # from the IRS row
        assert by_zip["01002"]["median_house_value_state_acs5_2024"] == ""

    def test_export_requires_login(self, client, monkeypatch):
        app.dependency_overrides.clear()
        monkeypatch.setenv("US_REQUIRE_AUTH", "true")
        res = client.get("/api/export/sources",
                         params={"min_zip": "01001", "max_zip": "01001"})
        assert res.status_code == 403
        # Public bounded sample works without login
        sample = client.get("/api/export/sources/sample")
        assert sample.status_code == 200
        assert "zip_code,state,county_fips" in sample.text.splitlines()[0]

    def test_sources_catalog_lists_years_mapping_and_attribution(self, client):
        body = client.get("/api/sources").json()
        years = {d["dataset"]: d["years"] for d in body["datasets"]}
        assert years == {"census_geo": [2020], "census_shapes": [2020],
                         "acs5": [2023, 2024], "irs_soi": [2020]}
        details = body["acs_metric_details"]
        assert details["population"]["moe_method"] == "published"
        assert details["high_school+"]["moe_method"] == "approx_complement_pruned"
        assert details["bachelors+"]["moe_method"] == "approx_proportion_pruned"
        assert details["population_density"]["moe_method"] == "linear_area_scale"
        mapping = body["city_data_mapping"]
        assert mapping["AGI_2020_here"] == {
            "dataset": "irs_soi", "year": 2020, "column": "avg_agi"}
        assert mapping["population_<year>"]["column"] == "population"
        assert {"cost_of_living_index", "lesbian", "gay"} <= set(
            body["city_data_unmapped"])
        assert not any("Data API" in a for a in body["attribution"])
        assert "zcta_boundary_transition" in body["comparability_notes"]

    def test_public_federal_snapshot_endpoints(self, client, tmp_path):
        app.dependency_overrides.clear()
        snap_dir = tmp_path / "snapshots"
        snap_dir.mkdir()
        (snap_dir / "federal_manifest.json").write_text(
            json.dumps({"snapshot": {"gzip_sha256": "abc123"}}),
            encoding="utf-8",
        )
        (snap_dir / "us_federal_20261213.db.gz").write_bytes(b"fake-gz")
        m_res = client.get("/api/snapshot/federal_manifest.json")
        assert m_res.status_code == 200
        assert m_res.json()["snapshot"]["gzip_sha256"] == "abc123"
        g_res = client.get("/api/snapshot/us_federal.db.gz")
        assert g_res.status_code == 200
        assert g_res.headers.get("x-content-sha256") == "abc123"
        assert g_res.content == b"fake-gz"
        v_dir = snap_dir / "v2026.12.13-r2"
        v_dir.mkdir()
        (v_dir / "federal_manifest.json").write_text(
            json.dumps({"snapshot": {"gzip_sha256": "def456"}}),
            encoding="utf-8",
        )
        (v_dir / "us_federal_20261213_r2.db.gz").write_bytes(b"v2-gz")
        vg = client.get(
            "/api/snapshot/v2026.12.13-r2/us_federal_20261213_r2.db.gz"
        )
        assert vg.status_code == 200
        assert "immutable" in (vg.headers.get("cache-control") or "")
        assert vg.headers.get("x-content-sha256") == "def456"
        assert vg.content == b"v2-gz"
        bad = client.get("/api/snapshot/v2026.12.13-r2/other.db")
        assert bad.status_code == 404


def test_import_missing_skips_imported_years_and_isolates_failures(
        tmp_path, monkeypatch):
    db_path = tmp_path / "us_data.db"
    _source_db(db_path)
    monkeypatch.setattr(database, "DB_PATH", db_path)
    monkeypatch.setattr(importer, "census_api_key", lambda: "")
    monkeypatch.setattr(importer, "is_published", lambda *a: True)
    calls = []

    def fake_import(_conn, dataset, year, _api_key=""):
        calls.append((dataset, year))
        if year == 2022:
            raise RuntimeError("boom")
        return [(f"{dataset}_{year}", 1)]

    monkeypatch.setattr(importer, "import_year", fake_import)
    results = importer.import_missing(datasets=["acs5"],
                                      years=[2022, 2023, 2024, 2025])
    assert calls == [("acs5", 2022), ("acs5", 2025)]
    assert results[0]["error"] == "boom"
    assert results[1]["tables"] == [("acs5_2025", 1)]


def test_acs_formula_subtracts_and_links_each_table_once():
    text, tables, exact = links.acs_formula("now_married")
    assert text == ("(B12001_004 − B12001_007 + B12001_013 − B12001_016)"
                    " ÷ B12001_001 × 100")
    assert (tables, exact) == (["B12001"], False)
    assert links.acs_formula("median_household_income") == (
        "B19013_001", ["B19013"], True)


def test_published_rows_link_computed_metrics_to_census_figures():
    from app import map_catalog  # pylint: disable=import-outside-toplevel
    now = links.describe(map_catalog.metric("now_married"), ["zip", "state"])
    assert now["zip"]["published"]["table"] == "S1201"
    assert now["zip"]["published"]["row"].startswith(
        "Now married (except separated)")
    assert 2024 in now["state"]["published"]["years"]
    income = links.describe(map_catalog.metric("median_household_income"),
                            ["zip"])
    assert "published" not in income["zip"]     # B19013 shows it as is


def test_zcta_outlines_are_simplified_at_two_resolutions():
    ring = [[-72.6 + 0.00001 * i, 42.0] for i in range(100)] + [
        [-72.599, 42.001], [-72.6, 42.001], [-72.6, 42.0]]
    rows = census_shapes.zcta_rows([(
        {"GEOID20": "01001", "ALAND20": 2589988.110336, "AWATER20": 0},
        {"type": "Polygon", "coordinates": [ring]})])
    zcta, name, _, _, land, water, detail, lo = rows[0]
    assert (zcta, name, land, water) == ("01001", "01001", 1.0, 0.0)
    # 100 points on a straight edge collapse to its two ends
    assert len(json.loads(detail)["coordinates"][0]) <= 5
    assert json.loads(lo)["type"] == "Polygon"


def test_place_outlines_disambiguate_duplicates_and_store_point():
    ring = [[-71.1, 42.3], [-71.0, 42.3], [-71.0, 42.4], [-71.1, 42.4],
            [-71.1, 42.3]]
    poly = {"type": "Polygon", "coordinates": [ring]}
    rows = census_shapes.place_rows([
        ({"GEOID": "2507000", "STATEFP": "25", "NAME": "Boston",
          "NAMELSAD": "Boston city", "ALAND": 2589988.110336, "AWATER": 0},
         poly),
        ({"GEOID": "2567000", "STATEFP": "25", "NAME": "Salem",
          "NAMELSAD": "Salem city", "ALAND": 2589988.110336, "AWATER": 0},
         poly),
        ({"GEOID": "2567001", "STATEFP": "25", "NAME": "Salem",
          "NAMELSAD": "Salem CDP", "ALAND": 2589988.110336, "AWATER": 0},
         poly),
    ])
    by_id = {r[0]: r for r in rows}
    assert by_id["2507000"][1] == "Boston"
    assert by_id["2567000"][1] == "Salem city"
    assert by_id["2567001"][1] == "Salem CDP"
    assert 42.3 <= by_id["2507000"][8] <= 42.4
    assert -71.1 <= by_id["2507000"][9] <= -71.0
