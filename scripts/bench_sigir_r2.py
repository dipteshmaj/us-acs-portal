"""SIGIR 2027 R2 isolated-subprocess benchmarks, interference audit, and public fixture builder.

Archived results come from our production server: the database behind the
public site, which holds the released federal tables among others, and its API
at `http://127.0.0.1:5008`.
"""

import argparse
import concurrent.futures
import csv
import hashlib
import io
import json
import os
import resource
import sqlite3
import statistics
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

ROOT = next(p for p in Path(__file__).resolve().parents
            if (p / "backend" / "app").is_dir())
sys.path.insert(0, str(ROOT / "backend"))
BACKEND = str(ROOT / "backend")


def _rss_mib() -> float:
    return round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024, 1)


def _consume(header, rows_iter, t0):
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(header)
    ttfr = tfc = None
    total_bytes = rcnt = 0
    digest = hashlib.sha256()
    for row in rows_iter:
        writer.writerow(row)
        rcnt += 1
        if ttfr is None:
            ttfr = (time.perf_counter() - t0) * 1000
        if buf.tell() > 65536:
            chunk = buf.getvalue().encode("utf-8")
            if tfc is None:
                tfc = (time.perf_counter() - t0) * 1000
            total_bytes += len(chunk)
            digest.update(chunk)
            buf.seek(0)
            buf.truncate(0)
    chunk = buf.getvalue().encode("utf-8")
    if tfc is None:
        tfc = (time.perf_counter() - t0) * 1000
    total_bytes += len(chunk)
    digest.update(chunk)
    return {
        "rows": rcnt,
        "bytes": total_bytes,
        "mb": round(total_bytes / 1e6, 2),
        "ttfr_ms": round(ttfr or tfc, 1),
        "tfc_ms": round(tfc, 1),
        "total_s": round(time.perf_counter() - t0, 3),
        "sha256": digest.hexdigest()[:12],
    }


def _chunked_key_rows(conn, plan, start, end, chunk_size=250):
    """Practical bounded-memory baseline: union keys first, then batch IN queries."""
    from app.sources import catalog  # pylint: disable=import-outside-toplevel,import-error

    all_keys = set()
    for tbl in plan["zip_tables"]:
        all_keys.update(
            r[0] for r in conn.execute(
                f'SELECT zip_code FROM "{tbl}" WHERE zip_code BETWEEN ? AND ?',
                (start, end),
            )
        )
    sorted_keys = sorted(all_keys)
    n_tbls = len(plan["zip_tables"])

    def first(current, sources):
        for ti, ci in sources:
            if current[ti] is not None and current[ti][ci] is not None:
                return current[ti][ci]
        return None

    for i in range(0, len(sorted_keys), chunk_size):
        batch = sorted_keys[i:i + chunk_size]
        marks = ",".join("?" for _ in batch)
        data = {z: [None] * n_tbls for z in batch}
        for ti, tbl in enumerate(plan["zip_tables"]):
            sql = f'SELECT * FROM "{tbl}" WHERE zip_code IN ({marks})'
            for rec in conn.execute(sql, batch):
                data[rec[0]][ti] = rec
        for z in batch:
            cur = data[z]
            fips = first(cur, plan["state_fips_from"])
            row = [z, catalog.STATE_FIPS.get(fips), first(cur, plan["county_from"])]
            for lvl, ti, ci in plan["columns"]:
                src = cur[ti] if lvl == 0 else plan["state_rows"][ti].get(fips)
                row.append(src[ci] if src is not None else None)
            yield row


