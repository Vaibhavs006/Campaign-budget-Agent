"""Evaluator for the agent's decisions. Writes eval_report.md with a per-case verdict and a pass rate.

Checks (per decision in decisions/*.json):
  (a) Evidence: each cited number appears in the cached tool output it names, in the request row for
      tool "request", or in the source record for tool "record" (numeric columns and numbers in text);
      decision_metrics values are present in the cached query_perf output unless the
      metric is marked "derived" (a computed figure whose inputs are cited separately); the cache file exists.
  (b) Comparisons: analyzed comparisons name a comparison_id and arms that were retrieved in the cache;
      proposed comparisons name at least two arms, and any ad_ids in those arms were retrieved.
  (c) Decision limits: budget, scope caps, ad caps, unallocated arithmetic, protected-metric limit
      (delegated to tools/validate_plan.py).
  (d) Funded IDs: every funded ad_variant_id and scope_id exists for this case (inside validate_plan).

Expected outputs in dataset/sample_output.csv are used only here, to report agreement on the sample
requests when sample decisions exist (see --sample). The decision step never reads them.

Usage: python tools/evaluate.py [--sample]
"""
import csv
import json
import re
import sys
from pathlib import Path

from common import CACHE, DATA, DECISIONS, ROOT, get_request, load_requests, rows
from validate_plan import check_decision, load_decisions
from common import connect

TOL = 0.011


def numeric_leaves(obj, out=None):
    out = [] if out is None else out
    if isinstance(obj, dict):
        for v in obj.values():
            numeric_leaves(v, out)
    elif isinstance(obj, list):
        for v in obj:
            numeric_leaves(v, out)
    elif isinstance(obj, (int, float)) and not isinstance(obj, bool):
        out.append(float(obj))
    return out


def ids_in(obj, out=None):
    out = set() if out is None else out
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k in ("ad_id", "ad_variant_id", "scope_id", "comparison_id", "arm_id", "delivery_id") and isinstance(v, str):
                out.add(v)
            ids_in(v, out)
    elif isinstance(obj, list):
        for v in obj:
            ids_in(v, out)
    elif isinstance(obj, str):
        out.update(re.findall(r"\b(?:ad_\d+|scope_\d+|arm_\d+|ab-test_\d+|delivery_\d+)\b", obj))
    return out


def has_num(nums, value):
    return any(abs(n - value) <= TOL for n in nums)


def request_numbers(case_id):
    r = get_request(case_id)
    nums = []
    for k, v in r.items():
        try:
            nums.append(float(v))
        except (TypeError, ValueError):
            pass
    nums += [float(x) for x in re.findall(r"\$?(\d+(?:\.\d+)?)", r["question"])]
    return nums, r["question"]


WORD_NUMBERS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
                "nine": 9, "ten": 10, "eleven": 11, "twelve": 12}
RECORD_TABLES = [("ad_limits", "limit_id"), ("delivery_report", "delivery_id"), ("secondary_reports", "report_id"),
                 ("outcome_reports", "report_id"), ("video_segment_metrics", "segment_report_id"),
                 ("ab_tests", "comparison_id"), ("ads", "ad_id"), ("case_scopes", "scope_id")]


def record_numbers(con, source_id):
    """Numbers in a source record: numeric columns plus numbers written inside text columns."""
    nums = []
    for table, col in RECORD_TABLES:
        for r in rows(con, f"SELECT * FROM {table} WHERE {col}=?", (source_id,)):
            for v in r.values():
                if isinstance(v, (int, float)) and not isinstance(v, bool):
                    nums.append(float(v))
                elif isinstance(v, str):
                    nums += [float(x) for x in re.findall(r"\d+(?:\.\d+)?", v)]
                    nums += [float(WORD_NUMBERS[w]) for w in re.findall(r"[a-z]+", v.lower()) if w in WORD_NUMBERS]
    return nums


