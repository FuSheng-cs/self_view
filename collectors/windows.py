"""Local-first Windows collector. No screenshots, titles, URLs or keystroke contents."""
from __future__ import annotations

import argparse
import base64
import ctypes
from ctypes import wintypes
import hashlib
import json
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import socket
import sqlite3
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from concurrent.futures import ThreadPoolExecutor
try:
    from .windows_metrics import Metrics
except ImportError:
    from windows_metrics import Metrics

VERSION = "0.4.1"

LABELS = {"code.exe": "Visual Studio Code", "msedge.exe": "Microsoft Edge", "chrome.exe": "Google Chrome",
          "obsidian.exe": "Obsidian", "wechat.exe": "微信", "weixin.exe": "微信", "qq.exe": "QQ",
          "explorer.exe": "文件资源管理器", "windowsterminal.exe": "Windows Terminal", "codex.exe": "Codex"}


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def http_json(url, data=None, token=None, timeout=20):
    headers = {"Accept": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    payload = json.dumps(data, ensure_ascii=False).encode() if data is not None else None
    if payload is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=payload, headers=headers)
    # Device credentials must stay on the configured endpoint.
    with urllib.request.build_opener(NoRedirect).open(req, timeout=timeout) as response:
        return json.load(response)


def protect(text, decrypt=False):
    class Blob(ctypes.Structure):
        _fields_ = [("size", wintypes.DWORD), ("data", ctypes.POINTER(ctypes.c_byte))]
    raw = base64.b64decode(text) if decrypt else text.encode()
    buf = ctypes.create_string_buffer(raw)
    source = Blob(len(raw), ctypes.cast(buf, ctypes.POINTER(ctypes.c_byte)))
    target = Blob()
    fn = ctypes.windll.crypt32.CryptUnprotectData if decrypt else ctypes.windll.crypt32.CryptProtectData
    if not fn(ctypes.byref(source), None, None, None, None, 0, ctypes.byref(target)):
        raise ctypes.WinError()
    try:
        result = ctypes.string_at(target.data, target.size)
        return result.decode() if decrypt else base64.b64encode(result).decode()
    finally:
        ctypes.windll.kernel32.LocalFree(target.data)


def validate_url(url):
    url = url.strip()
    parsed = urllib.parse.urlparse(url)
    try:
        valid_host = bool(parsed.hostname and not any(ch.isspace() for ch in parsed.netloc))
        parsed.port
    except ValueError:
        valid_host = False
    if not valid_host:
        raise ValueError("服务器地址或端口无效")
    if parsed.scheme != "https" and not (parsed.scheme == "http" and parsed.hostname in {"127.0.0.1", "localhost"}):
        raise ValueError("服务器必须使用 HTTPS；仅本机测试允许 HTTP")
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ValueError("服务器地址不能包含凭据、查询参数或片段")
    return url.rstrip("/")


