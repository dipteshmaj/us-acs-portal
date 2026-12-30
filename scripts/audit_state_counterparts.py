"""Check every derived metric the Census Bureau also publishes, for all states in 2024.

Of the 33 derived metrics, 18 appear as is in a Census subject (S) or data
profile (DP) table (`acs_published.json`). For each, compares our estimate and
margin of error with the published row in every state:

    CENSUS_API_KEY=... US_DB=us_federal_20261213_r2.db \\
        python scripts/audit_state_counterparts.py verification/state_counterparts_2024.json
"""

import json
import os
import sqlite3
import statistics
import sys
import time
from pathlib import Path

import httpx

from audit_r3_and_snapshot import DB_PATH, ROOT, _http_json, _pfloat

PUBLISHED = ROOT / "backend" / "app" / "sources" / "acs_published.json"
YEAR = "2024"


def _published_values(client: httpx.Client, table: str, variable: str) -> dict:
    """{state FIPS: (estimate, margin)} of one published row."""
    kind = "profile" if table.startswith("DP") else "subject"
    margin = variable[:-1] + "M"
    rows = _http_json(
        client, f"https://api.census.gov/data/{YEAR}/acs/acs5/{kind}",
        {"get": f"{variable},{margin}", "for": "state:*",
         "key": os.environ["CENSUS_API_KEY"]})
    at = {name: rows[0].index(name) for name in (variable, margin, "state")}
    return {r[at["state"]]: (_pfloat(r[at[variable]]), _pfloat(r[at[margin]]))
            for r in rows[1:]}


def main():
    metrics = json.loads(PUBLISHED.read_text(encoding="utf-8"))["metrics"]
    conn = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True)
    out = {}
    with httpx.Client(timeout=120, follow_redirects=True) as client:
        for name, row in sorted(metrics.items()):
            official = _published_values(client, row["table"], row["years"][YEAR])
            matches, ratios, n = 0, [], 0
            for state, value, margin in conn.execute(
                    f'SELECT state_fips, "{name}", "{name}_moe" FROM acs5_state_{YEAR}'):
                est, moe = official.get(state, (None, None))
                if est is None:  # Puerto Rico has its own DP02
                    continue
                n += 1
                # Published rates are rounded to one decimal, counts are exact.
                matches += value is not None and abs(value - est) <= 0.0500001
                if moe:
                    ratios.append(margin / moe)
            out[name] = {"table": row["table"], "variable": row["years"][YEAR],
                         "n": n, "est_ok": matches,
                         "med_moe_ratio": round(statistics.median(ratios), 3)}
    conn.close()
    result = {
        "database": DB_PATH.name,
        "run_at_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "metrics_matching_everywhere": sum(m["est_ok"] == m["n"] for m in out.values()),
        "of": len(out), "metrics": out,
    }
    Path(sys.argv[1]).write_text(json.dumps(result, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
