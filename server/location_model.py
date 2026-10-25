"""Bounded, local evidence for stays; no new measurements or imputed long gaps."""
from __future__ import annotations

import math

from .analytics import meters

VERSION = "stay-v2.1"
MAX_GAP = 900
MIN_VISIT = 120


def percentile(values, fraction):
    ordered = sorted(values)
    position = (len(ordered)-1)*fraction
    lo, hi = math.floor(position), math.ceil(position)
    return ordered[lo] + (ordered[hi]-ordered[lo])*(position-lo)


def place_diagnostics(places):
    result = []
    for i, a in enumerate(places):
        for b in places[i+1:]:
            distance = meters((a["lat"], a["lon"]), (b["lat"], b["lon"]))
            if distance < a["radius"]+b["radius"]:
                result.append({"place_ids": [a["id"], b["id"]], "place_names": [a["name"], b["name"]],
                               "distance_meters": round(distance, 1),
                               "message": "识别范围重叠，请核对地点中心和范围；重叠区域需要连续证据。"})
    return result


def _observations(points, places):
    # Callbacks close in space/time are one evidence group, not independent votes.
    groups = []
    for point in points:
        if groups and point["ts"]-groups[-1][0]["ts"] <= 10 and meters(
                (point["lat"], point["lon"]), (groups[-1][0]["lat"], groups[-1][0]["lon"])) <= 15:
            groups[-1].append(point)
        else:
            groups.append([point])
    observations = []
    for group in groups:
        p = min(group, key=lambda x: (x["accuracy"], x["ts"]))
        ranked = sorted(((meters((p["lat"], p["lon"]), (q["lat"], q["lon"])), q) for q in places),
                        key=lambda row: row[0])
        candidates = [q["id"] for distance, q in ranked if distance <= q["radius"]+p["accuracy"]]
        key, strong = None, False
        if ranked:
            distance, q = ranked[0]
            if distance <= q["radius"]:
                key = q["id"]
                margin = ranked[1][0]-distance if len(ranked)>1 else float("inf")
                strong = p["accuracy"] <= min(80, max(35, q["radius"])) and margin >= max(8, .75*p["accuracy"])
        observations.append({"point": p, "ts": p["ts"], "key": key, "strong": strong,
                             "candidates": candidates, "raw": group})
    # An isolated excursion cannot establish a visit. Keep its local interval uncertain.
    original = [dict(o) for o in observations]
    for i in range(1, len(original)-1):
        left, current, right = original[i-1:i+2]
        if left["strong"] and right["strong"] and left["key"] == right["key"] and right["ts"]-left["ts"] <= MAX_GAP:
            if current["key"] != left["key"] or not current["strong"]:
                observations[i]["key"] = left["key"] if left["key"] in current["candidates"] else None
                observations[i]["strong"] = False
    # Poor fixes overlapping neighbouring buildings do not constitute a change
    # of place merely because the nearest centre changed by a few metres.
    for o in observations:
        if not o['strong'] and len(o['candidates'])>1:o['key']=None
    # Bridge a short ambiguous run only when both independent anchors agree.
    anchor=None
    for i,o in enumerate(observations):
        if not o['strong']:continue
        if anchor is not None:
            left=observations[anchor]
            if o['key']==left['key'] and o['ts']-left['ts']<=MAX_GAP:
                for middle in observations[anchor+1:i]:
                    if left['key'] in middle['candidates']:middle['key']=left['key']
        anchor=i
    return observations


def _evidence_append(rows, row):
    previous = rows[-1] if rows else None
    if previous and previous["end"] == row["start"] and all(previous[k] == row[k] for k in ("confidence", "place_ids")):
        previous["end"] = row["end"]
    else:
        rows.append(row)