def _run_one_worker(mode, start, end):
    # pylint: disable=import-outside-toplevel,import-error
    from app.database import get_db
    from app.routers.sources import (
        city_export_plan, city_export_rows, export_plan, export_rows,
    )
    from app.sources import catalog

    idle_rss = _rss_mib()
    t0 = time.perf_counter()
    conn = get_db()
    conn.execute("BEGIN")

    if mode == "stream":
        plan = export_plan(conn, read_only=True)
        post_plan_rss = _rss_mib()
        res = _consume(plan["header"], export_rows(conn, plan, start, end), t0)
        res["idle_rss_mib"] = idle_rss
        res["post_plan_rss_mib"] = post_plan_rss
        res["peak_rss_mib"] = _rss_mib()
    elif mode == "chunked":
        plan = export_plan(conn, read_only=True)
        post_plan_rss = _rss_mib()
        res = _consume(plan["header"], _chunked_key_rows(conn, plan, start, end, 250), t0)
        res["idle_rss_mib"] = idle_rss
        res["post_plan_rss_mib"] = post_plan_rss
        res["peak_rss_mib"] = _rss_mib()
    elif mode == "dict_baseline":
        plan = export_plan(conn, read_only=True)
        post_plan_rss = _rss_mib()
        data = {}
        n_tbls = len(plan["zip_tables"])
        for ti, tbl in enumerate(plan["zip_tables"]):
            sql = f'SELECT * FROM "{tbl}" WHERE zip_code BETWEEN ? AND ?'
            for rec in conn.execute(sql, (start, end)):
                data.setdefault(rec[0], [None] * n_tbls)[ti] = rec

        def first(current, sources):
            for ti, ci in sources:
                if current[ti] is not None and current[ti][ci] is not None:
                    return current[ti][ci]
            return None

        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(plan["header"])
        for z in sorted(data):
            cur = data[z]
            fips = first(cur, plan["state_fips_from"])
            row = [z, catalog.STATE_FIPS.get(fips), first(cur, plan["county_from"])]
            for lvl, ti, ci in plan["columns"]:
                src = cur[ti] if lvl == 0 else plan["state_rows"][ti].get(fips)
                row.append(src[ci] if src is not None else None)
            writer.writerow(row)
        payload = buf.getvalue().encode("utf-8")
        elapsed = time.perf_counter() - t0
        res = {
            "rows": len(data),
            "bytes": len(payload),
            "mb": round(len(payload) / 1e6, 2),
            "ttfr_ms": round(elapsed * 1000, 1),
            "tfc_ms": round(elapsed * 1000, 1),
            "total_s": round(elapsed, 3),
            "sha256": hashlib.sha256(payload).hexdigest()[:12],
            "idle_rss_mib": idle_rss,
            "post_plan_rss_mib": post_plan_rss,
            "peak_rss_mib": _rss_mib(),
        }
    elif mode == "cities_fed":
        plan = city_export_plan(conn, include_311=False, read_only=True)
        post_plan_rss = _rss_mib()
        res = _consume(plan["header"], city_export_rows(conn, plan), t0)
        res["cols"] = len(plan["header"])
        res["idle_rss_mib"] = idle_rss
        res["post_plan_rss_mib"] = post_plan_rss
        res["peak_rss_mib"] = _rss_mib()
    elif mode == "concurrent4":
        conn.rollback()
        conn.close()

        def one():
            t_s = time.perf_counter()
            c = get_db()
            c.execute("BEGIN")
            p = export_plan(c, read_only=True)
            r = _consume(p["header"], export_rows(c, p, start, end), t_s)
            c.rollback()
            c.close()
            return r

        t_wall0 = time.perf_counter()
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as ex:
            subs = [f.result() for f in [ex.submit(one) for _ in range(4)]]
        wall = time.perf_counter() - t_wall0
        res = {
            "rows": sum(s["rows"] for s in subs),
            "mb": round(sum(s["bytes"] for s in subs) / 1e6, 2),
            "ttfr_ms": round(statistics.median(s["ttfr_ms"] for s in subs), 1),
            "total_s": round(wall, 3),
            "stream_med_s": round(statistics.median(s["total_s"] for s in subs), 3),
            "sha256_unique": sorted({s["sha256"] for s in subs}),
            "idle_rss_mib": idle_rss,
            "peak_rss_mib": _rss_mib(),
        }
        print(json.dumps(res))
        return

    conn.rollback()
    conn.close()
    print(json.dumps(res))


