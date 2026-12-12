"""Print a campaign brief as compact JSON: campaign, budget, primary (target) metric, qualifying
outcome, decision deadline, and - when a case_id is given - the request's protected metric and limit.

Usage: python tools/load_brief.py <case_id | campaign_id | brand-slug>
"""
import json
import re
import sys

from common import DATA, emit, get_request, load_requests

BRIEFS = DATA / "campaign_briefs"


def parse_brief(path):
    text = path.read_text(encoding="utf-8")
    title = text.splitlines()[0].lstrip("# ").strip()
    sections, current = {}, None
    bullets = {}
    about = []
    for line in text.splitlines():
        if line.startswith("## "):
            current = line[3:].strip()
            sections[current] = []
            continue
        if current == "What the campaign is about" and line.strip():
            about.append(line.strip())
        if current and line.startswith("- "):
            sections[current].append(line[2:].strip())
            m = re.match(r"\*\*(.+?)\*\*\s*(.*)", line[2:].strip())
            if m:
                bullets[m.group(1).strip()] = m.group(2).strip()
    campaign_id = re.search(r"`(campaign_\d+)`", text)
    return {
        "title": title,
        "campaign_id": campaign_id.group(1) if campaign_id else None,
        "about": " ".join(about)[:600],
        "total_budget": bullets.get("Total budget"),
        "testing_allowance": bullets.get("Testing allowance"),
        "decision_deadline": bullets.get("Decision deadline"),
        "primary_metric": bullets.get("Primary metric"),
        "qualifying_outcome": bullets.get("Qualifying outcome"),
    }


def find_brief(campaign_id):
    for p in BRIEFS.glob("*.md"):
        b = parse_brief(p)
        if b["campaign_id"] == campaign_id:
            return b, p.name
    raise SystemExit(f"no brief for {campaign_id}")


def main():
    if len(sys.argv) < 2:
        raise SystemExit(__doc__)
    client = sys.argv[1]
    req = None
    if client.startswith("case_"):
        req = get_request(client)
        campaign_id = req["campaign_id"]
    elif client.startswith("campaign_"):
        campaign_id = client
    else:  # brand slug, e.g. starbucks
        slug_path = BRIEFS / f"{client}.md"
        if not slug_path.exists():
            raise SystemExit(f"unknown client: {client}")
        campaign_id = parse_brief(slug_path)["campaign_id"]
    brief, fname = find_brief(campaign_id)
    out = {"client": client, "campaign_id": campaign_id, "brief_file": f"campaign_briefs/{fname}", **brief}
    if req:
        out["request"] = {
            "case_id": req["case_id"],
            "as_of": req["as_of"],
            "decision_deadline": req["decision_deadline"],
            "budget_usd": req["budget_usd"],
            "objective": req["objective"],
            "success_event": req["success_event"],
            "outcome_value_usd": req["outcome_value_usd"] or None,
            "incentive_cost_usd": req["incentive_cost_usd"] or None,
            "protected_metric": req["secondary_metric"],
            "protected_operator": req["secondary_operator"],
            "protected_limit_pct": float(req["secondary_limit_pct"]),
        }
    key = req["case_id"] if req else campaign_id
    out = emit(out, "brief", key)
    print(json.dumps({k: v for k, v in out.items() if not k.startswith("_sha")}, separators=(",", ":"), ensure_ascii=False))


if __name__ == "__main__":
    main()