class Queue:
    def __init__(self, path):
        self.c = sqlite3.connect(path, timeout=15)
        self.c.execute("PRAGMA journal_mode=WAL")
        self.c.execute("CREATE TABLE IF NOT EXISTS outbox(id TEXT PRIMARY KEY,payload TEXT NOT NULL)")
        self.c.execute("CREATE TABLE IF NOT EXISTS pending(id TEXT PRIMARY KEY,payload TEXT NOT NULL)")
        self.c.commit()

    def put(self, session):
        self.c.execute("INSERT OR REPLACE INTO outbox VALUES(?,?)", (session["id"], json.dumps(session)))
        self.c.commit()

    def count(self):
        return self.c.execute("SELECT count(*) FROM outbox").fetchone()[0]

    def upload(self, config, status):
        """Freeze retry payloads. Do not delete a tail that changed while sending."""
        batch_id, payload = self.frozen_batch(status)
        if payload.get('observations'):
            capability = http_json(config['url']+'/ingest/v1/capabilities', {}, config['token'])
            if capability.get('observation_schema') != 1:
                raise RuntimeError('服务器需要先升级；行为证据仍保存在本机')
        response = http_json(config["url"] + "/ingest/v1/batch", payload, config["token"])
        if response.get("ok") is not True or response.get("batch_id") != batch_id:
            raise RuntimeError("服务器未确认本次批次")
        if payload.get('observations') and response.get('observations') != len(payload['observations']):
            raise RuntimeError('服务器未确认行为证据数量；保留本机队列')
        with self.c:
            for row in payload["sessions"] + payload.get('observations', []):
                self.c.execute("DELETE FROM outbox WHERE id=? AND payload=?", (row["id"], json.dumps(row)))
            self.c.execute("DELETE FROM pending WHERE id=?", (batch_id,))

    def frozen_batch(self, status):
        # The writer lock is held only while freezing, never during HTTP.
        with self.c:
            self.c.execute("BEGIN IMMEDIATE")
            return self._freeze(status)

    def _freeze(self, status):
        pending = self.c.execute("SELECT id,payload FROM pending LIMIT 1").fetchone()
        if pending:
            batch_id, encoded = pending
            payload = json.loads(encoded)
        else:
            rows = self.c.execute("SELECT rowid,payload FROM outbox ORDER BY rowid LIMIT 500").fetchall()
            status = dict(status)
            observed = status.get("usage_collected_until", 0)
            remaining = self.c.execute("SELECT payload FROM outbox WHERE rowid>?", (rows[-1][0] if rows else 0,)).fetchall()
            status["usage_observed_until"] = observed
            status["usage_collected_until"] = min([observed] + [json.loads(r[0])["start"] for r in remaining if 'kind' not in json.loads(r[0])])
            status["queue_size"] = len(remaining)
            decoded = [json.loads(r[1]) for r in rows]
            payload = {"id": str(uuid.uuid4()), "sessions": [r for r in decoded if 'kind' not in r], "status": status}
            evidence = [r for r in decoded if r.get('kind') == 'device_activity']
            if evidence: payload['observations'] = evidence
            batch_id = payload["id"]
            self.c.execute("INSERT INTO pending VALUES(?,?)", (batch_id, json.dumps(payload)))
        return batch_id, payload


def pair_config(path, url, code):
    """Repair an existing identity without discarding its unacknowledged outbox."""
    previous = json.loads(path.read_text(encoding="utf-8-sig")) if path.exists() else None
    queued = Queue(path.parent / "outbox.db")
    try:
        backlog = queued.count() > 0 or queued.c.execute("SELECT 1 FROM pending LIMIT 1").fetchone() is not None
    finally:
        queued.c.close()
    if previous and backlog and previous["url"].rstrip("/") != url:
        raise ValueError("仍有待传数据，请先修复原服务器连接")
    body = {"code": code, "expected_platform": "windows"}
    if previous and backlog:
        body["expected_device_id"] = previous["device_id"]
    result = http_json(url + "/api/v1/enroll", body)
    if result.get("platform") != "windows":
        raise ValueError("配对码的设备类型不符，请为 Windows 生成配对码")
    if previous and backlog and result.get("device_id") != previous["device_id"]:
        raise ValueError("存在待传数据，请为网站原设备生成修复配对码")
    config = {"device_id": result["device_id"], "name": result["name"], "platform": result["platform"],
              "url": url, "token_dpapi": protect(result["token"])}
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(config, ensure_ascii=False), encoding="utf-8")
    os.replace(temporary, path)


class Native:
    def __init__(self):
        self.pid = 0
        self.user = ctypes.windll.user32
        self.kernel = ctypes.windll.kernel32
        self.user.GetForegroundWindow.restype = wintypes.HWND
        self.kernel.OpenProcess.restype = wintypes.HANDLE
        self.kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        self.kernel.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
        self.kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        self.kernel.GetTickCount64.restype = ctypes.c_ulonglong

    def sample(self):
        self.pid = 0
        class LastInput(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.UINT), ("dwTime", wintypes.DWORD)]
        info = LastInput(ctypes.sizeof(LastInput), 0)
        self.user.GetLastInputInfo(ctypes.byref(info))
        idle = ((self.kernel.GetTickCount64() & 0xFFFFFFFF) - info.dwTime) & 0xFFFFFFFF
        hwnd = self.user.GetForegroundWindow()
        if not hwnd:
            return None, idle / 1000
        pid = wintypes.DWORD()
        self.user.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        self.pid = pid.value
        handle = self.kernel.OpenProcess(0x1000, False, pid.value)
        if not handle:
            return None, idle / 1000
        try:
            buf, length = ctypes.create_unicode_buffer(4096), wintypes.DWORD(4096)
            if not self.kernel.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(length)):
                return None, idle / 1000
            app = Path(buf.value).name.lower()
            if app in {"lockapp.exe", "logonui.exe", "screensaver.exe"} or app.endswith(".scr"):
                return None, idle / 1000
            return (app, LABELS.get(app, Path(app).stem)), idle / 1000
        finally:
            self.kernel.CloseHandle(handle)


