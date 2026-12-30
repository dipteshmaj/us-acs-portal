"""Page accounting and full 4-workload CSV replay of the released snapshot.

Replays MA (01001-02791), CA (90001-96162), National (00000-99999), and
Federal All-Cities (include_311=false) directly against the decompressed
released federal SQLite snapshot and writes full 64-hex SHA-256 digests and
exact integer page-count accounting to JSON:

    python scripts/verify_snapshot_replay.py us_federal_20261213_r2.db \
        verification/snapshot_replay_verify.json
"""

import csv
import hashlib
import io
import json
from pathlib import Path
import sqlite3
import sys
import time

ROOT = next(p for p in Path(__file__).resolve().parents
            if (p / "backend" / "app").is_dir())
sys.path.insert(0, str(ROOT / "backend"))
from app.routers import sources  # pylint: disable=wrong-import-position


def compute_page_accounting(db_path: Path) -> dict:
    """Return exact disjoint integer page counts summing to PRAGMA page_count."""
    conn = sqlite3.connect(str(db_path))
    try:
        page_size = conn.execute("PRAGMA page_size").fetchone()[0]
        page_count = conn.execute("PRAGMA page_count").fetchone()[0]
        freelist_count = conn.execute("PRAGMA freelist_count").fetchone()[0]
        idx_parent = dict(conn.execute(
            "SELECT name, tbl_name FROM sqlite_master WHERE type='index'"
        ).fetchall())
        tbl_pages = {}
        for name, pages in conn.execute(
            "SELECT name, COUNT(*) FROM dbstat GROUP BY name"
        ):
            parent = idx_parent.get(name, name)
            tbl_pages[parent] = tbl_pages.get(parent, 0) + pages
    finally:
        conn.close()

    buckets = {
        "acs5": 0, "census_shapes": 0, "irs_soi": 0, "census_geo": 0,
        "federal_meta": 0, "sqlite_internal": 0,
    }
    internal_detail = {}
    for tbl, pg in tbl_pages.items():
        if tbl.startswith("acs5_"):
            buckets["acs5"] += pg
        elif tbl.startswith("census_shapes_"):
            buckets["census_shapes"] += pg
        elif tbl.startswith("irs_soi_"):
            buckets["irs_soi"] += pg
        elif tbl.startswith("census_geo_"):
            buckets["census_geo"] += pg
        elif tbl in ("source_imports", "source_columns"):
            buckets["federal_meta"] += pg
        else:
            buckets["sqlite_internal"] += pg
            internal_detail[tbl] = pg

    assert sum(buckets.values()) + freelist_count == page_count
    return {
        "page_size": page_size,
        "page_count": page_count,
        "freelist_count": freelist_count,
        "total_mib": round(page_count * page_size / 1048576, 4),
        "buckets_pages": buckets,
        "buckets_mib": {
            k: round(v * page_size / 1048576, 4) for k, v in buckets.items()
        },
        "internal_detail_pages": internal_detail,
    }


def _hash_stream(header: list, rows_iter) -> dict:
    t0 = time.time()
    digest = hashlib.sha256()
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(header)
    nrows = 0
    nbytes = 0
    for row in rows_iter:
        nrows += 1
        writer.writerow(row)
        if buf.tell() > 65536:
            chunk = buf.getvalue().encode("utf-8")
            digest.update(chunk)
            nbytes += len(chunk)
            buf.seek(0)
            buf.truncate(0)
    tail = buf.getvalue().encode("utf-8")
    digest.update(tail)
    nbytes += len(tail)
    full = digest.hexdigest()
    return {
        "rows": nrows,
        "cols": len(header),
        "bytes": nbytes,
        "sha256": full,
        "sha256_prefix12": full[:12],
        "elapsed_s": round(time.time() - t0, 2),
    }


def main():
    snap_db, out_json = Path(sys.argv[1]), Path(sys.argv[2])
    pages = compute_page_accounting(snap_db)

    hdb = hashlib.sha256()
    with snap_db.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            hdb.update(chunk)
    snap_sha = hdb.hexdigest()

    conn = sqlite3.connect(f"file:{snap_db}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        workloads = {}
        for label, start, end in (
            ("MA_01001_02791", "01001", "02791"),
            ("CA_90001_96162", "90001", "96162"),
            ("National_00000_99999", "00000", "99999"),
        ):
            plan = sources.export_plan(conn, read_only=True)
            workloads[label] = _hash_stream(
                plan["header"], sources.export_rows(conn, plan, start, end)
            )
        plan_c = sources.city_export_plan(conn, include_311=False, read_only=True)
        workloads["Cities_Federal_all"] = _hash_stream(
            plan_c["header"], sources.city_export_rows(conn, plan_c)
        )
    finally:
        conn.close()

    result = {
        "snapshot_version": "v2026.12.13-r2",
        "snapshot_db_sha256": snap_sha,
        "verified_at_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "page_accounting": pages,
        "workloads": workloads,
    }
    out_json.write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
