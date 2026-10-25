"""Synthetic data, never persisted or presented as the owner's records."""
from .analytics import day_bounds, device_summaries
from . import dorm_limit
from .sleep import METHOD_NOTE, WINDOW_NOTE


def make_demo(date):
    start, end = day_bounds(date)
    spans = []
    definitions = [("phone", "vivo X100", "android", "微信", "com.tencent.mm", 8.1, 8.4),
                   ("phone", "vivo X100", "android", "哔哩哔哩", "tv.danmaku.bili", 12.2, 12.8),
                   ("phone", "vivo X100", "android", "微信", "com.tencent.mm", 18.2, 18.6),
                   ("pc", "Windows 电脑", "windows", "Visual Studio Code", "Code.exe", 9.0, 11.3),
                   ("pc", "Windows 电脑", "windows", "Microsoft Edge", "msedge.exe", 11.4, 12.1),
                   ("pc", "Windows 电脑", "windows", "Obsidian", "Obsidian.exe", 14.0, 15.5),
                   ("pc", "Windows 电脑", "windows", "Visual Studio Code", "Code.exe", 15.7, 17.2)]
    for device, name, platform, label, app, a, b in definitions:
        spans.append(dict(device=device, device_name=name, platform=platform, label=label, app=app,
                          start=start + a * 3600, end=start + b * 3600, metric="foreground"))
    coords = [(116.324, 39.993), (116.328, 39.991), (116.331, 39.989), (116.335, 39.987), (116.337, 39.985)]
    dorm_place = dict(id="demo-dorm", name="宿舍（示例）", lat=39.993, lon=116.324, radius=50)
    dorm_stay = dict(name=dorm_place["name"], place_id=dorm_place["id"], device="phone",
                     lat=39.993, lon=116.324, start=start+18.7*3600, end=start+22*3600,
                     duration=3.3*3600, samples=16, uncertainty=30, confidence="supported", nearby_places=[dorm_place["name"]])
    dorm_stay.update(confirmed_seconds=3.3*3600, uncertain_seconds=0, short_visit=False,
        arrival_window={"earliest":start+18.4*3600,"latest":start+18.7*3600},
        departure_window={"earliest":start+22*3600,"latest":None},max_uncertainty=30,
        evidence=[dict(start=start+18.7*3600,end=start+22*3600,confidence="supported",place_ids=[dorm_place["id"]])])
    return {"date": date, "start": start, "end": end, "timezone": "Asia/Shanghai", "demo": True,
            **device_summaries(spans, start, end),
            "sleep": {"date": date, "status": "estimated", "estimated_seconds": 9.1 * 3600,
                      "last_phone_use_end": start - 3600, "first_phone_use_start": start + 8.1 * 3600,
                      "method": "night_phone_inactivity", "method_note": METHOD_NOTE,
                      "window_note": WINDOW_NOTE, "reason": "演示用虚构夜间间隔。", "warnings": []},
            "location_algorithm": "stay-v2", "place_diagnostics": [],
            "dorm_limit": dorm_limit.summarize(date, start, end, [dorm_stay], [dorm_place], {"phone"}, now=end),
            "sessions": spans, "places": [dorm_place],
            "tracks": [{"device": "phone", "name": "vivo X100", "points": 42,
                        "segments": [[[x, y, start + (8 + i * .06) * 3600, 30] for i, (x, y) in enumerate(coords)]]}],
            "stays": [{"name": "图书馆（示例）", "lat": 39.985, "lon": 116.337, "start": start + 8.4 * 3600,
                       "end": start + 12.0 * 3600, "duration": 3.6 * 3600, "samples": 18, "uncertainty": 45},
                      dorm_stay],
            "devices": [{"id": d, "name": n, "platform": p, "seconds": sum(s["end"] - s["start"] for s in spans if s["device"] == d),
                         "received": start + 22 * 3600, "status": {"usage_collected_until": start + 22 * 3600}, "revoked": False}
                        for d, n, p in [("phone", "vivo X100", "android"), ("pc", "Windows 电脑", "windows")]]}

