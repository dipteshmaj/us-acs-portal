"""Write docs/validation_tables.md: the full tables behind the paper's summary figures.

Every number is read from the JSON logs in verification/:

    python scripts/make_validation_tables.py docs/validation_tables.md
"""

import json
import sys
from pathlib import Path

LOGS = Path(__file__).resolve().parents[1] / "verification"
RATES = ("bachelors+", "high_school+", "unemployed", "percent_renters_here",
         "income_below_poverty_level")
BINS = {"lt_1k": "under 1,000", "1k_10k": "1,000–9,999",
        "10k_50k": "10,000–49,999", "50k_plus": "50,000+"}
ARMS = {"hs_1_grad_unpruned": "sum of graduate cells",
        "hs_2_grad_pruned": "sum of graduate cells, pruned",
        "hs_3_comp_unpruned": "complement",
        "hs_4_comp_pruned": "complement, pruned (ours)",
        "bach_unpruned": "bachelors+, unpruned",
        "bach_pruned": "bachelors+, pruned (ours)"}


def _log(name: str) -> dict:
    return json.loads((LOGS / f"{name}.json").read_text(encoding="utf-8"))


def _table(head: list, rows: list) -> str:
    lines = ["| " + " | ".join(head) + " |",
             "|" + "|".join("---" if i == 0 else "---:" for i in range(len(head))) + "|"]
    lines += ["| " + " | ".join(str(c) for c in row) + " |" for row in rows]
    return "\n".join(lines) + "\n"


def _n(value) -> str:
    return f"{value:,}"


def _span(run: dict, key: str) -> str:
    values = run[f"{key}_all"]
    return f"{run[f'{key}_med']:,} ({min(values):,}–{max(values):,})"


def _inventory() -> str:
    tables = _log("federal_manifest")["tables"].values()
    pages = _log("snapshot_replay_verify")["page_accounting"]
    names = {"acs5": "ACS 5-year", "irs_soi": "IRS SOI",
             "census_geo": "Census Gazetteer", "census_shapes": "Census boundaries"}
    rows = [[name, sum(t.get("dataset") == key for t in tables),
             _n(sum(t["rows"] for t in tables if t.get("dataset") == key)),
             pages["buckets_mib"][key]] for key, name in names.items()]
    rows.append(["All data tables", sum(r[1] for r in rows),
                 _n(sum(t["rows"] for t in tables if t.get("dataset"))),
                 round(sum(r[3] for r in rows), 2)])
    keys = _log("verify_acs_r3")["zip_keys"]
    return (
        "## 1. What the database holds\n\n"
        + _table(["Dataset", "Tables", "Rows", "MiB"], rows)
        + f"\nThe file is {pages['total_mib']} MiB with its two metadata tables and "
        f"the schema ({_n(pages['page_count'])} pages of {_n(pages['page_size'])} bytes).\n\n"
        f"The ZIP-level tables hold {_n(keys['union'])} distinct 5-digit keys: "
        f"{_n(keys['acs'])} in the ACS, {_n(keys['irs'])} in the IRS data and "
        f"{_n(keys['gazetteer'])} in the Gazetteer.\n\n"
        + _table(["Found in", "Keys"], [
            ["all three", _n(keys["all_three"])],
            ["ACS and Gazetteer only", _n(keys["acs_and_gazetteer_only"])],
            ["IRS and Gazetteer only", _n(keys["irs_and_gazetteer_only"])],
            ["IRS only", _n(keys["irs_only"])],
            ["Gazetteer only", _n(keys["gazetteer_only"])]]))


def _estimates_and_margins() -> str:
    slices = _log("sigir_r2_audit")["acs_matrix"]["matrix_9_slices"]
    cells = [(label, rate, by_rate[rate]) for label, by_rate in slices.items() for rate in RATES]
    pairs = sum(c["n_est_pairs"] for _, _, c in cells)
    match = sum(c["n_est_match_005"] for _, _, c in cells)
    return (
        "## 2. Five rates against official Census values, nine snapshots\n\n"
        f"{_n(match)} of {_n(pairs)} estimates are within 0.05 percentage points "
        "(the published values are rounded to 0.1). *Ratio* is our margin of error "
        "divided by the Census Bureau's own; *p95 gap* is the 95th percentile of the "
        "absolute difference between the two margins, in percentage points.\n\n"
        + _table(["Snapshot", "Rate", "Places", "Within 0.05", "Median ratio",
                  "p95 gap", "Ratio < 0.8", "Ratio > 1.25"],
                 [[label, f"`{rate}`", _n(c["n_est_pairs"]), _n(c["n_est_match_005"]),
                   f"{c['moe_med']:.3f}", c["p95_abs_diff_pp"],
                   f"{c['pct_lt_0_8']}%", f"{c['pct_gt_1_25']}%"] for label, rate, c in cells]))


