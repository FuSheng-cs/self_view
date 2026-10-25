"""Estimate a night's phone-free interval, assigned to its morning date."""
import time

from . import analytics

METHOD_NOTE = "以夜间最后一次手机使用结束至早上首次解锁或前台使用的间隔估算；不代表实际入睡、醒来或医学睡眠时长。"
WINDOW_NOTE = "按北京时间，查找前一日18:00之后的使用结束和当日04:00–12:00首次使用；跨午夜归到早上日期。"


def _activity(date, phones, now, through=None):
    start, _ = analytics.day_bounds(date)
    night_start, morning_start, morning_end = start - 6 * 3600, start + 4 * 3600, start + 12 * 3600
    if through is not None:
        morning_end = through
    intervals, openings, endings, uses, warnings, sources = [], [], [], [], [], set()
    for phone in phones:
        observed = phone["status"].get("usage_collected_until") or max((s["end"] for s in phone["sessions"]), default=night_start)
        cutoff = min(morning_end, now, observed)
        # Where available, unlock-to-screen-off is more faithful than app
        # lifecycle events behind a lock screen (e.g. notification System UI).
        uses_unlock = any(e["kind"] == "unlock" for e in phone["events"])
        sources.add("unlock_events" if uses_unlock else "foreground_fallback")
        closing_times = {e["ts"] for e in phone["events"] if e["kind"] in {"pause", "screen_off", "lock", "shutdown", "startup"}}
        for s in phone["sessions"]:
            if uses_unlock or s["metric"] != "foreground":
                continue
            a, b = s["start"], min(s["end"], cutoff)
            if b > max(a, night_start):
                intervals.append((max(a, night_start), b))
                # A reconstructed open tail ends at a collection watermark,
                # which is not evidence that the person stopped using a phone.
                if b == s["end"] and (b in closing_times or "id" in s or not phone["events"]):
                    endings.append(b)
            if morning_start <= a < morning_end and a <= cutoff:
                openings.append(a)
        unlocked_at = None
        for e in sorted(phone["events"], key=lambda e: (e["ts"], e["kind"] in {"screen_off", "lock", "shutdown", "startup"})):
            t, kind = e["ts"], e["kind"]
            if t > cutoff:
                break
            # screen_on may be a notification. Only unlock/resume indicates use.
            if kind == "unlock" or (kind == "resume" and not uses_unlock):
                uses.append(t)
                if morning_start <= t < morning_end:
                    openings.append(t)
            if kind == "unlock" and unlocked_at is None:
                unlocked_at = t
            elif kind in {"screen_off", "lock", "shutdown", "startup"} and unlocked_at is not None:
                if t > max(unlocked_at, night_start):
                    intervals.append((max(unlocked_at, night_start), t))
                    endings.append(t)
                unlocked_at = None
        if unlocked_at is not None and cutoff > max(unlocked_at, night_start):
            intervals.append((max(unlocked_at, night_start), cutoff))
        if start <= now < start + 86400:
            s = phone["status"]
            if s.get("enabled") is False or s.get("error") or s.get("permission_usage") is False:
                warnings.append("手机上次报告暂停或使用记录异常，结果可能受漏采影响。")
    return analytics.merge(intervals), openings, endings, uses, warnings, sources