def derive(points, places):
    ordered = sorted(points, key=lambda p: (p["ts"], p["accuracy"]))
    segments, accepted, last = [], [], None
    for p in ordered:
        if p["accuracy"] > 250:
            continue
        gap = p["ts"]-last["ts"] if last else 0
        if last and gap > 0 and meters((p["lat"], p["lon"]), (last["lat"], last["lon"]))/gap > 110:
            continue
        if last is None or gap > MAX_GAP:
            segments.append([])
        segments[-1].append([p["lon"], p["lat"], p["ts"], p["accuracy"]])
        accepted.append(p)
        last = p
    observations = _observations(accepted, places)
    named = {p["id"]: p for p in places}
    stays, group = [], []

    def flush():
        if not group or group[-1]["end"]-group[0]["start"] < MIN_VISIT:
            return
        lo, hi = group[0]["left"], group[-1]["right"]
        nodes = observations[lo:hi+1]
        raw = [p for o in nodes for p in o["raw"]]
        keys={edge['key'] for edge in group if edge['key'] is not None}
        key=next(iter(keys)) if len(keys)==1 else None
        evidence = []
        for edge in group:
            _evidence_append(evidence, {k: edge[k] for k in ("start", "end", "confidence", "place_ids")})
        supported = sum(e["end"]-e["start"] for e in evidence if e["confidence"] == "supported")
        duration = group[-1]["end"]-group[0]["start"]
        weight = [1/max(10, p["accuracy"])**2 for p in raw]
        lat = sum(p["lat"]*w for p, w in zip(raw, weight))/sum(weight)
        lon = sum(p["lon"]*w for p, w in zip(raw, weight))/sum(weight)
        candidates = sorted({identity for e in evidence for identity in e["place_ids"]})
        if key and key not in candidates:
            candidates.append(key)
        first_support = next((o["ts"] for o in nodes if o["strong"] and o["key"] == key), group[0]["start"])
        last_support = next((o["ts"] for o in reversed(nodes) if o["strong"] and o["key"] == key), group[-1]["end"])
        previous = next((o for o in reversed(observations[:lo]) if o["strong"] and o["key"] != key), None) if key else None
        following = next((o for o in observations[hi+1:] if o["strong"] and o["key"] != key), None) if key else None
        stays.append({"name": named[key]["name"] if key else "未命名地点", "place_id": key,
                      "lat": lat, "lon": lon, "start": group[0]["start"], "end": group[-1]["end"],
                      "duration": duration, "samples": len(raw), "evidence_groups": len(nodes),
                      "uncertainty": percentile([p["accuracy"] for p in raw], .9),
                      "max_uncertainty": max(p["accuracy"] for p in raw),
                      "confidence": "supported" if key and supported/duration >= .8 else "approximate",
                      "nearby_places": [named[k]["name"] for k in candidates],
                      "candidate_place_ids": candidates, "evidence": evidence,
                      "confirmed_seconds": round(supported, 2), "uncertain_seconds": round(duration-supported, 2),
                      "arrival_window": {"earliest": previous["ts"] if previous else None, "latest": first_support},
                      "departure_window": {"earliest": last_support, "latest": following["ts"] if following else None},
                      "short_visit": duration < 600, "algorithm": VERSION, "estimated": True})

    for i in range(1, len(observations)):
        left, right = observations[i-1:i+1]
        gap = right["ts"]-left["ts"]
        if not 0 < gap <= MAX_GAP:
            flush();group=[];continue
        same = left["key"] == right["key"]
        if not same and left["strong"] and right["strong"]:
            flush();group=[];continue
        key = left["key"] if same else None
        candidates = sorted(set(left["candidates"]) | set(right["candidates"]))
        if key is None:
            distance = meters((left["point"]["lat"], left["point"]["lon"]), (right["point"]["lat"], right["point"]["lon"]))
            if distance > max(50, min(150, left["point"]["accuracy"]+right["point"]["accuracy"])):
                flush();group=[];continue
        supported = key is not None and left["strong"] and right["strong"]
        edge = {"start": left["ts"], "end": right["ts"], "key": key,
                "left": i-1, "right": i, "confidence": "supported" if supported else "approximate",
                "place_ids": [key] if supported else candidates}
        if group:
            anchors={row['key'] for row in group if row['key'] is not None}
            disagree=bool(key and anchors and key not in anchors)
            unsupported_bridge=bool(anchors and key is None and not anchors.intersection(candidates))
            retroactive_assignment=bool(key and not anchors and any(key not in row['place_ids'] for row in group))
            wandered=not anchors and key is None and meters((group[0]['point']['lat'],group[0]['point']['lon']),
                                                           (right['point']['lat'],right['point']['lon']))>150
            if group[-1]['end']!=edge['start'] or disagree or unsupported_bridge or retroactive_assignment or wandered:
                flush();group=[]
        edge["point"] = left["point"]
        group.append(edge)
    flush()
    return segments, stays