def aw_sessions(base="http://127.0.0.1:5600"):
    buckets = http_json(base + "/api/0/buckets/", timeout=3)
    start = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - 2 * 86400))
    end = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() + 1))
    windows, active = [], []
    from datetime import datetime
    def stamp(s):
        return datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()
    for bucket_id, b in buckets.items():
        if "synced-from" in bucket_id:
            continue
        if b.get("type") not in {"currentwindow", "afkstatus"}:
            continue
        q = urllib.parse.urlencode({"start": start, "end": end, "limit": 5000})
        events = http_json(base + "/api/0/buckets/" + urllib.parse.quote(bucket_id, safe="") + "/events?" + q, timeout=8)
        for e in events:
            a, z = stamp(e["timestamp"]), stamp(e["timestamp"]) + e["duration"]
            if z <= a:
                continue
            if b["type"] == "afkstatus" and e["data"].get("status") == "not-afk":
                active.append((a, z))
            elif b["type"] == "currentwindow":
                app = e["data"].get("app", "未知应用").lower()
                key = hashlib.sha256(f'{bucket_id}:{e["id"]}'.encode()).hexdigest()
                windows.append(dict(id="aw:"+key, start=a, end=z, app=app, label=LABELS.get(app, app), metric="foreground"))
    result = list(windows)
    # AFK durations are derived independently of sensitive window metadata.
    for i, (a,b) in enumerate(sorted(active)):
        result.append(dict(id=f"aw:active:{a}", start=a, end=b, app="__active__", label="电脑交互活跃", metric="active"))
    return result


def aw_fresh(sessions, now):
    return any(s.get("metric")=="foreground" and now-60 <= s["end"] <= now+60 for s in sessions)


def retry_delay(error, fallback):
    try:
        seconds=int(error.headers.get("Retry-After", "0"))
    except (AttributeError,TypeError,ValueError):
        seconds=0
    return max(fallback,min(86400,max(0,seconds)))


def upload_in_background(config, directory, status):
    queue=Queue(directory / "outbox.db")
    try:
        queue.upload(config,status)
        return queue.count()
    finally:
        queue.c.close()


