"""Build output.csv (exact schema from problem_statement.md) from decisions/*.json.

One row per request in dataset/marketing_requests.csv, in input order. Fails if a decision is missing
unless --partial is given (partial mode writes only the rows that exist and reports the gap).

Usage: python tools/build_output.py [--partial]
"""
import csv
import json
import sys

from common import DECISIONS, ROOT, load_requests

COLUMNS = ["case_id", "allocations_json", "unallocated_budget_usd", "decision_metrics_json",
           "creative_recommendations_json", "comparisons_json", "evidence_refs_json", "rationale"]


def _j(x):
    return json.dumps(x, ensure_ascii=False, separators=(",", ":"))


def row_for(d):
    allocations = [{"ad_variant_id": a["ad_variant_id"], "scope": {"scope_id": a["scope_id"]},
                    "allocation_usd": a["allocation_usd"]} for a in d.get("allocations", [])]
    metrics = []
    for m in d.get("decision_metrics", []):
        entry = {"ad_variant_id": m["ad_variant_id"], "scope": {"scope_id": m["scope_id"]}}
        for slot in ("primary", "secondary"):
            if slot in m:
                entry[slot] = {k: v for k, v in m[slot].items() if k not in ("derived",)}
        metrics.append(entry)
    creative = d.get("creative_recommendations", [])
    comparisons = d.get("comparisons", [])
    evidence = d.get("evidence_refs", [])
    rationale = d.get("rationale", "").strip()
    if d.get("what_would_change"):
        rationale += " What would change the plan: " + d["what_would_change"].strip()
    return {
        "case_id": d["case_id"],
        "allocations_json": _j(allocations),
        "unallocated_budget_usd": d["unallocated_budget_usd"],
        "decision_metrics_json": _j(metrics),
        "creative_recommendations_json": _j(creative),
        "comparisons_json": _j(comparisons),
        "evidence_refs_json": _j(evidence),
        "rationale": rationale,
    }


def main():
    partial = "--partial" in sys.argv
    reqs = load_requests()
    decisions = {}
    for p in DECISIONS.glob("*.json"):
        d = json.loads(p.read_text(encoding="utf-8"))
        decisions[d["case_id"]] = d
    missing = [r["case_id"] for r in reqs if r["case_id"] not in decisions]
    if missing and not partial:
        raise SystemExit(f"{len(missing)} requests have no decision (first: {missing[:5]}). Use --partial to write anyway.")
    out_rows = [row_for(decisions[r["case_id"]]) for r in reqs if r["case_id"] in decisions]
    path = ROOT / "output.csv"
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=COLUMNS)
        w.writeheader()
        w.writerows(out_rows)
    print(f"wrote {path.name}: {len(out_rows)} rows (input requests {len(reqs)}; missing {len(missing)})")


if __name__ == "__main__":
    main()
