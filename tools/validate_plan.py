"""Deterministic plan checks for decisions/*.json (used by evaluate.py and runnable on its own).

Checks per decision:
  * budget: allocations sum to at most budget_usd, and unallocated_budget_usd == budget - sum(allocations)
  * eligibility: every funded scope is an eligible client scope of this case; ad belongs to the campaign
  * caps: each allocation fits the scope's max_spend_usd and the most recent ad limit visible at as_of
  * protected metric: recomputed meets_limit matches the recorded value vs limit; funded placements
    must not fail the limit (meets_limit false is a fail)

Usage: python tools/validate_plan.py [case_id ...]
"""
import json
import sys

from common import DECISIONS, connect, get_request, rows

EPS = 0.01


def _ops(op, value, limit):
    if value is None or limit is None:
        return None
    return value <= limit if op == "<=" else value >= limit


def check_decision(d, con=None):
    con = con or connect()
    issues = []
    case_id = d["case_id"]
    req = get_request(case_id)
    budget = float(req["budget_usd"])
    as_of = req["as_of"]
    campaign_id = req["campaign_id"]

    if abs(float(d.get("budget_usd", -1)) - budget) > EPS:
        issues.append(f"budget_usd {d.get('budget_usd')} != request budget {budget}")

    scopes = {r["scope_id"]: r for r in rows(con, "SELECT * FROM case_scopes WHERE case_id=?", (case_id,))}
    ads = {r["ad_id"]: r for r in rows(con, "SELECT * FROM ads WHERE campaign_id=?", (campaign_id,))}

    total = 0.0
    for a in d.get("allocations", []):
        amt = float(a["allocation_usd"])
        total += amt
        sid, aid = a["scope_id"], a["ad_variant_id"]
        if amt < 0:
            issues.append(f"negative allocation for {aid}/{sid}")
        if sid not in scopes:
            issues.append(f"unknown scope {sid} for case")
            continue
        if aid not in ads:
            issues.append(f"unknown ad {aid} for campaign {campaign_id}")
            continue
        if ads[aid]["ad_source"] != "campaign":
            issues.append(f"funded ad {aid} is a peer ad")
        s = scopes[sid]
        if not s["eligible"]:
            issues.append(f"scope {sid} is not eligible")
        if s["max_spend_usd"] is not None and amt > s["max_spend_usd"] + EPS:
            issues.append(f"{aid}/{sid} allocation {amt} exceeds scope cap {s['max_spend_usd']}")
        lims = rows(con, """SELECT * FROM ad_limits WHERE scope_id=? AND ad_id=? AND effective_on<=? AND reported_on<=?
                            AND max_spend_usd IS NOT NULL ORDER BY effective_on DESC, reported_on DESC, limit_id DESC""",
                    (sid, aid, as_of, as_of))
        if lims:
            # The most recent visible limit supersedes earlier provisional ones (see DECISIONS.md, rule 4).
            cap = lims[0]["max_spend_usd"]
            if amt > cap + EPS:
                issues.append(f"{aid}/{sid} allocation {amt} exceeds current ad limit {cap} ({lims[0]['limit_id']})")

    if total > budget + EPS:
        issues.append(f"allocations sum {round(total, 2)} exceed budget {budget}")
    unalloc = float(d.get("unallocated_budget_usd", -1))
    if abs(unalloc - (budget - total)) > EPS:
        issues.append(f"unallocated {unalloc} != budget - allocations ({round(budget - total, 2)})")

    funded = {(a["ad_variant_id"], a["scope_id"]) for a in d.get("allocations", []) if float(a["allocation_usd"]) > 0}
    for m in d.get("decision_metrics", []):
        sec = m.get("secondary") or {}
        op, lim = sec.get("operator"), sec.get("limit")
        val = sec.get("value")
        if op is not None and lim is not None and req["secondary_operator"] and op != req["secondary_operator"]:
            issues.append(f"{m['ad_variant_id']}: operator {op} != request {req['secondary_operator']}")
        if lim is not None and abs(float(lim) - float(req["secondary_limit_pct"])) > EPS:
            issues.append(f"{m['ad_variant_id']}: limit {lim} != request limit {req['secondary_limit_pct']}")
        recomputed = _ops(req["secondary_operator"], val, float(req["secondary_limit_pct"])) if val is not None else None
        if sec.get("meets_limit") is not None and recomputed is not None and sec["meets_limit"] != recomputed:
            issues.append(f"{m['ad_variant_id']}/{m['scope_id']}: meets_limit {sec['meets_limit']} contradicts value {val}")
        if (m["ad_variant_id"], m["scope_id"]) in funded and sec.get("meets_limit") is False:
            issues.append(f"funded {m['ad_variant_id']}/{m['scope_id']} fails protected limit")
    return issues


def load_decisions(only=None):
    out = []
    for p in sorted(DECISIONS.glob("*.json")):
        if only and p.stem not in only:
            continue
        out.append(json.loads(p.read_text(encoding="utf-8")))
    return out


def main():
    only = set(sys.argv[1:]) or None
    con = connect()
    ds = load_decisions(only)
    bad = 0
    for d in ds:
        iss = check_decision(d, con)
        if iss:
            bad += 1
            print(f"FAIL {d['case_id']}: " + " | ".join(iss))
    print(f"validated {len(ds)} decisions, {len(ds) - bad} pass, {bad} fail")


if __name__ == "__main__":
    main()
