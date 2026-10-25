from __future__ import annotations

import math
from collections import defaultdict
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Asia/Shanghai")


def day_bounds(day: str) -> tuple[float, float]:
    start = datetime.strptime(day, "%Y-%m-%d").replace(tzinfo=TZ)
    return start.timestamp(), (start + timedelta(days=1)).timestamp()


def merge(intervals):
    merged = []
    for a, b in sorted((a, b) for a, b in intervals if b > a):
        if merged and a <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], b)
        else:
            merged.append([a, b])
    return merged


def duration(intervals):
    return sum(b - a for a, b in merge(intervals))


def intersect(left, right):
    result = []
    a, b = merge(left), merge(right)
    i = j = 0
    while i < len(a) and j < len(b):
        lo, hi = max(a[i][0], b[j][0]), min(a[i][1], b[j][1])
        if hi > lo:
            result.append([lo, hi])
        if a[i][1] < b[j][1]:
            i += 1
        else:
            j += 1
    return result


def reconstruct(events, start, end, observed_until):
    """Reconstruct activities independently; collapse activity-level overlaps later."""
    active, spans = {}, []
    cutoff = min(end, observed_until or start)
    # Hash identities do not preserve lifecycle order. At the same timestamp,
    # a closing event must win over resume to avoid an invented open tail.
    order = {"startup": 0, "screen_on": 0, "unlock": 0, "resume": 1, "pause": 2,
             "screen_off": 3, "lock": 3, "shutdown": 3}
    for event in sorted(events, key=lambda row: (row["ts"], order.get(row["kind"], 0))):
        t = min(event["ts"], cutoff)
        if event["ts"] > cutoff:
            break
        key = (event["app"], event["instance"])
        if event["kind"] == "resume":
            if key not in active:
                active[key] = (t, event["label"])
        elif event["kind"] == "pause":
            previous = active.pop(key, None)
            if previous:
                spans.append((event["app"], previous[1], previous[0], t))
        elif event["kind"] in {"screen_off", "lock", "shutdown", "startup"}:
            for (app, _), (a, label) in active.items():
                spans.append((app, label, a, t))
            active.clear()
    for (app, _), (a, label) in active.items():
        spans.append((app, label, a, cutoff))
    return [{"app": app, "label": label, "start": max(a, start), "end": min(b, end),
             "metric": "foreground"} for app, label, a, b in spans if min(b, end) > max(a, start)]


def meters(a, b):
    r = 6371000
    lat1, lat2 = math.radians(a[0]), math.radians(b[0])
    dlat, dlon = lat2 - lat1, math.radians(b[1] - a[1])
    h = math.sin(dlat / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin(dlon / 2) ** 2
    return 2 * r * math.asin(min(1, math.sqrt(h)))


def derive_track(points, places):
    from .location_model import derive
    return derive(points, places)


def track_quality(points, segments, *, start=None, end=None):
    accepted = [point for segment in segments for point in segment]
    times = sorted(set(p[2] for p in accepted))
    last = max(points, key=lambda p: p["ts"], default=None)
    from .location_model import MAX_GAP
    unknown = [{"start": a, "end": b, "duration": b-a} for a, b in zip(times, times[1:]) if b-a > MAX_GAP]
    if start is not None and end is not None and end > start:
        if not times:
            unknown = [{"start": start, "end": end, "duration": end-start}]
        else:
            if times[0] > start:
                unknown.insert(0, {"start": start, "end": min(end, times[0]), "duration": min(end, times[0])-start})
            if end > times[-1]:
                unknown.append({"start": max(start, times[-1]), "end": end, "duration": end-max(start, times[-1])})
    gaps = [g for g in unknown if g["duration"] > MAX_GAP]
    return {"points": len(points), "usable_points": len(accepted), "omitted_points": len(points) - len(accepted),
            "gaps": gaps, "unobserved_intervals": unknown,
            "observation_window": {"start": start, "end": end} if start is not None and end is not None else None,
            "latest": {k: last[k] for k in ("ts", "lat", "lon", "accuracy")} if last else None}


def summarize(spans, start, end):
    apps, hourly = {}, [0.0] * 24
    foreground = [s for s in spans if s["metric"] == "foreground"]
    active = [s for s in spans if s["metric"] == "active"]
    for s in foreground:
        key = s["app"]
        app = apps.setdefault(key, {"app": key, "label": s["label"], "intervals": [], "devices": set()})
        app["intervals"].append((s["start"], s["end"]))
        app["devices"].add(s["device"])
    for a, b in merge((s["start"], s["end"]) for s in foreground):
        for i in range(24):
            hourly[i] += max(0, min(b, start + (i + 1) * 3600) - max(a, start + i * 3600))
    result = [{"app": a["app"], "label": a["label"], "seconds": duration(a["intervals"]),
               "devices": sorted(a["devices"])} for a in apps.values()]
    return {"apps": sorted(result, key=lambda a: -a["seconds"]), "hourly": hourly,
            "screen_seconds": duration((s["start"], s["end"]) for s in foreground),
            "active_seconds": duration((s["start"], s["end"]) for s in active)}


def device_summaries(spans, start, end):
    """Personal screen time is mobile-only; computers have an independent report."""
    phone = [s for s in spans if s["platform"] == "android"]
    computers = [s for s in spans if s["platform"] in {"windows", "linux", "macos"}]
    computer = summarize(computers, start, end)
    intervals = defaultdict(lambda: {"foreground": [], "active": []})
    for s in computers:
        intervals[s["device"]][s["metric"]].append((s["start"], s["end"]))
    active_foreground = []
    for device in intervals.values():
        active_foreground.extend(intersect(device["foreground"], device["active"]))
    active_foreground = merge(active_foreground)
    hourly_active = [duration((max(a, start + h * 3600), min(b, start + (h + 1) * 3600))
                              for a, b in active_foreground) for h in range(24)]
    computer.update(sessions=sorted(computers, key=lambda s: s["start"]),
                    hourly_active=hourly_active, active_seconds=duration(active_foreground),
                    excluded_from_total=True)
    return {**summarize(phone, start, end), "summary_scope": "android_only", "computer": computer}

