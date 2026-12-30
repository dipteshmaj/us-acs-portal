"""high_school+ margins of error by year: the naive sum vs our complement formula.

For every ZCTA, divides each approximate margin by the Census Bureau's own
(table S1501) and reports the median ratio per year (Figure 3c of the paper):

    CENSUS_API_KEY=... US_DB=us_federal_20261213_r2.db \\
        python scripts/hs_moe_trend.py verification/hs_moe_trend.json
"""

import json
import os
import sqlite3
import sys
import time
from pathlib import Path

import httpx

from audit_r3_and_snapshot import DB_PATH, compute_missing_prefix_hs

YEARS = (2012, 2015, 2019, 2020, 2021, 2024)


def main():
    conn = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True)
    with httpx.Client(timeout=120, follow_redirects=True) as client:
        years = compute_missing_prefix_hs(
            conn, client, os.environ["CENSUS_API_KEY"], YEARS)
    conn.close()
    result = {
        "database": DB_PATH.name,
        "run_at_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "years": years,
    }
    Path(sys.argv[1]).write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
