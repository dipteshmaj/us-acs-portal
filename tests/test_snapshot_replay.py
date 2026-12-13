"""End-to-end replay test against the committed sample_us_data.db mini-fixture."""

import csv
import io
import json
from pathlib import Path

from fastapi.testclient import TestClient

from app import database
from app.main import app

ROOT = Path(__file__).resolve().parent.parent
SAMPLE_DB = ROOT / "verification" / "sample_us_data.db"
MANIFEST = ROOT / "verification" / "federal_manifest.json"


def test_sample_fixture_replays_exact_schemas(monkeypatch):
    monkeypatch.setattr(database, "DB_PATH", SAMPLE_DB)
    monkeypatch.setenv("US_REQUIRE_AUTH", "false")
    client = TestClient(app)

    res_zip = client.get("/api/export/sources", params={"min_zip": "00000", "max_zip": "99999"})
    assert res_zip.status_code == 200
    rows = list(csv.reader(io.StringIO(res_zip.text)))
    assert len(rows[0]) == 2325
    assert len(rows) - 1 == 11

    res_city = client.get("/api/export/cities", params={"include_311": "false"})
    assert res_city.status_code == 200
    crows = list(csv.reader(io.StringIO(res_city.text)))
    assert len(crows[0]) == 1799
    assert len(crows) - 1 == 3

    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    assert len(manifest["tables"]) == 101
    assert manifest["sample_fixture"]["zip_union_count"] == 11
    assert manifest["sample_fixture"]["place_union_count"] == 3