def estimate_day(date, phones, now=None):
    now = time.time() if now is None else now
    start, _ = analytics.day_bounds(date)
    night_start, morning_end = start - 6 * 3600, start + 12 * 3600
    merged, openings, endings, uses, warnings, sources = _activity(date, phones, now)
    wake = min(openings, default=None)
    previous = [b for b in endings if night_start < b <= (wake if wake is not None else min(now, morning_end))]
    bedtime = max(previous, default=None)
    result = {"date": date, "status": "insufficient_data", "estimated_seconds": None,
              "last_phone_use_end": bedtime, "first_phone_use_start": wake,
              "method": "night_phone_inactivity", "method_note": METHOD_NOTE,
              "window_note": WINDOW_NOTE, "sources": sorted(sources),
              "window": {"previous_evening_hour": 18, "morning_start_hour": 4, "morning_end_hour": 12},
              "warnings": list(dict.fromkeys(warnings))}
    if not phones:
        result["reason"] = "尚无手机记录，电脑运行时间不参与睡眠估算。"
    elif wake is None:
        result["status"] = "pending" if now < morning_end else "insufficient_data"
        result["reason"] = "等待早上首次使用记录同步，暂不累计睡眠时长。" if now < morning_end else "04:00–12:00没有收到首次解锁或前台使用记录，无法估算。"
    elif bedtime is None:
        result["reason"] = "已有早上使用记录，但缺少前一晚的使用结束记录。"
    elif bedtime >= wake or any(a < wake and b > bedtime for a, b in merged) or any(bedtime < t < wake for t in uses):
        result["last_phone_use_end"] = None
        result["reason"] = "夜间仍有未确认结束或跨越早上首次使用的手机活动，无法可靠估算。"
    else:
        result.update(status="estimated", estimated_seconds=round(wake - bedtime, 2),
                      reason="已找到夜间使用结束和早上首次使用两端记录。")
        if wake - bedtime < 2 * 3600:
            result["warnings"].append("间隔不足2小时，可能是熬夜、起夜或分段休息；请结合实际作息判断。")
        elif wake - bedtime > 14 * 3600:
            result["warnings"].append("间隔超过14小时，可能包含未使用手机或漏采时间；请结合实际作息判断。")
    result.update(wake_at=wake, wake_source="automatic", interruptions=[], awake_seconds=0,
                  sleep_window_seconds=result["estimated_seconds"], edited_at=None)
    return result


def apply_wake_override(date, phones, automatic, override, now=None):
    """A confirmed wake time extends the original night, preserving earlier awakenings."""
    now = time.time() if now is None else now
    wake, bedtime = override["wake_at"], override["bedtime"]
    if bedtime is None:
        candidate = automatic["last_phone_use_end"]
        bedtime = candidate if candidate is not None and candidate < wake else None
    result = {**automatic, "wake_at": wake, "wake_source": "manual", "edited_at": override["updated_at"],
              "last_phone_use_end": bedtime, "interruptions": [], "awake_seconds": 0,
              "sleep_window_seconds": None, "estimated_seconds": None, "status": "insufficient_data",
              "reason": "已保存起床时间，缺少夜间使用结束记录，暂不能估算睡眠。",
              "method_note": "使用手动确认的起床时间和夜间使用结束记录，扣除中途已记录的用机时长估算；未用手机的清醒时间无法判断。"}
    if bedtime is None or bedtime >= wake:
        return result
    spans, _, endings, _, warnings, _ = _activity(date, phones, now, through=wake)
    points = set(override["awakenings"])
    if automatic["first_phone_use_start"] is not None:
        points.add(automatic["first_phone_use_start"])
    interruptions = []
    for a, b in spans:
        lo, hi = max(a, bedtime), min(b, wake)
        if hi > lo:
            interruptions.append({"start": lo, "end": hi, "seconds": round(hi-lo, 2),
                                  "end_confirmed": b in endings and b <= wake, "source": "phone_usage"})
    for t in sorted(points):
        if bedtime < t < wake and not any(s["start"] <= t <= s["end"] for s in interruptions):
            interruptions.append({"start": t, "end": None, "seconds": 0,
                                  "end_confirmed": False, "source": "previous_wake_time"})
    result["interruptions"] = sorted(interruptions, key=lambda s: s["start"])
    result["awake_seconds"] = round(analytics.duration((s["start"], s["end"]) for s in interruptions if s["end"] is not None), 2)
    result["sleep_window_seconds"] = round(wake-bedtime, 2)
    result["estimated_seconds"] = round(max(0, wake-bedtime-result["awake_seconds"]), 2)
    result["warnings"] = list(dict.fromkeys(warnings))
    if any((p["status"].get("usage_collected_until") or 0) < wake for p in phones):
        result["warnings"].append("起床前的手机记录可能尚未同步齐全，补传后会自动更新中途用机与预估时长。")
    result.update(status="estimated", reason="起床时间已手动确认；此前的醒来记录保留为中途醒来，并扣除已记录的用机时长。")
    if result["estimated_seconds"] < 2*3600 or result["estimated_seconds"] > 14*3600:
        result["warnings"].append("估算间隔偏短或偏长，请结合实际作息判断。")
    return result