def check_evidence(d, issues, con=None):
    ev = d.get("evidence_used") or []
    if not ev:
        issues.append("no evidence_used block")
    cache_nums = []
    cache_ids = set()
    for e in ev:
        tool = e.get("tool")
        if tool == "request":
            nums, _ = request_numbers(d["case_id"])
        elif tool == "record":
            nums = record_numbers(con, e["source_id"])
            if not nums:
                issues.append(f"record not found: {e['source_id']}")
        else:
            path = ROOT / e.get("cache", "")
            if not path.exists():
                issues.append(f"cache file missing: {e.get('cache')}")
                continue
            payload = json.loads(path.read_text(encoding="utf-8"))
            nums = numeric_leaves(payload)
            cache_ids |= ids_in(payload)
            if tool == "query_perf":
                cache_nums += nums
        for c in e.get("cited", []):
            if not has_num(nums, float(c["value"])):
                issues.append(f"cited number not in {tool} source: {c['label']}={c['value']}")
    return cache_nums, cache_ids


def check_metrics(d, cache_nums, issues):
    for m in d.get("decision_metrics", []):
        for slot in ("primary", "secondary"):
            p = m.get(slot) or {}
            if p.get("value") is None or p.get("derived") or p.get("status") != "confirmed":
                continue
            if not has_num(cache_nums, float(p["value"])):
                issues.append(f"{m['ad_variant_id']}/{m['scope_id']} {slot} value {p['value']} not in query_perf cache")


def check_comparisons(d, cache_ids, issues):
    ab_cache = set()
    for e in d.get("evidence_used", []):
        if e.get("tool") == "query_perf":
            payload = json.loads((ROOT / e["cache"]).read_text(encoding="utf-8"))
            for t in payload.get("ab_tests") or []:
                ab_cache.add(t["comparison_id"])
    for c in d.get("comparisons", []):
        if c.get("status") == "analyzed":
            if c.get("comparison_id") not in ab_cache:
                issues.append(f"analyzed comparison {c.get('comparison_id')} not among retrieved A/B tests")
        elif c.get("status") == "proposed":
            if len(c.get("arms", [])) < 2:
                issues.append("proposed test has fewer than two arms")
            for arm in c.get("arms", []):
                for ad in re.findall(r"ad_\d+", arm):
                    if ad not in cache_ids:
                        issues.append(f"proposed arm names {ad}, which was not retrieved")
        else:
            issues.append(f"comparison has unknown status {c.get('status')}")


def evaluate_one(d, con):
    issues = []
    cache_nums, cache_ids = check_evidence(d, issues, con)
    check_metrics(d, cache_nums, issues)
    check_comparisons(d, cache_ids, issues)
    issues += check_decision(d, con)
    return issues


def sample_agreement():
    """Compare sample decisions with the worked sample plans (evaluator only)."""
    path = DATA / "sample_output.csv"
    if not path.exists():
        return None
    ref = {r["case_id"]: r for r in csv.DictReader(open(path, newline="", encoding="utf-8"))}
    rows_ = []
    for d in load_decisions():
        if d["case_id"] not in ref:
            continue
        ref_alloc = json.loads(ref[d["case_id"]]["allocations_json"])
        ref_ads = {(a["ad_variant_id"], a["scope"]["scope_id"]) for a in ref_alloc}
        mine = {(a["ad_variant_id"], a["scope_id"]) for a in d.get("allocations", [])}
        rows_.append((d["case_id"], ref_ads == mine))
    return rows_


def main():
    con = connect()
    ds = load_decisions()
    lines = ["# Evaluation report", "", f"Decisions evaluated: {len(ds)}", ""]
    passed = 0
    table = ["| case_id | verdict | issues |", "|---|---|---|"]
    for d in ds:
        issues = evaluate_one(d, con)
        ok = not issues
        passed += ok
        verdict = "PASS" if ok else "FAIL"
        table.append(f"| {d['case_id']} | {verdict} | {'; '.join(issues) if issues else '-'} |")
    lines += [f"Pass rate: {passed}/{len(ds)} = {100 * passed / max(len(ds), 1):.1f}%", ""]
    lines += ["## Verdicts", ""] + table
    scored = {r["case_id"] for r in load_requests()}
    missing = sorted(scored - {d["case_id"] for d in ds})
    lines += ["", f"Scored requests with no decision yet: {len(missing)}"]
    if "--sample" in sys.argv:
        agree = sample_agreement()
        if agree:
            n = sum(1 for _, ok in agree if ok)
            lines += ["", f"Sample agreement with worked sample plans (funded ad/scope pairs match): {n}/{len(agree)}"]
    (ROOT / "eval_report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"evaluated {len(ds)} decisions: {passed} pass, {len(ds) - passed} fail; pass rate {100 * passed / max(len(ds), 1):.1f}%")


if __name__ == "__main__":
    main()