def run_fresh_reps(mode, start, end, reps):
    runs = []
    for _ in range(reps):
        out = subprocess.check_output(
            [sys.executable, __file__, "--worker", mode, start, end],
            cwd=BACKEND,
            timeout=300,
        ).decode("utf-8").strip()
        runs.append(json.loads(out))
    return {
        "mode": mode,
        "range": f"{start}-{end}" if start else "all",
        "reps": reps,
        "rows": runs[0]["rows"],
        "mb": runs[0]["mb"],
        "ttfr_ms_med": round(statistics.median(r["ttfr_ms"] for r in runs), 1),
        "ttfr_ms_all": [r["ttfr_ms"] for r in runs],
        "total_s_med": round(statistics.median(r["total_s"] for r in runs), 3),
        "total_s_all": [r["total_s"] for r in runs],
        "peak_rss_mib_med": round(statistics.median(r["peak_rss_mib"] for r in runs), 1),
        "peak_rss_mib_all": [r["peak_rss_mib"] for r in runs],
        "idle_rss_mib_med": round(statistics.median(r["idle_rss_mib"] for r in runs), 1),
        "post_plan_rss_mib_med": (
            round(statistics.median(r["post_plan_rss_mib"] for r in runs), 1)
            if "post_plan_rss_mib" in runs[0] else None
        ),
        "sha256": runs[0].get("sha256") or runs[0].get("sha256_unique"),
        "cols": runs[0].get("cols"),
    }


def bench_http_interference():
    """Measure live uvicorn p50/p95 latencies idle vs during an active National export."""
    base = "http://127.0.0.1:5008"
    endpoints = {
        "map_state": "/api/map/state?metric=median_household_income",
        "map_county": "/api/map/county?metric=median_household_income",
        "shapes_city_bbox": "/api/shapes/city?bbox=40.35,-80.10,40.50,-79.85",
        "profile_pgh": "/api/profile/city/4261000",
        "sample_zip_csv": "/api/export/sources/sample",
    }

    def measure_once(path):
        t0 = time.perf_counter()
        with urllib.request.urlopen(base + path, timeout=60) as r:
            body = r.read()
        return (time.perf_counter() - t0) * 1000, len(body)

    def run_suite(n_reps=15):
        out = {}
        for name, path in endpoints.items():
            # 2 warm-up calls
            measure_once(path)
            vals = []
            sz = 0
            for _ in range(n_reps):
                ms, sz = measure_once(path)
                vals.append(ms)
            vals.sort()
            p95 = vals[min(int(0.95 * len(vals)), len(vals) - 1)]
            out[name] = {
                "n": n_reps,
                "bytes": sz,
                "p50_ms": round(statistics.median(vals), 1),
                "p95_ms": round(p95, 1),
                "max_ms": round(vals[-1], 1),
            }
        return out

    idle = run_suite(15)

    # Start a live background National CSV export against uvicorn via an ephemeral internal test?
    # Even simpler & faithful: run a real 39,522-row export_rows() stream on a thread inside uvicorn's
    # exact host CPU + disk while querying uvicorn, OR trigger /api/export/sources via a valid local
    # signed session cookie? Let's run a real single-worker uvicorn interference test on port 5099
    # with auth override so the National stream runs INSIDE the exact same single-worker uvicorn event
    # loop + threadpool as the interactive HTTP requests!
    script = f"""
import sys
sys.path.insert(0, {BACKEND!r})
import uvicorn
from app.main import app
from app.routers import locations
app.dependency_overrides[locations.require_export_access] = lambda: None
uvicorn.run(app, host='127.0.0.1', port=5099, log_level='error')
"""
    with subprocess.Popen(
        [sys.executable, "-c", script], cwd=BACKEND
    ) as srv:
        try:
            for _ in range(30):
                try:
                    with urllib.request.urlopen(
                        "http://127.0.0.1:5099/api/sources", timeout=2
                    ) as probe:
                        probe.read()
                    break
                except Exception:
                    time.sleep(0.25)

            stop_flag = threading.Event()
            stream_stats = {"bytes": 0, "ttfr_ms": None, "runs": 0}

            def bg_national():
                while not stop_flag.is_set():
                    t0 = time.perf_counter()
                    with urllib.request.urlopen(
                        "http://127.0.0.1:5099/api/export/sources?min_zip=00000&max_zip=99999",
                        timeout=180,
                    ) as r:
                        first = r.read(65536)
                        if stream_stats["ttfr_ms"] is None:
                            stream_stats["ttfr_ms"] = round((time.perf_counter() - t0) * 1000, 1)
                        stream_stats["bytes"] += len(first)
                        while not stop_flag.is_set():
                            chunk = r.read(65536)
                            if not chunk:
                                break
                            stream_stats["bytes"] += len(chunk)
                    stream_stats["runs"] += 1

            th = threading.Thread(target=bg_national, daemon=True)
            th.start()
            time.sleep(1.5)  # let National stream reach steady state

            under_load = {}
            for name, path in endpoints.items():
                vals = []
                sz = 0
                for _ in range(15):
                    t0 = time.perf_counter()
                    with urllib.request.urlopen("http://127.0.0.1:5099" + path, timeout=60) as r:
                        body = r.read()
                    vals.append((time.perf_counter() - t0) * 1000)
                    sz = len(body)
                vals.sort()
                p95 = vals[min(int(0.95 * len(vals)), len(vals) - 1)]
                under_load[name] = {
                    "n": 15,
                    "bytes": sz,
                    "p50_ms": round(statistics.median(vals), 1),
                    "p95_ms": round(p95, 1),
                    "max_ms": round(vals[-1], 1),
                }
            stop_flag.set()
            th.join(timeout=5)
        finally:
            srv.terminate()
            srv.wait(timeout=10)

    return {
        "idle_live_port_5008": idle,
        "under_national_export_single_worker_5099": under_load,
        "bg_stream_stats": stream_stats,
    }


