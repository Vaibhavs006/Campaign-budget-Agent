"""Shared helpers: data paths, read-only SQLite access, request lookup, and tool-output caching.

Data is read from the challenge dataset (default: ./_challenge/dataset, override with CBA_DATA_DIR).
Nothing in this module makes a decision; it only retrieves and shapes records.
"""
import csv
import hashlib
import json
import os
import sqlite3
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = Path(os.environ.get("CBA_DATA_DIR", ROOT / "_challenge" / "dataset"))
CACHE = ROOT / "cache"
DECISIONS = ROOT / "decisions"
MAX_ROWS = 20

DBS = {
    "ads": "ads.sqlite",
    "case_scopes": "case_scopes.sqlite",
    "ad_limits": "ad_limits.sqlite",
    "delivery_report": "delivery_report.sqlite",
    "outcome_reports": "outcome_reports.sqlite",
    "secondary_reports": "secondary_reports.sqlite",
    "ab_tests": "ab_tests.sqlite",
    "video_segment_metrics": "video_segment_metrics.sqlite",
}


def connect():
    """Open an in-memory connection with every dataset DB attached read-only."""
    con = sqlite3.connect(":memory:")
    for alias, fname in DBS.items():
        path = (DATA / fname).resolve()
        con.execute(f"ATTACH DATABASE 'file:{path}?mode=ro' AS {alias}")
    con.row_factory = sqlite3.Row
    return con


def rows(con, sql, params=()):
    return [dict(r) for r in con.execute(sql, params).fetchall()]


def load_requests(sample=False):
    """Scored requests (marketing_requests.csv); set sample=True for the 37 sample requests."""
    fname = "sample_marketing_requests.csv" if sample else "marketing_requests.csv"
    with open(DATA / fname, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def get_request(case_id):
    """Look up a request in the scored file first, then the sample file (used for development only)."""
    for sample in (False, True):
        for r in load_requests(sample):
            if r["case_id"] == case_id:
                return r
    raise SystemExit(f"unknown case_id: {case_id}")


def campaign_for(client_id):
    """Accept case_id (case_01) or campaign_id (campaign_03); return (campaign_id, request_or_None)."""
    if client_id.startswith("case_"):
        r = get_request(client_id)
        return r["campaign_id"], r
    return client_id, None


def emit(payload, name, key, compact=True):
    """Write the full payload to cache/<name>/<key>.json, return a short digest for printing."""
    d = CACHE / name
    d.mkdir(parents=True, exist_ok=True)
    text = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    digest = hashlib.sha256(text.encode()).hexdigest()[:12]
    (d / f"{key}.json").write_text(json.dumps(payload, indent=1, sort_keys=True), encoding="utf-8")
    payload["_cache"] = f"cache/{name}/{key}.json"
    payload["_sha"] = digest
    return payload


def trunc(s, n=160):
    if s is None:
        return None
    s = " ".join(str(s).split())
    return s if len(s) <= n else s[: n - 3] + "..."
