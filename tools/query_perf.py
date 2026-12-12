"""Compact performance summary for one client request, as of the request's cutoff.

Usage:
  python tools/query_perf.py <case_id> [--campaign campaign_XX] [--ad ad_YY] [--offset N] [--peers] [--ab]

Rules applied (data work only; the agent decides what they mean):
  * Only deliveries with delivery_date <= as_of are counted (later spend is excluded and counted).
  * Outcome and secondary values use the latest report with reported_on <= as_of. Outcome rows
    whose measurement_definition is a dashboard, placeholder or operational export are skipped.
    count/numerator NULL with settles_on > as_of  -> status "pending" (excluded from cost/rate).
    no visible report                              -> status "unavailable".
  * Cost per outcome uses only spend from deliveries whose outcome is confirmed, so spend
    and outcomes come from the same cohort.
  * Ad limits count only if effective_on <= as_of and reported_on <= as_of; others are listed as not active.
  * A/B arms are listed only when their delivery sits in this request's scopes.
  * Prints at most 20 rows per call (use --offset to page). Full output goes to cache/query_perf/.
"""
import argparse
import json
from collections import defaultdict

from common import MAX_ROWS, campaign_for, connect, emit, get_request, rows, trunc


NON_SIGNED = ("dashboard", "placeholder", "operational")


def latest_reports(con, table, id_col, metric_col, metric, delivery_ids, as_of):
    """Return {delivery_id: latest visible report dict} for one metric.

    Outcome rows whose measurement_definition describes a dashboard, placeholder or operational
    export are not settled reports (the data says the signed report controls), so they are skipped.
    """
    if not delivery_ids:
        return {}
    qmarks = ",".join("?" * len(delivery_ids))
    sql = f"""SELECT * FROM {table} WHERE {metric_col}=? AND reported_on<=? AND delivery_id IN ({qmarks})
              ORDER BY delivery_id, reported_on DESC"""
    out = {}
    for r in rows(con, sql, (metric, as_of, *delivery_ids)):
        definition = (r.get("measurement_definition") or "").lower()
        if any(w in definition for w in NON_SIGNED):
            continue
        out.setdefault(r["delivery_id"], r)
    return out


def outcome_status(rep, as_of):
    if rep is None:
        return "unavailable", None
    if rep.get("count") is not None:
        return "confirmed", rep["count"]
    if rep.get("settles_on") and rep["settles_on"] > as_of:
        return "pending", None
    return "pending", None