def verify_post_backfill_bachelors():
    """Re-verify 2024 ZCTA & Place bachelors+ against live Census S1501 after backfill."""
    import yaml  # pylint: disable=import-outside-toplevel
    with open(ROOT / "backend" / "config.yaml", encoding="utf-8") as fh:
        cfg = yaml.safe_load(fh)
    key = (cfg.get("census") or {}).get("api_key") or (cfg.get("census") or {}).get("key") or ""
    conn = sqlite3.connect(ROOT / "backend" / "data" / "us_data.db")
    out = {}
    for label, tbl, pk, gfor in (
        ("2024_State", "acs5_state_2024", "state_fips", "state:*"),
        ("2024_County", "acs5_county_2024", "county_fips", "county:*"),
        ("2024_Place", "acs5_place_2024", "place_geoid", "place:*"),
        ("2024_ZCTA", "acs5_2024", "zip_code", "zip%20code%20tabulation%20area:*"),
    ):
        url = (
            "https://api.census.gov/data/2024/acs/acs5/subject"
            f"?get=S1501_C02_015E,S1501_C02_015M&for={gfor}&key={key}"
        )
        req = urllib.request.Request(url, headers={"User-Agent": "kripon-audit/2.0"})
        with urllib.request.urlopen(req, timeout=90) as resp:
            rows = json.loads(resp.read().decode("utf-8"))
        hdr = rows[0]
        api = {}
        for r in rows[1:]:
            rec = dict(zip(hdr, r))
            k = (
                rec["state"] if pk == "state_fips"
                else (rec["state"] + rec["county"] if pk == "county_fips"
                      else (rec["state"] + rec["place"] if pk == "place_geoid"
                            else rec["zip code tabulation area"]))
            )
            api[k] = rec
        rs, ds = [], []
        for gid, de, dm in conn.execute(f'SELECT "{pk}", "bachelors+", "bachelors+_moe" FROM "{tbl}"'):
            rec = api.get(gid)
            if not rec or de is None or dm is None:
                continue
            am = float(rec["S1501_C02_015M"])
            if am <= 0:
                continue
            rs.append(float(dm) / am)
            ds.append(abs(float(dm) - am))
        rs.sort()
        ds.sort()
        lt = sum(1 for r in rs if r < 0.8)
        gt = sum(1 for r in rs if r > 1.25)
        out[label] = {
            "n": len(rs),
            "med_ratio": round(statistics.median(rs), 3),
            "p05_ratio": round(rs[int(0.05 * len(rs))], 3),
            "p95_ratio": round(rs[int(0.95 * len(rs))], 3),
            "p95_diff_pp": round(ds[int(0.95 * len(ds))], 2),
            "pct_lt_0_8": round(100.0 * lt / len(rs), 2),
            "pct_gt_1_25": round(100.0 * gt / len(rs), 2),
            "pct_outside": round(100.0 * (lt + gt) / len(rs), 2),
        }
    conn.close()
    return out


