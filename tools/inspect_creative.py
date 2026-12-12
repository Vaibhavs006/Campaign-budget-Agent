"""Creative metadata for one ad: copy, CTA, image size or video duration and frame count, and the
video segment engagement (playbacks, CTA clicks) for the ad's visible deliveries.

Usage: python tools/inspect_creative.py <ad_id> [--as-of YYYY-MM-DD] [--offset N]

Image and video dimensions are read from the file itself (Pillow for images, an MP4 box parser for
video because ffmpeg is not installed). Look at the image yourself with the Read tool only when a
visual detail changes the decision.
"""
import argparse
import json
import struct

from common import DATA, MAX_ROWS, connect, emit, rows, trunc

CONTAINERS = {b"moov", b"trak", b"mdia", b"minf", b"stbl"}


def _boxes(buf, start, end):
    i = start
    while i + 8 <= end:
        size, btype = struct.unpack(">I4s", buf[i:i + 8])
        header = 8
        if size == 1:
            size = struct.unpack(">Q", buf[i + 8:i + 16])[0]
            header = 16
        elif size == 0:
            size = end - i
        if size < header:
            break
        yield btype, i + header, i + size
        i += size


def _time_fields(buf, bs):
    """timescale and duration from an mvhd/mdhd body (version+flags, then creation/modification times)."""
    if buf[bs] == 1:
        return struct.unpack(">I", buf[bs + 20:bs + 24])[0], struct.unpack(">Q", buf[bs + 24:bs + 32])[0]
    return struct.unpack(">I", buf[bs + 12:bs + 16])[0], struct.unpack(">I", buf[bs + 16:bs + 20])[0]


def parse_mp4(path):
    buf = path.read_bytes()
    out = {"tracks": []}
    track = None

    def walk(s, e):
        nonlocal track
        for btype, bs, be in _boxes(buf, s, e):
            if btype == b"trak":
                track = {"handler": None, "timescale": None, "duration_units": None,
                         "width": None, "height": None, "sample_count": None}
                out["tracks"].append(track)
                walk(bs, be)
                track = None
            elif btype in CONTAINERS:
                walk(bs, be)
            elif btype == b"mvhd":
                ts, dur = _time_fields(buf, bs)
                out["movie_timescale"], out["movie_duration_s"] = ts, round(dur / ts, 3) if ts else None
            elif btype == b"mdhd" and track is not None:
                ts, dur = _time_fields(buf, bs)
                track["timescale"], track["duration_units"] = ts, dur
            elif btype == b"hdlr" and track is not None:
                track["handler"] = buf[bs + 8:bs + 12].decode("latin1")
            elif btype == b"tkhd" and track is not None:
                ver = buf[bs]
                track["width"], track["height"] = [v / 65536 for v in struct.unpack(">II", buf[be - 8:be])]
            elif btype == b"stsz" and track is not None:
                track["sample_count"] = struct.unpack(">I", buf[bs + 8:bs + 12])[0]

    walk(0, len(buf))
    vt = next((t for t in out["tracks"] if t["handler"] == "vide"), None)
    if vt:
        dur = round(vt["duration_units"] / vt["timescale"], 3) if vt["timescale"] else None
        out["video"] = {"width": vt["width"], "height": vt["height"], "duration_s": dur,
                        "frame_count": vt["sample_count"]}
    out.pop("tracks")
    return out


def image_meta(path):
    from PIL import Image
    with Image.open(path) as im:
        w, h = im.size
        return {"width": w, "height": h, "format": im.format, "mode": im.mode,
                "aspect": round(w / h, 3) if h else None}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("ad_id")
    ap.add_argument("--as-of")
    ap.add_argument("--offset", type=int, default=0)
    a = ap.parse_args()
    con = connect()
    ad = rows(con, "SELECT * FROM ads WHERE ad_id=?", (a.ad_id,))
    if not ad:
        raise SystemExit(f"unknown ad_id {a.ad_id}")
    ad = ad[0]
    media = {"path": ad["media_path"] or None}
    if ad["media_path"]:
        p = DATA / ad["media_path"]
        if not p.exists():
            media["error"] = "file missing"
        elif p.suffix.lower() == ".mp4":
            media.update({"type": "video", **parse_mp4(p)})
        else:
            media.update({"type": "image", **image_meta(p)})
    seg_sql = """SELECT v.*, d.scope_id, d.ad_id FROM video_segment_metrics v
                 JOIN delivery_report d ON d.delivery_id=v.delivery_id WHERE d.ad_id=?"""
    params = [a.ad_id]
    if a.as_of:
        seg_sql += " AND v.reported_on<=?"
        params.append(a.as_of)
    seg_sql += " ORDER BY v.delivery_id, v.segment_start_ms"
    segs = rows(con, seg_sql, params)
    seg_out = []
    for s in segs:
        start = s["playbacks_at_start"]
        seg_out.append({
            "delivery_id": s["delivery_id"], "scope_id": s["scope_id"],
            "segment": f"{s['segment_start_ms']}-{s['segment_end_ms']}ms",
            "playbacks_at_start": start, "playbacks_at_end": s["playbacks_at_end"],
            "retained_pct": round(100 * s["playbacks_at_end"] / start, 1) if start else None,
            "cta_clicks": s["cta_clicks"],
            "cta_per_100_starts": round(100 * (s["cta_clicks"] or 0) / start, 2) if start else None,
            "segment_report_id": s["segment_report_id"], "reported_on": s["reported_on"],
        })
    payload = {
        "ad_id": a.ad_id, "campaign_id": ad["campaign_id"], "ad_source": ad["ad_source"], "brand": ad["brand"],
        "cta": ad["cta"], "copy": trunc(ad["ad_copy"], 400), "media": media,
        "segments_total": len(seg_out), "offset": a.offset,
        "segments": seg_out[a.offset:a.offset + MAX_ROWS],
    }
    payload = emit(payload, "creative", a.ad_id + (f"_{a.as_of}" if a.as_of else ""))
    print(json.dumps({k: v for k, v in payload.items() if k != "_sha"}, separators=(",", ":"), ensure_ascii=False))


if __name__ == "__main__":
    main()
