"""Validate snapshots and merge progress without trusting arrival order."""
import math

from fastapi import HTTPException

CLOCKS = ("usage_collected_until", "usage_observed_until", "location_collected_until", "location_observed_until",
          "status_sampled_at", "last_worker_at", "last_upload_attempt_at", "location_service_seen_at",
          "location_requested_at", "location_last_callback_at", "location_last_saved_at", "location_last_recovery_at")
PROGRESS = ("usage_collected_until", "usage_observed_until", "location_observed_until")


def validate_status(status, now):
    for key in CLOCKS:
        if key in status:
            value = status[key]
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not 0 <= value <= now + 600:
                raise HTTPException(422, "采集状态时间无效，请检查设备时钟")
    if "queue_size" in status and (type(status["queue_size"]) is not int or not 0 <= status["queue_size"] <= 2**31 - 1):
        raise HTTPException(422, "待上传数量无效")
    if "enabled" in status and type(status["enabled"]) is not bool:
        raise HTTPException(422, "记录开关状态无效")
    for key, maximum in (("location_interval_seconds", 86400), ("location_recovery_count", 2**31 - 1)):
        if key in status and (type(status[key]) is not int or not 0 <= status[key] <= maximum):
            raise HTTPException(422, "定位诊断数值无效")
    if "location_health" in status and status["location_health"] not in ("paused", "permission_denied", "system_off", "stale", "fresh", "waiting"):
        raise HTTPException(422, "定位诊断状态无效")


def number(value):
    return value if type(value) in (int, float) and math.isfinite(value) and value >= 0 else 0


def snapshot_clock(status):
    return number(status.get("status_sampled_at")) or max((number(status.get(key)) for key in PROGRESS), default=0)


def merge_status(current, incoming, *, location_proof=None):
    result = dict(current)
    if snapshot_clock(incoming) >= snapshot_clock(current):
        result.update(incoming)
    for key in PROGRESS:
        if key in incoming:
            result[key] = max(number(current.get(key)), incoming[key])
    if location_proof is not None:
        # A queued position is not yet a received position, even if a heartbeat
        # advertises a newer local sample. Keep observation separately.
        result["location_observed_until"] = max(number(result.get("location_observed_until")), incoming.get("location_collected_until", 0))
        result["location_collected_until"] = location_proof
    return result