def build_public_fixture_and_manifest():
    """Build lightweight runnable public federal mini-DB + full federal manifest."""
    from app.routers.sources import (  # pylint: disable=import-outside-toplevel,import-error
        city_export_plan, city_export_rows, export_plan, export_rows,
    )
    from app.sources import store  # pylint: disable=import-outside-toplevel,import-error

    src_conn = sqlite3.connect(ROOT / "backend" / "data" / "us_data.db")
    imports = store.imports(src_conn)

    # Full federal manifest
    manifest = {
        "snapshot_date": "2026-12-13",
        "python": sys.version.split()[0],
        "sqlite": sqlite3.sqlite_version,
        "federal_tables_count": len(imports),
        "tables": imports,
    }

    # Live public sample CSV SHA-256 checksums
    for name, url in (
        ("live_zip_sample_15201_15295", "http://127.0.0.1:5008/api/export/sources/sample"),
        ("live_city_sample_pa_50k_federal", "http://127.0.0.1:5008/api/export/cities/sample"),
    ):
        with urllib.request.urlopen(url, timeout=60) as resp:
            data = resp.read()
        rows_n = len(data.decode("utf-8").splitlines()) - 1
        manifest[name] = {
            "bytes": len(data),
            "rows": rows_n,
            "sha256": hashlib.sha256(data).hexdigest(),
        }

    # Create lightweight runnable mini-SQLite fixture (purely public federal tables)
    fix_path = "/tmp/sample_us_data.db"
    if os.path.exists(fix_path):
        os.remove(fix_path)
    dst = sqlite3.connect(fix_path)
    sample_zips = ("00501", "00601", "00604", "00936", "01001", "01002", "01003", "01004", "01005", "03579", "15213")
    sample_places = ("0205200", "3350260", "4261000")
    sample_states = ("02", "23", "25", "33", "36", "42", "72")

    # Copy metadata tables
    for meta_t in ("source_imports", "source_columns"):
        ddl = src_conn.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name=?", (meta_t,)
        ).fetchone()[0]
        dst.execute(ddl)
        if meta_t == "source_imports":
            for r in src_conn.execute(f"SELECT * FROM {meta_t}"):
                dst.execute(f"INSERT INTO {meta_t} VALUES ({','.join('?'*len(r))})", r)
        else:
            for r in src_conn.execute(f"SELECT * FROM {meta_t}"):
                dst.execute(f"INSERT INTO {meta_t} VALUES ({','.join('?'*len(r))})", r)

    # Copy filtered rows for all 99 federal tables (excluding huge geojson columns in shapes to keep fixture tiny)
    for imp in imports:
        tbl = imp["table_name"]
        geo = imp["geo"]
        ddl = src_conn.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name=?", (tbl,)
        ).fetchone()[0]
        dst.execute(ddl)
        cols = store.table_columns(src_conn, tbl)
        pk = cols[0]
        if geo in ("zcta", "zip"):
            keys = sample_zips
        elif geo == "place":
            keys = sample_places
        elif geo == "state":
            keys = sample_states
        else:
            keys = ()
        if not keys:
            continue
        marks = ",".join("?" for _ in keys)
        rows = src_conn.execute(f'SELECT * FROM "{tbl}" WHERE "{pk}" IN ({marks})', keys).fetchall()
        if imp["dataset"] == "census_shapes":
            # Strip GeoJSON strings in tiny fixture (shapes aren't exported in CSV anyway)
            gi = [i for i, c in enumerate(cols) if "geojson" in c]
            rows = [tuple(None if i in gi else v for i, v in enumerate(r)) for r in rows]
        if rows:
            dst.executemany(f'INSERT INTO "{tbl}" VALUES ({",".join("?"*len(cols))})', rows)
    dst.commit()

    # Compute expected CSV hashes on the mini-fixture
    dst.execute("BEGIN")
    zplan = export_plan(dst, read_only=True)
    zbuf = io.StringIO()
    zw = csv.writer(zbuf)
    zw.writerow(zplan["header"])
    zcnt = 0
    for r in export_rows(dst, zplan, "00000", "99999"):
        zw.writerow(r)
        zcnt += 1
    zbytes = zbuf.getvalue().encode("utf-8")

    cplan = city_export_plan(dst, include_311=False, read_only=True)
    cbuf = io.StringIO()
    cw = csv.writer(cbuf)
    cw.writerow(cplan["header"])
    ccnt = 0
    for r in city_export_rows(dst, cplan):
        cw.writerow(r)
        ccnt += 1
    cbytes = cbuf.getvalue().encode("utf-8")
    dst.rollback()
    dst.close()
    src_conn.close()

    with open(fix_path, "rb") as fh_db:
        fix_sha = hashlib.sha256(fh_db.read()).hexdigest()
    manifest["sample_fixture_db"] = {
        "file": "paper/acs/verification/sample_us_data.db",
        "bytes": os.path.getsize(fix_path),
        "sha256": fix_sha,
        "zip_export_rows": zcnt,
        "zip_export_cols": len(zplan["header"]),
        "zip_export_sha256": hashlib.sha256(zbytes).hexdigest(),
        "city_federal_export_rows": ccnt,
        "city_federal_export_cols": len(cplan["header"]),
        "city_federal_export_sha256": hashlib.sha256(cbytes).hexdigest(),
    }
    with open("/tmp/federal_manifest.json", "w", encoding="utf-8") as fh:
        json.dump(manifest, fh, indent=2)
    return manifest["sample_fixture_db"]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--worker", nargs=3, metavar=("MODE", "START", "END"))
    args = ap.parse_args()
    if args.worker:
        _run_one_worker(*args.worker)
        return

    out = {}
    print("1/4 Post-backfill bachelors+ verification...", flush=True)
    out["bachelors_post_backfill"] = verify_post_backfill_bachelors()

    print("2/4 Fresh-subprocess-per-rep benchmarks...", flush=True)
    benches = {}
    for label, mode, start, end, reps in (
        ("stream_metro", "stream", "15201", "15295", 5),
        ("stream_ma", "stream", "01001", "02791", 5),
        ("stream_ca", "stream", "90001", "96162", 5),
        ("stream_national", "stream", "00000", "99999", 3),
        ("chunked_ma", "chunked", "01001", "02791", 3),
        ("chunked_ca", "chunked", "90001", "96162", 3),
        ("chunked_national", "chunked", "00000", "99999", 3),
        ("dict_ma", "dict_baseline", "01001", "02791", 3),
        ("dict_ca", "dict_baseline", "90001", "96162", 3),
        ("cities_federal", "cities_fed", "", "", 3),
        ("concurrent4_ca", "concurrent4", "90001", "96162", 3),
    ):
        print(f"  running {label}...", flush=True)
        benches[label] = run_fresh_reps(mode, start, end, reps)

    # Test full National dict baseline (1 rep with 300s timeout; record exact peak RSS or OOM/error!)
    print("  running dict_national (full 39,522 rows)...", flush=True)
    try:
        benches["dict_national"] = run_fresh_reps("dict_baseline", "00000", "99999", 1)
    except Exception as exc:
        benches["dict_national"] = {"error": str(exc)}
    out["benchmarks"] = benches

    print("3/4 Live single-worker HTTP interference benchmark...", flush=True)
    out["http_interference"] = bench_http_interference()

    print("4/4 Building public federal mini-fixture & manifest...", flush=True)
    out["fixture_summary"] = build_public_fixture_and_manifest()

    with open("/tmp/sigir_r2_bench.json", "w", encoding="utf-8") as fh:
        json.dump(out, fh, indent=2)
    print("DONE -> /tmp/sigir_r2_bench.json", flush=True)


if __name__ == "__main__":
    main()
