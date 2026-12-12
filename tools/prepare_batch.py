"""Print the evidence block for a small batch of scored requests (one work block = 3 to 5 cases).

Usage:
  python tools/prepare_batch.py case_36 case_37 case_38
  python tools/prepare_batch.py --from case_36 --size 5          (next N in marketing_requests.csv order)
  python tools/prepare_batch.py --todo --size 5                  (next N without a decision file yet)

For each case it prints the request, the brief's qualifying outcome and primary metric, and the
query_perf and A/B output. Each tool's full output is cached under cache/. Nothing is written to decisions/.
"""
import argparse
import json
import subprocess
import sys
from pathlib import Path

from common import DECISIONS, ROOT, load_requests, trunc

TOOLS = ROOT / "tools"
PY = str(ROOT / ".venv" / "bin" / "python")


def run(args):
    out = subprocess.run([PY, str(TOOLS / args[0]), *args[1:]], capture_output=True, text=True, cwd=ROOT)
    if out.returncode != 0:
        return {"error": out.stderr.strip()[-400:]}
    return json.loads(out.stdout)


def brief_summary(client):
    b = run(["load_brief.py", client])
    return {k: trunc(b.get(k), 260) for k in ("qualifying_outcome", "primary_metric", "decision_deadline", "total_budget", "testing_allowance")}


def compact_perf(p):
    keep = {k: p[k] for k in ("as_of", "primary_event", "secondary_metric", "scopes", "groups_total", "groups",
                              "deliveries_after_as_of_excluded", "ab_tests", "next_offset") if k in p}
    for g in keep.get("groups", []):
        for k in [k for k, v in g.items() if v in ([], None)]:
            del g[k]
    keep["scopes"] = [{k: v for k, v in s.items() if v is not None} for s in keep.get("scopes", [])]
    return keep


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cases", nargs="*")
    ap.add_argument("--from", dest="start")
    ap.add_argument("--size", type=int, default=5)
    ap.add_argument("--todo", action="store_true")
    a = ap.parse_args()

    reqs = load_requests()
    ids = [r["case_id"] for r in reqs]
    if a.cases:
        cases = a.cases
    elif a.todo:
        done = {p.stem for p in DECISIONS.glob("*.json")}
        cases = [i for i in ids if i not in done][: a.size]
    else:
        start = ids.index(a.start) if a.start else 0
        cases = ids[start: start + a.size]

    by_id = {r["case_id"]: r for r in reqs}
    for cid in cases:
        r = by_id.get(cid)
        if r is None:
            print(f"== {cid}: not in marketing_requests.csv")
            continue
        head = (f"== {cid} | {r['campaign_id']} | as_of {r['as_of']} | deadline {r['decision_deadline']} | "
                f"budget {r['budget_usd']} | objective {r['objective']} | primary {r['success_event']} | "
                f"secondary {r['secondary_metric']} {r['secondary_operator']} {r['secondary_limit_pct']}"
                f" | value {r['outcome_value_usd'] or '-'} incentive {r['incentive_cost_usd'] or '-'}")
        print(head)
        print("Q: " + r["question"])
        print("BRIEF: " + json.dumps(brief_summary(cid), ensure_ascii=False))
        perf = run(["query_perf.py", cid, "--ab"])
        print("PERF: " + json.dumps(compact_perf(perf) if "error" not in perf else perf, separators=(",", ":"), ensure_ascii=False))
        print()


if __name__ == "__main__":
    main()
