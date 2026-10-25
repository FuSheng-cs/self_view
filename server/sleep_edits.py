"""Owner-only sleep corrections; raw phone events remain the evidence source."""
from datetime import datetime
import json
import re
import time

from . import analytics, db


def validate(date, wake_at=None, now=None):
    now = time.time() if now is None else now
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", date):
        raise ValueError("日期格式应为 YYYY-MM-DD")
    start, end = analytics.day_bounds(date)
    if datetime.fromtimestamp(now, analytics.TZ).date().isoformat() < date or date < "2000-01-01":
        raise ValueError("请选择已经到来的有效日期")
    if wake_at is not None and not start <= wake_at < end:
        raise ValueError("起床时间必须属于正在修改的日期（北京时间）")
    if wake_at is not None and wake_at > now:
        raise ValueError("起床时间不能晚于当前时间")


def save(date, wake_at):
    from .report_data import build_day_report
    validate(date, wake_at)
    with db.connect() as c:
        c.execute("BEGIN IMMEDIATE")
        current = build_day_report(date, connection=c)["sleep"]
        row = c.execute("SELECT * FROM sleep_overrides WHERE date=?", (date,)).fetchone()
        if row and row["wake_at"] == wake_at:
            return current
        bedtime = row["bedtime"] if row and row["bedtime"] is not None else current["last_phone_use_end"]
        if bedtime is not None and wake_at <= bedtime:
            raise ValueError("起床时间应晚于夜间最后使用结束")
        awakenings = set(json.loads(row["awakenings"])) if row else set()
        previous = current.get("wake_at")
        if previous is not None and previous < wake_at:
            awakenings.add(previous)
        c.execute("INSERT INTO sleep_overrides VALUES(?,?,?,?,?) ON CONFLICT(date) DO UPDATE SET "
                  "wake_at=excluded.wake_at,bedtime=excluded.bedtime,awakenings=excluded.awakenings,updated_at=excluded.updated_at",
                  (date, wake_at, bedtime, json.dumps(sorted(awakenings)), time.time()))
        return build_day_report(date, connection=c)["sleep"]


def restore(date):
    validate(date)
    with db.connect() as c:
        c.execute("DELETE FROM sleep_overrides WHERE date=?", (date,))
