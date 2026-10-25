"""Daily daytime dormitory stay limit derived from saved-place visits."""
from __future__ import annotations

import json
import re
import time

from . import analytics, db

LIMIT_SECONDS = 2 * 3600
NIGHT_START_HOUR = 22
NIGHT_END_HOUR = 8
DORM_KEYWORDS = ("宿舍", "寝室", "公寓", "dorm", "bedroom")
DEFAULT_POLICY = {"lunch_start": "12:00", "lunch_end": "14:00", "place_ids": None}


def _minutes(value):
    if not isinstance(value, str) or not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", value):
        raise ValueError("午休时间格式应为 HH:MM")
    hour, minute = map(int, value.split(":"))
    return hour * 60 + minute


def load_policy(connection):
    row = connection.execute("SELECT value FROM settings WHERE key='dorm_policy'").fetchone()
    return {**DEFAULT_POLICY, **(json.loads(row["value"]) if row else {})}


def save_policy(lunch_start, lunch_end, place_ids):
    lo, hi = _minutes(lunch_start), _minutes(lunch_end)
    if not 8*60 <= lo < hi <= 22*60:
        raise ValueError("午休须在08:00–22:00内，结束时间应晚于开始时间")
    if place_ids is not None and not place_ids:
        raise ValueError("请选择寝室地点，或使用按名称自动识别")
    with db.connect() as c:
        if place_ids is not None:
            active = {r["id"] for r in c.execute("SELECT id FROM places WHERE archived=0")}
            if not set(place_ids) <= active:
                raise ValueError("选定地点不存在或已隐藏，请重新选择")
        policy = {"lunch_start": lunch_start, "lunch_end": lunch_end,
                  "place_ids": sorted(set(place_ids)) if place_ids is not None else None}
        c.execute("INSERT INTO settings(key,value) VALUES('dorm_policy',?) "
                  "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (json.dumps(policy),))
    return policy


def _is_dorm_name(name: str) -> bool:
    lowered = (name or "").strip().lower()
    return any(keyword in lowered for keyword in DORM_KEYWORDS)


def _subtract(interval, excluded):
    pieces = [interval]
    for cut_start, cut_end in excluded:
        next_pieces = []
        for start, end in pieces:
            if cut_end <= start or cut_start >= end:
                next_pieces.append((start, end))
                continue
            if start < cut_start:
                next_pieces.append((start, min(end, cut_start)))
            if cut_end < end:
                next_pieces.append((max(start, cut_end), end))
        pieces = next_pieces
    return [(start, end) for start, end in pieces if end > start]


def _excluded_windows(start, end, policy):
    return [
        (start, min(end, start + NIGHT_END_HOUR * 3600)),
        (start + _minutes(policy["lunch_start"]) * 60, start + _minutes(policy["lunch_end"]) * 60),
        (max(start, start + NIGHT_START_HOUR * 3600), end),
    ]


def summarize(date, start, end, stays, places, android_device_ids, *, policy=None, tracks=(), now=None):
    policy = {**DEFAULT_POLICY, **(policy or {})}
    chosen = policy["place_ids"]
    dorm_places = {p["id"]: p for p in places if
                   (p["id"] in chosen if chosen is not None else _is_dorm_name(p.get("name", "")))}
    names = {p["name"] for p in dorm_places.values()}
    excluded = _excluded_windows(start, end, policy)
    observed_end = min(end, time.time() if now is None else now)
    supported, possible, total, classified = [], [], [], []
    for stay in stays:
        if stay.get("device") not in android_device_ids:
            continue
        if "evidence" in stay:
            classified.extend((max(start, e["start"]), min(observed_end, e["end"])) for e in stay["evidence"])
            for evidence in stay["evidence"]:
                ids = set(evidence["place_ids"])
                if not ids & dorm_places.keys():
                    continue
                a, b = max(start, evidence["start"]), min(observed_end, evidence["end"])
                if b <= a:
                    continue
                if evidence["confidence"] == "supported" and ids <= dorm_places.keys():
                    total.append((a, b));supported.extend(_subtract((a, b), excluded))
                else:
                    possible.extend(_subtract((a, b), excluded))
            # Only narrow transition windows contribute a place-specific possibility.
            if stay.get("place_id") in dorm_places:
                for window in (stay.get("arrival_window", {}), stay.get("departure_window", {})):
                    a, b = window.get("earliest"), window.get("latest")
                    if a is not None and b is not None and 0 < b-a <= 900:
                        possible.extend(_subtract((max(start, a), min(observed_end, b)), excluded))
            continue
        matched = stay.get("place_id") in dorm_places
        nearby = set(stay.get("nearby_places") or [])
        if not matched and not nearby & names:
            continue
        a, b = max(start, stay["start"]), min(observed_end, stay["end"])
        if b <= a:
            continue
        ambiguous = not matched or stay.get("confidence") != "supported" or bool(nearby - names)
        pieces = _subtract((a, b), excluded)
        if ambiguous:
            possible.extend(pieces)
        else:
            total.append((a, b))
            supported.extend(pieces)
    confirmed = analytics.merge(supported)
    uncertain = []
    for interval in analytics.merge(possible):
        uncertain.extend(_subtract(interval, confirmed))
    eligible = round(analytics.duration(confirmed), 2)
    uncertain_seconds = round(analytics.duration(uncertain), 2)
    observed_total = analytics.duration(total)
    phone_tracks = [t for t in tracks if t.get("device") in android_device_ids]
    unknown = None
    for track in phone_tracks:
        if "unobserved_intervals" not in track:
            continue
        gaps = [(max(start, g["start"]), min(observed_end, g["end"])) for g in track["unobserved_intervals"]]
        unknown = gaps if unknown is None else analytics.intersect(unknown, gaps)
    unknown = [piece for interval in (unknown or []) for piece in _subtract(interval, excluded)]
    no_sample = list(unknown)
    if any(t.get("observation_window") for t in phone_tracks) and observed_end > start:
        # Route-only transitions and discarded tiny fragments are not evidence of
        # being away from the dorm. Include them in the conservative unknown bound.
        for interval in _subtract((start, observed_end), analytics.merge(classified)):
            unknown.extend(_subtract(interval, excluded))
    unknown_only = []
    for interval in analytics.merge(unknown):
        unknown_only.extend(_subtract(interval, analytics.merge(confirmed+uncertain)))
    unknown_seconds = round(analytics.duration(unknown_only), 2)
    no_sample_only = [piece for interval in analytics.merge(no_sample)
                      for piece in _subtract(interval, analytics.merge(confirmed+uncertain))]
    unobserved_seconds = round(analytics.duration(no_sample_only), 2)
    samples = sum(t.get("points", 0) for t in phone_tracks)
    usable = sum(t.get("usable_points", 0) for t in phone_tracks)
    usable = max(usable, 1 if total or possible else 0)
    configured = bool(dorm_places)
    available = configured and bool(usable)
    exceeded = available and eligible > LIMIT_SECONDS
    gap_count = sum(1 for t in phone_tracks for g in t.get("gaps", []) if
                    _subtract((max(start, g["start"]), min(observed_end, g["end"])), excluded))
    latest = max((t.get("latest", {}).get("ts", 0) for t in phone_tracks if t.get("latest")), default=0)
    stale = bool(start <= (time.time() if now is None else now) < end and latest and observed_end-latest > 1200)
    status = ("unconfigured" if not configured else "insufficient_data" if not available else
              "exceeded" if exceeded else "at_limit" if eligible == LIMIT_SECONDS else "within_observed_limit")
    return {
        "date": date, "configured": configured, "status": status, "policy": policy,
        "place_ids": sorted(dorm_places), "place_names": sorted(names), "limit_seconds": LIMIT_SECONDS,
        "eligible_seconds": eligible if available else None,
        "remaining_seconds": max(0, round(LIMIT_SECONDS-eligible, 2)) if available else None,
        "exceeded_seconds": max(0, round(eligible-LIMIT_SECONDS, 2)) if available else None,
        "exceeded": bool(exceeded), "uncertain_seconds": uncertain_seconds,
        "possibly_exceeded": bool(available and not exceeded and eligible+uncertain_seconds+unknown_seconds > LIMIT_SECONDS),
        "unknown_seconds": unknown_seconds,
        "unobserved_seconds": unobserved_seconds,
        "unclassified_seconds": round(max(0, unknown_seconds-unobserved_seconds), 2),
        "possible_upper_seconds": round(eligible+uncertain_seconds+unknown_seconds, 2) if available else None,
        "has_dorm_stays": bool(total or possible),
        "excluded_seconds": round(max(0, observed_total-eligible), 2) if available else None,
        "location_samples": samples, "location_gap_count": gap_count, "location_stale": stale,
        "excluded_windows": {"night": "22:00–次日08:00", "lunch": policy["lunch_start"]+"–"+policy["lunch_end"]},
        "policy_note": "每天最多2小时；只累计定位支持的手机寝室停留，重叠时段合并，夜间和午休扣除。",
        "data_note": "定位支持、可能在寝室和无位置记录分别计算；上界包含未记录时段的可能性，缺记录不能证明全天未超限。",
    }