def run(config, directory, once=False, prefer_aw=True, *, stop=None, clock=time):
    directory.mkdir(parents=True, exist_ok=True)
    handler = RotatingFileHandler(directory / "collector.log", maxBytes=500_000, backupCount=2, encoding="utf-8")
    logging.basicConfig(level=logging.INFO, handlers=[handler], format="%(asctime)s %(message)s")
    # A per-user file lock prevents two startup mechanisms from double-collecting.
    import msvcrt
    lock = open(directory / "collector.lock", "a+b")
    lock.seek(0)
    lock.write(b"0")
    lock.flush()
    lock.seek(0)
    try:
        msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
    except OSError:
        return
    queue, native = Queue(directory / "outbox.db"), Native()
    try:
        metrics = Metrics()
    except (OSError, AttributeError):
        metrics = None
    uploader=ThreadPoolExecutor(max_workers=1,thread_name_prefix="selfview-upload")
    inflight=None
    tail, active_tail, last_sample, last_flush, next_upload, retry = None, None, clock.time(), 0, 0, 30
    last_aw, aw_ok = 0, False
    def finish_upload(wait=False):
        nonlocal inflight,next_upload,retry
        if inflight is None or (not wait and not inflight.done()):
            return
        try:
            remaining=inflight.result()
            retry,next_upload=30,clock.time()+(5 if remaining else 300)
            logging.info("上传已确认；待上传 %d 条",remaining)
        except (OSError, ValueError, RuntimeError, urllib.error.URLError) as exc:
            logging.warning("上传未完成，保留本地队列：%s", type(exc).__name__)
            next_upload,retry=clock.time()+retry_delay(exc,retry),min(3600,retry*2)
        finally:
            inflight=None
    try:
        while stop is None or not stop():
            now = clock.time()
            finish_upload()
            upload_due=inflight is None and now>=next_upload
            source = "Windows 原生采集"
            current, idle = native.sample()
            if metrics:
                try:
                    for observation in metrics.sample(now,current,idle,getattr(native,'pid',0)):
                        queue.put(observation)
                except (OSError, ValueError, AttributeError):
                    metrics.status = 'unsupported'
            if prefer_aw and now - last_aw >= 300:
                last_aw = now
                try:
                    sessions = aw_sessions()
                    for s in sessions:
                        queue.put(s)
                    aw_ok = aw_fresh(sessions,now)
                except (OSError, ValueError, urllib.error.URLError):
                    aw_ok = False
            if aw_ok and not aw_fresh(sessions,now):
                aw_ok=False
            if aw_ok:
                source = "ActivityWatch"
                for s in (tail,active_tail):
                    if s:queue.put(s)
                tail=active_tail=None
            else:
                # A suspend gap cannot extend the last window through the night.
                if now - last_sample > 20:
                    for s in (tail,active_tail):
                        if s:queue.put(s)
                    tail = active_tail = None
                app = current[0] if current else None
                if tail and tail["app"] != app:
                    tail["end"] = min(now, last_sample + 5)
                    queue.put(tail)
                    tail = None
                if current and tail is None:
                    tail = dict(id="native:"+str(uuid.uuid4()), start=now, end=now, app=app, label=current[1], metric="foreground")
                if tail:
                    tail["end"] = now
                if idle >= 180 or not current:
                    if active_tail:
                        active_tail["end"] = max(active_tail["start"], min(now-idle, now))
                        queue.put(active_tail)
                        active_tail = None
                else:
                    if active_tail is None:
                        active_tail = dict(id="native:active:"+str(uuid.uuid4()), start=now, end=now,
                                           app="__active__", label="电脑交互活跃", metric="active")
                    # Only extend to observed input, so a later idle transition never
                    # needs to shorten a tail the server already acknowledged.
                    active_tail["end"] = max(active_tail["start"], now-idle)
                if now - last_flush >= 30 or once or upload_due:
                    for s in (tail, active_tail):
                        if s:
                            queue.put(s)
                    last_flush = now
            if upload_due:
                observed=max((s["end"] for s in sessions if s.get("metric")=="foreground"),default=now) if aw_ok else now
                status = {"status_sampled_at": now, "usage_collected_until": observed, "queue_size": queue.count(), "collector": source, "error": "", "app_version": VERSION}
                status['network_collection_state'] = metrics.status if metrics else 'unsupported'
                inflight=uploader.submit(upload_in_background,config,directory,status)
            if once:
                finish_upload(wait=True)
                return
            last_sample = now
            clock.sleep(5)
    finally:
        if metrics:
            final = metrics.flush()
            if final: queue.put(final)
        for s in (tail,active_tail):
            if s:queue.put(s)
        uploader.shutdown(wait=True)
        queue.c.close()
        lock.close()


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--config", default=str(Path(os.environ.get("LOCALAPPDATA", ".")) / "SelfView" / "config.json"))
    p.add_argument("--pair", help="一次性配对码；日常采集不需要")
    p.add_argument("--url", default="https://selfview.tiantaishiju.top")
    p.add_argument("--once", action="store_true")
    p.add_argument("--native", action="store_true")
    args = p.parse_args()
    if sys.platform != "win32":
        raise SystemExit("此采集器只支持 Windows")
    path = Path(args.config)
    if args.pair:
        url = validate_url(args.url)
        path.parent.mkdir(parents=True, exist_ok=True)
        pair_config(path, url, args.pair)
        print("配对成功，设备凭据已使用当前 Windows 用户加密保存。")
        return
    config = json.loads(path.read_text(encoding="utf-8-sig"))
    config["url"] = validate_url(config["url"])
    config["token"] = protect(config["token_dpapi"], decrypt=True)
    run(config, path.parent, args.once, not args.native)


if __name__ == "__main__":
    try:
        main()
    except Exception:
        logging.exception("采集端异常退出；本机队列保留，后台任务将尝试重启")
        raise