def _ablation() -> str:
    arms = _log("sigir_r2_audit")["acs_matrix"]["ablations_4arm_and_bachelors"]
    trend = _log("hs_moe_trend")["years"]
    return (
        "## 3. Which formula gives the right margin of error\n\n"
        + _table(["2024 level", "Formula", "Places", "Median ratio", "p95 gap"],
                 [[level[5:], name, _n(by_arm[arm]["n"]), by_arm[arm]["med_ratio"],
                   by_arm[arm]["p95_diff_pp"]]
                  for level, by_arm in arms.items() for arm, name in ARMS.items() if arm in by_arm])
        + "\nMedian `high_school+` ratio over all ZCTAs, by ACS year:\n\n"
        + _table(["ACS year", "ZCTAs", "Sum of graduate cells", "Complement, pruned (ours)"],
                 [[year, _n(t["n"]), t["pre_median_ratio"], t["post_median_ratio"]]
                  for year, t in trend.items()]))


def _by_population() -> str:
    strata = _log("sigir_r3_audit")["pop_strat_and_state_oob"]["pop_strat_post_backfill"]
    return (
        "## 4. Margin-of-error accuracy by population, 2024 ZCTAs\n\n"
        + _table(["Residents", "Rate", "ZCTAs", "5th pct. ratio", "Median ratio",
                  "p95 gap", "Gap > 10 points", "Ratio outside 0.8–1.25"],
                 [[name, f"`{rate}`", _n(s["n"]), s["p5_ratio"], s["med_ratio"],
                   s["p95_abs_diff"], _n(s["gt_10pp_n"]), f"{s['out_pct']}%"]
                  for key, name in BINS.items() for rate in RATES for s in [strata[rate][key]]]))


def _states() -> str:
    states = _log("state_counterparts_2024")
    return (
        "## 5. Derived metrics the Census Bureau also publishes, 2024 states\n\n"
        f"{states['metrics_matching_everywhere']} of {states['of']} match in every state.\n\n"
        + _table(["Metric", "Census row", "States", "Matching", "Median ratio"],
                 [[f"`{name}`", f"`{m['variable']}`", m["n"], m["est_ok"], m["med_moe_ratio"]]
                  for name, m in states["metrics"].items()]))


def _speed() -> str:
    log = _log("sigir_r3_bench")
    names = {
        "stream_metro": "merge join: 15201–15295", "stream_ma": "merge join: 01001–02791",
        "stream_ca": "merge join: 90001–96162", "stream_national": "merge join: all ZIP codes",
        "concurrent4_ca": "merge join: 4 × 90001–96162 at once",
        "chunked_ma": "batched SQL: 01001–02791", "chunked_ca": "batched SQL: 90001–96162",
        "chunked_national": "batched SQL: all ZIP codes",
        "dict_ma": "in-memory dict: 01001–02791", "dict_ca": "in-memory dict: 90001–96162",
        "cities_federal": "city export: all cities"}
    runs = [[name, _n(r["rows"]), r["mb"], r["reps"], _span(r, "ttfr_ms"), _span(r, "total_s"),
             r["peak_rss_mib_med"]]
            for key, name in names.items() for r in [log["benchmarks"][key]]]
    runs.append(["in-memory dict: all ZIP codes", _n(39522), "—", 1, "—",
                 "killed: out of memory", "—"])
    idle, busy = (log["http_interference"][k] for k in (
        "idle_live_port_5008", "under_national_export_single_worker_5099"))
    return (
        "## 6. Export speed and memory\n\n"
        "Medians with the full range. These runs used the production server "
        "(Azure Standard_B2s, 2 vCPU, 3.9 GB of memory) and its database, which holds the "
        "released tables among others. The file cache was not cleared, so the first run "
        "of a range is often the slowest.\n\n"
        + _table(["Export", "Rows", "MB", "Runs", "First row (ms)", "Total (s)",
                  "Peak memory (MiB)"], runs)
        + "\nRequests to the site while one full export runs in the same process "
        "(15 each; median / slowest, ms):\n\n"
        + _table(["Request", "Idle", "During an export"],
                 [[f"`{k}`", f"{idle[k]['p50_ms']} / {idle[k]['max_ms']}",
                   f"{busy[k]['p50_ms']} / {busy[k]['max_ms']}"] for k in idle]))


def _edge_cases() -> str:
    edge = _log("verify_acs_r3")["csv_edge_cases"]
    return (
        "## 7. Exported rows against the tables they come from\n\n"
        f"{edge['passed']} of {edge['of']} unusual cases match on every value.\n\n"
        + _table(["Case", "Key", "Values compared", "Differences"],
                 [[c["case"], c["first"] if c["first"] == c["last"] else f"{c['first']}–{c['last']}",
                   _n(c["values_compared"]), c["mismatches"]] for c in edge["cases"]]))


def main():
    parts = ["# Full validation and benchmark tables\n\n"
             "The paper summarizes these. This file is generated from the logs in "
             "`verification/` by `scripts/make_validation_tables.py`.\n",
             _inventory(), _estimates_and_margins(), _ablation(), _by_population(),
             _states(), _speed(), _edge_cases()]
    Path(sys.argv[1]).write_text("\n".join(parts), encoding="utf-8")


if __name__ == "__main__":
    main()