def secondary_status(rep):
    if rep is None:
        return "unavailable", None, None
    num, den = rep.get("numerator"), rep.get("denominator")
    if num is None:
        return "pending", None, den
    return "confirmed", num, den


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("case_id")
    ap.add_argument("--campaign")
    ap.add_argument("--ad")
    ap.add_argument("--offset", type=int, default=0)
    ap.add_argument("--peers", action="store_true", help="peer ads of this campaign (benchmarks only)")
    ap.add_argument("--ab", action="store_true", help="completed comparisons touching this campaign's deliveries")
    ap.add_argument("--ads", action="store_true", help="include the campaign's ad list (copy, CTA, media)")
    a = ap.parse_args()

    req = get_request(a.case_id)
    campaign_id = req["campaign_id"]
    if a.campaign and a.campaign != campaign_id:
        raise SystemExit(f"--campaign {a.campaign} does not match request campaign {campaign_id}")
    as_of = req["as_of"]
    event = req["success_event"]
    sec_metric = req["secondary_metric"]
    con = connect()

    ads = {r["ad_id"]: r for r in rows(con, "SELECT * FROM ads WHERE campaign_id=?", (campaign_id,))}
    campaign_ads = [
        {"ad_id": k, "ad_source": v["ad_source"], "brand": v["brand"], "cta": v["cta"],
         "media": (v["media_path"] or "").split("/")[-1] or None, "copy": trunc(v["ad_copy"], 110)}
        for k, v in sorted(ads.items())
    ]

    scopes = {r["scope_id"]: r for r in rows(con, "SELECT * FROM case_scopes WHERE case_id=? ORDER BY scope_id", (a.case_id,))}

    if a.peers:
        peer_ids = [k for k, v in ads.items() if v["ad_source"] == "peer"]
        qm = ",".join("?" * len(peer_ids)) or "''"
        drows = rows(con, f"""SELECT d.* FROM delivery_report d WHERE d.ad_id IN ({qm}) AND d.delivery_date<=?""",
                     (*peer_ids, as_of))
        agg = defaultdict(lambda: {"deliveries": 0, "spend_usd": 0.0, "ids": []})
        for d in drows:
            g = agg[d["ad_id"]]
            g["deliveries"] += 1
            g["spend_usd"] += d["spend_usd"]
            g["ids"].append(d["delivery_id"])
        prim = latest_reports(con, "outcome_reports", "delivery_id", "event", event,
                              [d["delivery_id"] for d in drows], as_of)
        result = []
        for ad_id, g in sorted(agg.items()):
            confirmed = [i for i in g["ids"] if prim.get(i) and prim[i].get("count") is not None]
            outs = sum(prim[i]["count"] for i in confirmed)
            spend_c = sum(d["spend_usd"] for d in drows if d["ad_id"] == ad_id and d["delivery_id"] in confirmed)
            result.append({"ad_id": ad_id, "brand": ads[ad_id]["brand"], "copy": trunc(ads[ad_id]["ad_copy"], 110),
                           "cta": ads[ad_id]["cta"], "deliveries": g["deliveries"], "spend_usd": round(g["spend_usd"], 2),
                           "confirmed_deliveries": len(confirmed), "primary_outcomes": outs,
                           "cost_per_outcome_usd": round(spend_c / outs, 2) if outs else None,
                           "note": "peer benchmark: use only if goal, audience and window match"})
        payload = {"case_id": a.case_id, "as_of": as_of, "mode": "peers", "peer_ads": result[:MAX_ROWS]}
        payload = emit(payload, "query_perf_peers", a.case_id)
        print(json.dumps(payload, separators=(",", ":"), ensure_ascii=False))
        return

    # Client deliveries in this request's scopes (campaign ads only)
    sc_ids = list(scopes)
    qm = ",".join("?" * len(sc_ids)) or "''"
    all_d = rows(con, f"""SELECT d.* FROM delivery_report d WHERE d.scope_id IN ({qm}) ORDER BY d.delivery_id""", sc_ids)
    ad_filter = a.ad
    deliveries = [d for d in all_d if d["ad_id"] in ads and ads[d["ad_id"]]["ad_source"] == "campaign"
                  and (ad_filter is None or d["ad_id"] == ad_filter)]
    visible = [d for d in deliveries if d["delivery_date"] <= as_of]
    future = [d for d in deliveries if d["delivery_date"] > as_of]
    dids = [d["delivery_id"] for d in visible]
    prim = latest_reports(con, "outcome_reports", "delivery_id", "event", event, dids, as_of)
    sec = latest_reports(con, "secondary_reports", "delivery_id", "metric", sec_metric, dids, as_of)

    # Ad limits for these scopes and ads
    lim_rows = rows(con, f"""SELECT * FROM ad_limits WHERE scope_id IN ({qm})""", sc_ids)

    def limits_for(scope_id, ad_id):
        active, inactive = [], []
        for l in lim_rows:
            if l["scope_id"] != scope_id or l["ad_id"] != ad_id:
                continue
            item = {"limit_id": l["limit_id"], "max_spend_usd": l["max_spend_usd"],
                    "remaining_capacity": l["remaining_capacity"], "effective_on": l["effective_on"],
                    "reported_on": l["reported_on"], "reason": trunc(l["reason"], 150)}
            if l["effective_on"] <= as_of and l["reported_on"] <= as_of:
                active.append(item)
            else:
                inactive.append(item["limit_id"] + ("(not yet effective)" if l["effective_on"] > as_of else "(not yet reported)"))
        return active, inactive

    groups = defaultdict(lambda: {"deliveries": [], "spend": 0.0, "impr": 0, "clicks": 0})
    for d in visible:
        g = groups[(d["scope_id"], d["ad_id"])]
        g["deliveries"].append(d["delivery_id"])
        g["spend"] += d["spend_usd"]
        g["impr"] += d["impressions"]
        g["clicks"] += d["clicks"]
    spend_by_id = {d["delivery_id"]: d["spend_usd"] for d in visible}

    table = []
    for (scope_id, ad_id), g in sorted(groups.items()):
        confirmed = [i for i in g["deliveries"] if outcome_status(prim.get(i), as_of)[0] == "confirmed"]
        pend_p = [i for i in g["deliveries"] if outcome_status(prim.get(i), as_of)[0] != "confirmed"]
        outs = sum(prim[i]["count"] for i in confirmed)
        spend_c = sum(spend_by_id[i] for i in confirmed)
        sec_conf = [i for i in g["deliveries"] if secondary_status(sec.get(i))[0] == "confirmed"]
        sec_num = sum(sec[i]["numerator"] for i in sec_conf)
        sec_den = sum(sec[i]["denominator"] for i in sec_conf)
        sec_pend = [i for i in g["deliveries"] if secondary_status(sec.get(i))[0] != "confirmed"]
        active, inactive = limits_for(scope_id, ad_id)
        table.append({
            "scope_id": scope_id,
            "ad_id": ad_id,
            "deliveries": g["deliveries"],
            "spend_usd": round(g["spend"], 2),
            "impressions": g["impr"],
            "clicks": g["clicks"],
            "ctr_pct": round(100 * g["clicks"] / g["impr"], 3) if g["impr"] else None,
            "primary_event": event,
            "primary_confirmed_deliveries": len(confirmed),
            "primary_pending_deliveries": pend_p,
            "primary_outcomes": outs,
            "spend_with_confirmed_outcomes_usd": round(spend_c, 2),
            "cost_per_outcome_usd": round(spend_c / outs, 2) if outs else None,
            "secondary_metric": sec_metric,
            "secondary_num": sec_num,
            "secondary_den": sec_den,
            "secondary_rate_pct": round(100 * sec_num / sec_den, 2) if sec_den else None,
            "secondary_pending_deliveries": sec_pend,
            "active_limits": active,
            "inactive_limits": inactive,
        })
    # Scope eligibility and deliveries with no ad groups at cutoff
    scope_view = [{"scope_id": s, "country": r["country"], "region": r["region"], "audience": r["audience"],
                   "platform": r["platform"], "channel": r["channel"], "os": r["os"], "device": r["device"],
                   "language": r["language"], "eligible": r["eligible"], "max_spend_usd": r["max_spend_usd"]}
                  for s, r in scopes.items()]

    ab_out = []
    if a.ab:
        camp_delivery_ids = [r["delivery_id"] for r in rows(
            con, "SELECT d.delivery_id FROM delivery_report d JOIN ads ON ads.ad_id=d.ad_id WHERE ads.campaign_id=?",
            (campaign_id,))]
        ab_rows = rows(con, f"""SELECT a.*, d.scope_id, d.ad_id, d.spend_usd, d.delivery_date FROM ab_tests a
                                JOIN delivery_report d ON d.delivery_id=a.delivery_id
                                WHERE a.delivery_id IN ({",".join("?" * len(camp_delivery_ids)) or "''"})
                                  AND d.scope_id IN ({qm})
                                ORDER BY a.comparison_id, a.arm_id""", [*camp_delivery_ids, *sc_ids])
        ab_dids = [r["delivery_id"] for r in ab_rows if r["reported_on"] <= as_of]
        prim_ab = latest_reports(con, "outcome_reports", "delivery_id", "event", event, ab_dids, as_of)
        for r in ab_rows:
            vis = r["reported_on"] <= as_of
            st, cnt = outcome_status(prim_ab.get(r["delivery_id"]), as_of) if vis else ("not_yet_reported", None)
            ab_out.append({"comparison_id": r["comparison_id"], "arm_id": r["arm_id"], "delivery_id": r["delivery_id"],
                           "scope_id": r["scope_id"], "ad_id": r["ad_id"], "spend_usd": r["spend_usd"],
                           "reported_on": r["reported_on"], "visible_at_as_of": vis,
                           "changed_element": trunc(r["changed_element"], 120),
                           "held_fixed": trunc(r["held_fixed"], 120),
                           "primary_status": st, "primary_outcomes": cnt})

    total = len(table)
    page = table[a.offset: a.offset + MAX_ROWS]
    payload = {
        "case_id": a.case_id, "campaign_id": campaign_id, "as_of": as_of,
        "primary_event": event, "secondary_metric": sec_metric,
        "scopes": scope_view,
        "campaign_ads": campaign_ads if a.ads else "use --ads",
        "deliveries_after_as_of_excluded": [d["delivery_id"] for d in future],
        "groups_total": total, "offset": a.offset, "groups": page,
        "next_offset": a.offset + MAX_ROWS if a.offset + MAX_ROWS < total else None,
        "ab_tests": ab_out[:MAX_ROWS] if a.ab else None,
    }
    key = a.case_id + (f"_off{a.offset}" if a.offset else "") + ("_ab" if a.ab else "") + (f"_{ad_filter}" if ad_filter else "")
    payload = emit(payload, "query_perf", key)
    print(json.dumps({k: v for k, v in payload.items() if k not in ("_sha",)}, separators=(",", ":"), ensure_ascii=False))


if __name__ == "__main__":
    main()
