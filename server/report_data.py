"""Shared statistics for the website and bounded, read-only MCP reports."""
import json
import time
from contextlib import nullcontext
from fastapi import HTTPException
from . import analytics, db, dorm_limit, sleep
from .location_model import VERSION as LOCATION_ALGORITHM, place_diagnostics


def build_day_report(date: str, device_id: str | None = None, connection=None, platform=None):
    try:
        start, end = analytics.day_bounds(date)
    except ValueError:
        raise HTTPException(422, "日期格式应为 YYYY-MM-DD")
    spans, tracks, stays, device_totals, phone_nights = [], [], [], [], []
    with (nullcontext(connection) if connection is not None else db.connect()) as c:
        if connection is None:
            c.execute("BEGIN")
        all_devices=[dict(r) for r in c.execute('SELECT id,name,platform,device_kind,created,status,received,revoked FROM devices ORDER BY created,id')]
        for d in all_devices:d['device_kind']=db.device_kind(d['platform'],d['device_kind'])
        # A stationary tablet cannot locate its owner or define their wake time.
        # The original first phone stays the personal-context source, even when
        # offline or revoked; never fall back to a tablet's fresher samples.
        primary=next((d for d in all_devices if d['platform']=='android' and d['device_kind']=='phone'),None)
        context_ids={primary['id']} if primary else set()
        devs=[d for d in all_devices if platform is None or d['platform']==platform]
        ps = [dict(r) for r in c.execute("SELECT * FROM places WHERE archived=0")]
        dorm_policy = dorm_limit.load_policy(c)
        correction = c.execute("SELECT * FROM sleep_overrides WHERE date=?", (date,)).fetchone() if device_id is None else None
        for d in devs:
            if device_id and d["id"] != device_id:
                continue
            status = json.loads(d["status"])
            events = c.execute("SELECT * FROM usage_events WHERE device=? AND ts>=? AND ts<? ORDER BY ts,id",
                               (d["id"], start - 2 * 86400, end)).fetchall()
            current = analytics.reconstruct(events, start, end, status.get("usage_collected_until"))
            if d['id'] in context_ids:
                night_start = start - 6 * 3600
                morning_end = max(start + 12 * 3600, correction["wake_at"] if correction else 0)
                night_spans = analytics.reconstruct(events, night_start, morning_end, status.get("usage_collected_until"))
                night_spans += [dict(r) for r in c.execute(
                    "SELECT * FROM usage_sessions WHERE device=? AND end>? AND start<?",
                    (d["id"], night_start, morning_end))]
                phone_nights.append({"events": events, "sessions": night_spans, "status": status})
            current += [dict(r) for r in c.execute("SELECT * FROM usage_sessions WHERE device=? AND end>? AND start<?",
                                                (d["id"], start, end))]
            for s in current:
                s.update(device=d["id"], device_name=d["name"], platform=d["platform"])
                s["start"], s["end"] = max(s["start"], start), min(s["end"], end)
            spans.extend(current)
            if d['id'] in context_ids:
                pts = [dict(r) for r in c.execute("SELECT * FROM positions WHERE device=? AND ts>=? AND ts<? ORDER BY ts",
                                               (d["id"], start, end))]
                segments, found = analytics.derive_track(pts, ps)
                tracks.append({"device": d["id"], "name": d["name"], "segments": segments,
                               **analytics.track_quality(pts, segments, start=start, end=min(end, time.time()))})
                stays.extend({**s, "device": d["id"]} for s in found)
            device_totals.append({"id": d["id"], "name": d["name"], "platform": d["platform"],
                                  "seconds": analytics.duration((s["start"], s["end"]) for s in current if s["metric"] == "foreground"),
                                  "status": status, "received": d["received"], "revoked": bool(d["revoked"])})
            device_totals[-1].update(device_kind=d['device_kind'],created=d['created'])
        sleep_result = sleep.estimate_day(date, phone_nights)
        if correction:
            override = {**dict(correction), "awakenings": json.loads(correction["awakenings"])}
            sleep_result = sleep.apply_wake_override(date, phone_nights, sleep_result, override)
    android_device_ids = context_ids & {d['id'] for d in device_totals}
    dorm_result = dorm_limit.summarize(date, start, end, stays, ps, android_device_ids, policy=dorm_policy, tracks=tracks)
    return {"date": date, "start": start, "end": end, "timezone": "Asia/Shanghai", "demo": False,
            **analytics.device_summaries(spans, start, end), "sleep": sleep_result, "dorm_limit": dorm_result,
            "sessions": sorted(spans, key=lambda s: s["start"]),
            "tracks": tracks, "stays": sorted(stays, key=lambda s: s["start"]), "devices": device_totals, "places": ps,
            "place_diagnostics": place_diagnostics(ps), "location_algorithm": LOCATION_ALGORITHM,
            'personal_context':{'device_id':primary['id'] if primary else None,'device_name':primary['name'] if primary else None,
                                'scope':'primary_phone_only','tablet_location_excluded':True},
            "generated_at": time.time(), "schema_version": 3}

