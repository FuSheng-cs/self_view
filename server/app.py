import json
import os
import secrets
import time
import math
import base64
import re
from collections import defaultdict
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from typing import Literal
from urllib.parse import urlparse
import httpx

from fastapi import BackgroundTasks, Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel as PydanticModel, ConfigDict, Field

from . import analytics, db, dorm_limit, sync, report_data, sleep_edits, observations, behavior, phone_view
from .observations import Observation
from .space import Space, VERSION

ROOT = Path(__file__).resolve().parent.parent
failures = defaultdict(list)


class BaseModel(PydanticModel):
    model_config = ConfigDict(allow_inf_nan=False)


def create_app():
    space = Space.configured()
    @asynccontextmanager
    async def lifespan(app):
        db.initialize()
        async with mcp_server.session_manager.run():
            yield


    app = FastAPI(title="Self View", docs_url=None, redoc_url=None, lifespan=lifespan, root_path=space.prefix)


    @app.middleware("http")
    async def boundary(request: Request, call_next):
        path = space.local_path(request)
        origin = request.headers.get("origin")
        configured = space.origin
        protocol_paths = {"/mcp", "/register", "/token", "/revoke"}
        if request.method in {"POST", "PUT", "DELETE", "PATCH"} and origin and path not in protocol_paths:
            expected = configured or str(request.base_url).rstrip("/")
            if origin != expected:
                return JSONResponse({"detail": "请求来源不匹配"}, status_code=403)
        try:
            length = int(request.headers.get("content-length", "0") or 0)
        except ValueError:
            return JSONResponse({"detail": "无效的请求长度"}, status_code=400)
        if length > 2_000_000:
            return JSONResponse({"detail": "上传批次过大"}, status_code=413)
        if path in {"/register", "/authorize", "/token"}:
            try:
                rate_limit("oauth:"+path+":"+(request.client.host if request.client else "local"), 120 if path=="/token" else 30)
            except HTTPException as error:
                return JSONResponse({"error":"temporarily_unavailable", "error_description":error.detail}, status_code=429, headers={"Retry-After":"60"})
        if path == "/token" and request.method == "POST":
            from urllib.parse import parse_qs
            values = parse_qs((await request.body()).decode("utf-8", errors="replace")).get("resource", [])
            if values and values != [mcp_oauth.resource]:
                return JSONResponse({"error":"invalid_target", "error_description":"Resource does not match this MCP server"}, status_code=400, headers={"Cache-Control":"no-store"})
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Content-Security-Policy"] = ("default-src 'self'; script-src 'self'; "
            "style-src 'self' 'unsafe-inline'; img-src 'self' data: blob: https://*.amap.com https://*.autonavi.com; "
            "connect-src 'self' https://*.amap.com https://*.autonavi.com; worker-src 'self' blob:; "
            "frame-ancestors 'none'; base-uri 'self'")
        if path == "/map-frame":
            # The vendor SDK uses eval internally. Confine that requirement to the
            # map document; the dashboard retains its stricter script policy.
            response.headers["Content-Security-Policy"] = response.headers["Content-Security-Policy"].replace(
                "script-src 'self'", "script-src 'self' 'unsafe-eval' 'unsafe-inline' https://*.amap.com").replace("frame-ancestors 'none'", "frame-ancestors 'self'")
            response.headers["X-Frame-Options"] = "SAMEORIGIN"
        if path.startswith(("/api", "/oauth", "/.well-known")) or path in protocol_paths or path=="/authorize":
            response.headers["Cache-Control"] = "no-store"
        if path.startswith("/oauth"):
            response.headers["Referrer-Policy"] = "strict-origin" if response.headers.get("content-type", "").startswith("text/html") else "no-referrer"
        elif path in {"/", "/map-frame"}:
            response.headers["Cache-Control"] = "no-cache"
        return response


    def owner(request: Request):
        token = request.cookies.get(space.cookie, "")
        with db.connect() as c:
            found = c.execute("SELECT 1 FROM sessions WHERE token_hash=? AND expires>?", (db.digest(token), time.time())).fetchone()
        if not found:
            raise HTTPException(401, "请先登录")
        if space.must_change_password() and space.local_path(request) not in {'/api/v1/me','/api/v1/password','/api/v1/logout'}:
            raise HTTPException(403, '请先修改临时密码')
        return True


    def device(request: Request):
        auth = request.headers.get("authorization", "")
        if not auth.startswith("Bearer "):
            raise HTTPException(401, "缺少设备凭据")
        with db.connect() as c:
            found = c.execute("SELECT * FROM devices WHERE token_hash=? AND revoked=0", (db.digest(auth[7:]),)).fetchone()
        if not found:
            raise HTTPException(401, "设备凭据已失效")
        return dict(found)


    def owntracks_device(request: Request):
        auth = request.headers.get("authorization", "")
        if auth.startswith("Bearer "):
            return device(request)
        try:
            raw = base64.b64decode(auth.removeprefix("Basic "), validate=True).decode()
            username, token = raw.split(":", 1)
        except (ValueError, UnicodeError):
            raise HTTPException(401, "OwnTracks 需要设备认证")
        with db.connect() as c:
            found = c.execute("SELECT * FROM devices WHERE token_hash=? AND revoked=0", (db.digest(token),)).fetchone()
        if not found:
            raise HTTPException(401, "设备凭据已失效")
        return dict(found)


    def rate_limit(key, limit=8):
        now = time.time()
        failures[key] = [t for t in failures[key] if t > now - 60]
        if len(failures[key]) >= limit:
            raise HTTPException(429, "尝试过于频繁，请一分钟后重试")
        failures[key].append(now)
        if len(failures) > 10000:
            failures.clear()


    class Login(BaseModel):
        password: str = Field(max_length=500)


    @app.post("/api/v1/login")
    def login(body: Login, request: Request, response: Response):
        rate_limit("login:" + (request.client.host if request.client else "local"))
        with db.connect() as c:
            row = c.execute("SELECT value FROM settings WHERE key='password'").fetchone()
            if not row:
                raise HTTPException(503, "尚未初始化，请运行服务端初始化命令")
            if not db.check_password(body.password, row["value"]):
                raise HTTPException(401, "密码不正确")
            token = secrets.token_urlsafe(40)
            c.execute("DELETE FROM sessions WHERE expires<?", (time.time(),))
            c.execute("INSERT INTO sessions VALUES(?,?)", (db.digest(token), time.time() + 30 * 86400))
        secure = os.environ.get("SELFVIEW_URL", "").startswith("https://")
        response.set_cookie(space.cookie, token, httponly=True, secure=secure, samesite="strict", max_age=30 * 86400, path=space.cookie_path)
        return {"ok": True, 'space':space.metadata(request), 'password_change_required':space.must_change_password()}


    @app.post("/api/v1/logout")
    def logout(request: Request, response: Response, _=Depends(owner)):
        with db.connect() as c:
            c.execute("DELETE FROM sessions WHERE token_hash=?", (db.digest(request.cookies.get(space.cookie, "")),))
        response.delete_cookie(space.cookie, path=space.cookie_path)
        return {"ok": True}


    @app.get("/api/v1/me")
    def me(request:Request, _=Depends(owner)):
        return {"ok": True, "timezone": "Asia/Shanghai", 'space':space.metadata(request),
                'password_change_required':space.must_change_password()}

    class ChangePassword(BaseModel):
        current_password: str = Field(min_length=1,max_length=500)
        new_password: str = Field(min_length=8,max_length=500)

    @app.put('/api/v1/password')
    def change_password(body:ChangePassword,request:Request,response:Response,_=Depends(owner)):
        rate_limit('password:'+(request.client.host if request.client else 'local'))
        with db.connect() as c:
            c.execute('BEGIN IMMEDIATE')
            old = c.execute("SELECT value FROM settings WHERE key='password'").fetchone()
            if not old or not db.check_password(body.current_password,old[0]):
                raise HTTPException(401,'当前密码不正确')
            if body.current_password == body.new_password:
                raise HTTPException(422,'新密码须与原密码不同')
            c.execute("UPDATE settings SET value=? WHERE key='password'",(db.password_hash(body.new_password),))
            c.execute("INSERT OR REPLACE INTO settings VALUES('password_change_required','0')")
            c.execute('DELETE FROM sessions')
            c.execute('UPDATE mcp_grants SET revoked=1')
            token = secrets.token_urlsafe(40)
            c.execute('INSERT INTO sessions VALUES(?,?)',(db.digest(token),time.time()+30*86400))
        response.set_cookie(space.cookie,token,httponly=True,secure=space.public_url.startswith('https:'),
                            samesite='strict',max_age=30*86400,path=space.cookie_path)
        return {'ok':True,'space':space.metadata(request),'password_change_required':False}

    class SpaceName(BaseModel):
        name:str=Field(min_length=1,max_length=40)

    @app.put('/api/v1/space/name')
    def rename_space(body:SpaceName,request:Request,_=Depends(owner)):
        if not body.name.strip(): raise HTTPException(422,'请填写空间名称')
        with db.connect() as c:
            c.execute("INSERT OR REPLACE INTO settings VALUES('space_name',?)",(body.name.strip(),))
            c.execute("INSERT INTO settings VALUES('behavior_policy_revision','1') ON CONFLICT(key) DO UPDATE SET value=CAST(value AS INTEGER)+1")
        return {'ok':True,'space':space.metadata(request)}


    @app.get("/api/v1/map-config")
    def map_config(_=Depends(owner)):
        key = os.environ.get("AMAP_JS_KEY", "")
        enabled = bool(key and os.environ.get("AMAP_SECURITY_CODE", ""))
        return {"enabled": enabled, "key": key if enabled else "", "service_host": space.path('/_AMapService')}


    @app.get("/_AMapService/{path:path}")
    async def amap_proxy(path: str, request: Request, _=Depends(owner)):
        # Only the JS SDK's map/style endpoints; never an arbitrary forwarding proxy.
        allowed = ("v4/map/", "v3/vectormap", "v3/styles", "v4/tiles", "v3/log/init")
        if not path.startswith(allowed) or ".." in path:
            raise HTTPException(404, "不支持的地图接口")
        code = os.environ.get("AMAP_SECURITY_CODE", "")
        if not code:
            raise HTTPException(503, "高德地图尚未配置")
        host = "webapi.amap.com" if path.startswith("v4/map/styles") else "restapi.amap.com"
        params = [(k, v) for k, v in request.query_params.multi_items() if k.lower() != "jscode"]
        params.append(("jscode", code))
        try:
            async with httpx.AsyncClient(timeout=15, follow_redirects=False) as client:
                upstream = await client.get(f"https://{host}/{path}", params=params,
                                            headers={"Referer": os.environ.get("SELFVIEW_URL", "").rstrip("/") + "/"})
        except httpx.HTTPError:
            raise HTTPException(502, "高德地图服务暂时不可用") from None
        if len(upstream.content) > 8_000_000:
            raise HTTPException(502, "地图响应过大")
        media_type = upstream.headers.get("content-type", "application/octet-stream")
        callback = request.query_params.get("callback", "")
        # Amap returns JSONP with application/json. With nosniff, browsers reject
        # that script even though the payload is valid. Validate its callback first.
        if re.fullmatch(r"[A-Za-z_$][A-Za-z0-9_$]{0,150}", callback) and upstream.content.startswith((callback + "(").encode()):
            media_type = "application/javascript"
        return Response(upstream.content, status_code=upstream.status_code,
                        media_type=media_type,
                        headers={"Cache-Control": "private, no-store"})


    class Pairing(BaseModel):
        name: str = Field(min_length=1, max_length=80)
        platform: Literal["android", "windows", "linux", "macos"]
        device_id: str | None = Field(default=None, max_length=80)
        device_kind: Literal['phone','tablet'] | None = None


    @app.post("/api/v1/pairing")
    def pairing(body: Pairing, _=Depends(owner)):
        code = secrets.token_hex(5).upper()
        with db.connect() as c:
            kind=db.device_kind(body.platform,body.device_kind or '')
            if body.device_kind and body.platform!='android':
                raise HTTPException(422,'手机／平板类型只适用于Android设备')
            if body.device_id:
                original = c.execute("SELECT platform,device_kind FROM devices WHERE id=?", (body.device_id,)).fetchone()
                if not original or original["platform"] != body.platform:
                    raise HTTPException(404, "需要修复的设备不存在或类型不符")
                kind=db.device_kind(original['platform'],original['device_kind'])
                if body.device_kind and body.device_kind!=kind:
                    raise HTTPException(422,'修复配对必须保留原设备的手机／平板类型')
            c.execute("DELETE FROM pairing WHERE expires<?", (time.time(),))
            c.execute("INSERT INTO pairing(code_hash,name,platform,expires,device_id,device_kind) VALUES(?,?,?,?,?,?)",
                      (db.digest(code), body.name, body.platform, time.time() + 600, body.device_id,kind))
        return {"code": code, "expires_in": 600}


    class Enroll(BaseModel):
        code: str = Field(min_length=8, max_length=40)
        expected_device_id: str | None = Field(default=None, max_length=80)
        expected_platform: Literal["android", "windows", "linux", "macos"] | None = None


    @app.post("/api/v1/enroll")
    def enroll(body: Enroll, request: Request):
        rate_limit("enroll:" + (request.client.host if request.client else "local"), 12)
        with db.connect() as c:
            c.execute("BEGIN IMMEDIATE")
            row = c.execute("SELECT * FROM pairing WHERE code_hash=? AND expires>?", (db.digest(body.code.strip().upper()), time.time())).fetchone()
            if not row:
                raise HTTPException(400, "配对码无效或已过期")
            if body.expected_platform and row["platform"] != body.expected_platform:
                raise HTTPException(409, "配对码的设备类型不符，请在网站为当前设备选择正确类型")
            if body.expected_device_id and row["device_id"] != body.expected_device_id:
                raise HTTPException(409, "本机有待传数据，请使用原设备的修复配对码")
            c.execute("DELETE FROM pairing WHERE code_hash=?", (row["code_hash"],))
            token, device_id = secrets.token_urlsafe(40), row["device_id"] or secrets.token_hex(10)
            if row["device_id"]:
                c.execute("UPDATE devices SET token_hash=?,name=?,revoked=0 WHERE id=?", (db.digest(token), row["name"], device_id))
            else:
                c.execute("INSERT INTO devices(id,name,platform,token_hash,created,device_kind) VALUES(?,?,?,?,?,?)",
                          (device_id, row["name"], row["platform"], db.digest(token), time.time(),row['device_kind']))
        return {"device_id": device_id, "token": token, "name": row["name"], "platform": row["platform"],
                'device_kind':db.device_kind(row['platform'],row['device_kind']),
                'space_id':space.id,'space_name':space.name()}


    class Event(BaseModel):
        id: str = Field(min_length=1, max_length=180)
        ts: float
        app: str = Field(default="", max_length=200)
        label: str = Field(default="", max_length=200)
        kind: Literal["resume", "pause", "screen_off", "screen_on", "lock", "unlock", "shutdown", "startup"]
        instance: str = Field(default="", max_length=180)


    class UsageSession(BaseModel):
        id: str = Field(min_length=1, max_length=180)
        start: float
        end: float
        app: str = Field(min_length=1, max_length=200)
        label: str = Field(default="", max_length=200)
        metric: Literal["foreground", "active"] = "foreground"


    class Position(BaseModel):
        id: str = Field(min_length=1, max_length=180)
        ts: float
        lat: float = Field(ge=-90, le=90)
        lon: float = Field(ge=-180, le=180)
        accuracy: float = Field(ge=0, le=100000)
        speed: float | None = Field(default=None, ge=0)
        provider: str = Field(default="fused", max_length=80)


    class Batch(BaseModel):
        id: str = Field(min_length=1, max_length=180)
        events: list[Event] = Field(default_factory=list, max_length=2500)
        sessions: list[UsageSession] = Field(default_factory=list, max_length=2500)
        positions: list[Position] = Field(default_factory=list, max_length=2500)
        observations: list[Observation] = Field(default_factory=list, max_length=2500)
        status: dict = Field(default_factory=dict)


    @app.get('/ingest/v1/capabilities')
    @app.post('/ingest/v1/capabilities')
    def capabilities(d=Depends(device)):
        return {'observation_schema': 1, 'network_scope': ['device', 'uid'], 'version': VERSION, 'space_id':space.id,'space_name':space.name()}


    @app.post("/ingest/v1/batch")
    def ingest(body: Batch, tasks: BackgroundTasks, d=Depends(device)):
        now = time.time()
        timestamps = [e.ts for e in body.events] + [p.ts for p in body.positions]
        timestamps += [t for s in body.sessions for t in (s.start, s.end)]
        if any(t < 946684800 or t > now + 600 for t in timestamps):
            raise HTTPException(422, "事件时间无效，请检查设备时钟")
        if any(s.end < s.start or s.end - s.start > 7 * 86400 for s in body.sessions):
            raise HTTPException(422, "会话起止时间无效")
        try:
            canonical = body.model_dump()
            # Preserve hashes for batches frozen before observation support existed.
            if 'observations' not in body.model_fields_set:
                canonical.pop('observations')
            encoded = json.dumps(canonical, sort_keys=True, separators=(",", ":"), allow_nan=False)
        except (ValueError, TypeError):
            raise HTTPException(422, "状态信息包含无效数值") from None
        if len(json.dumps(body.status, ensure_ascii=False).encode()) > 8000:
            raise HTTPException(422, "状态信息过长")
        sync.validate_status(body.status, now)
        payload_hash = db.digest(encoded)
        with db.connect() as c:
            c.execute("BEGIN IMMEDIATE")
            fresh = c.execute("SELECT status,revoked,platform,token_hash FROM devices WHERE id=?", (d["id"],)).fetchone()
            if not fresh or fresh["revoked"] or fresh["token_hash"] != d["token_hash"]:
                raise HTTPException(401, "设备凭据已失效")
            previous = c.execute("SELECT payload_hash FROM batches WHERE device=? AND id=?", (d["id"], body.id)).fetchone()
            if previous:
                if previous["payload_hash"] and previous["payload_hash"] != payload_hash:
                    raise HTTPException(409, "同一批次标识对应不同内容，请保留本地数据并检查客户端")
                c.execute("UPDATE devices SET received=? WHERE id=?", (now, d["id"]))
                return {"ok": True, "batch_id": body.id, "duplicate": True, 'observations': len(body.observations)}
            for e in body.events:
                c.execute("INSERT OR IGNORE INTO usage_events VALUES(?,?,?,?,?,?,?)",
                          (d["id"], e.id, e.ts, e.app, e.label or e.app, e.kind, e.instance))
            for s in body.sessions:
                stored = c.execute("SELECT app,metric FROM usage_sessions WHERE device=? AND id=?", (d["id"], s.id)).fetchone()
                if stored and (stored["app"] != s.app or stored["metric"] != s.metric):
                    raise HTTPException(409, "会话标识与已有记录不一致")
                c.execute("INSERT INTO usage_sessions VALUES(?,?,?,?,?,?,?) ON CONFLICT(device,id) DO UPDATE SET "
                          "start=MIN(usage_sessions.start,excluded.start),end=MAX(usage_sessions.end,excluded.end),label=excluded.label",
                          (d["id"], s.id, s.start, s.end, s.app, s.label or s.app, s.metric))
            for p in body.positions:
                c.execute("INSERT OR IGNORE INTO positions VALUES(?,?,?,?,?,?,?,?)",
                          (d["id"], p.id, p.ts, p.lat, p.lon, p.accuracy, p.speed, p.provider))
            observations.save(c, d['id'], body.observations, now)
            touched = {datetime.fromtimestamp(t, analytics.TZ).date().isoformat() for t in timestamps}
            for row in body.sessions + body.observations:
                touched.update(observations.affected_dates(row.start, row.end))
            # A late evening usage record also changes the following morning's sleep.
            from datetime import timedelta
            sleep_dates = {datetime.fromtimestamp(t,analytics.TZ).date() for t in [e.ts for e in body.events]+[s.end for s in body.sessions]}
            touched.update((date+timedelta(days=1)).isoformat() for date in sleep_dates)
            # Status watermarks can close an open foreground session; invalidate its day too.
            for value in (json.loads(fresh['status']).get('usage_collected_until'), body.status.get('usage_collected_until')):
                if value: touched.add(datetime.fromtimestamp(value, analytics.TZ).date().isoformat())
            observations.dirty(c, touched)
            proof = c.execute("SELECT MAX(ts) FROM positions WHERE device=?", (d["id"],)).fetchone()[0]
            status = sync.merge_status(json.loads(fresh["status"]), body.status,
                                       location_proof=(proof or 0) if fresh["platform"] == "android" else None)
            c.execute("UPDATE devices SET received=?,status=? WHERE id=?", (now, json.dumps(status), d["id"]))
            c.execute("INSERT INTO batches(device,id,received,payload_hash) VALUES(?,?,?,?)", (d["id"], body.id, now, payload_hash))
        tasks.add_task(behavior.materialize, [date for date in touched if date<=datetime.now(analytics.TZ).date().isoformat()])
        return {"ok": True, "batch_id": body.id, "events": len(body.events), "positions": len(body.positions), 'observations': len(body.observations)}


    @app.post("/ingest/v1/owntracks")
    def owntracks(body: dict, tasks: BackgroundTasks, d=Depends(owntracks_device)):
        if body.get("_type") != "location":
            return []
        try:
            payload = {"id": db.digest(json.dumps(body, sort_keys=True, separators=(",", ":"))),
                       "ts": body["tst"], "lat": body["lat"], "lon": body["lon"],
                       "accuracy": body.get("acc", 10000), "provider": "owntracks"}
            point = Position(**payload)
        except (ValueError, KeyError, TypeError):
            raise HTTPException(422, "OwnTracks 位置数据不完整或无效")
        ingest(Batch(id="ot:" + point.id, positions=[point], status={"location_collected_until": point.ts,
               "location_state": "OwnTracks 定位"}), tasks, d)
        return []


    @app.get("/api/v1/devices")
    def devices(_=Depends(owner)):
        with db.connect() as c:
            rows = c.execute("SELECT id,name,platform,device_kind,created,received,status,revoked FROM devices ORDER BY created").fetchall()
        return [{**dict(r), 'device_kind':db.device_kind(r['platform'],r['device_kind']),"status": json.loads(r["status"])} for r in rows]


    @app.delete("/api/v1/devices/{device_id}")
    def revoke(device_id: str, _=Depends(owner)):
        with db.connect() as c:
            c.execute("UPDATE devices SET revoked=1 WHERE id=?", (device_id,))
        return {"ok": True}


    class Place(BaseModel):
        name: str = Field(min_length=1, max_length=80)
        lat: float = Field(ge=-90, le=90)
        lon: float = Field(ge=-180, le=180)
        radius: float = Field(default=150, ge=30, le=1000)
        note: str = Field(default="", max_length=300)


    @app.get("/api/v1/places")
    def places(include_archived: bool = False, _=Depends(owner)):
        with db.connect() as c:
            return [dict(r) for r in c.execute("SELECT * FROM places" + ("" if include_archived else " WHERE archived=0"))]


    @app.post("/api/v1/places")
    def add_place(body: Place, _=Depends(owner)):
        place_id = secrets.token_hex(8)
        with db.connect() as c:
            c.execute("INSERT INTO places(id,name,lat,lon,radius,note) VALUES(?,?,?,?,?,?)", (place_id, body.name, body.lat, body.lon, body.radius, body.note))
        return {"id": place_id, **body.model_dump()}


    @app.delete("/api/v1/places/{place_id}")
    def delete_place(place_id: str, _=Depends(owner)):
        with db.connect() as c:
            result = c.execute("UPDATE places SET archived=1 WHERE id=?", (place_id,))
            if not result.rowcount:
                raise HTTPException(404, "地点不存在")
        return {"ok": True}


    @app.post("/api/v1/places/{place_id}/restore")
    def restore_place(place_id: str, _=Depends(owner)):
        with db.connect() as c:
            result = c.execute("UPDATE places SET archived=0 WHERE id=?", (place_id,))
            if not result.rowcount:
                raise HTTPException(404, "地点不存在")
        return {"ok": True}


    @app.put("/api/v1/places/{place_id}")
    def update_place(place_id: str, body: Place, _=Depends(owner)):
        with db.connect() as c:
            result = c.execute("UPDATE places SET name=?,lat=?,lon=?,radius=?,note=? WHERE id=?",
                               (body.name, body.lat, body.lon, body.radius, body.note, place_id))
            if not result.rowcount:
                raise HTTPException(404, "地点不存在")
        return {"id": place_id, **body.model_dump()}


    @app.get("/api/v1/day")
    def day(date: str, device_id: str | None = None, _=Depends(owner)):
        return report_data.build_day_report(date, device_id)

    @app.get('/api/v1/experience/day')
    def day_experience(date:str,_=Depends(owner)):
        # The diary, counters and behaviour explain the same received snapshot.
        try:
            with db.connect() as c:
                c.execute('BEGIN')
                data=phone_view.day(date,c)
        except ValueError as error:
            raise HTTPException(422,str(error)) from None
        return data

    @app.get('/api/v1/experience/week')
    def phone_week(date:str,_=Depends(owner)):
        try:
            with db.connect() as c:
                c.execute('BEGIN')
                return phone_view.week(date,c)
        except ValueError as error:
            raise HTTPException(422,str(error)) from None

    def checked_document(date):
        try:
            return behavior.document(date)
        except ValueError as error:
            raise HTTPException(422, str(error)) from None
        except (OSError, RuntimeError):
            raise HTTPException(503, '行为记录暂未生成，请稍后重试；采集数据已保留') from None

    @app.get('/api/v1/behavior/day')
    def behavior_day(date: str, _=Depends(owner)):
        return checked_document(date)

    @app.get('/api/v1/behavior/week')
    def behavior_week(date: str, _=Depends(owner)):
        try:
            return behavior.weekly(date)
        except ValueError as error:
            raise HTTPException(422, str(error)) from None

    @app.get('/api/v1/ai/export')
    def ai_export(date: str, format: Literal['json', 'jsonl']='json', _=Depends(owner)):
        data = checked_document(date)
        content = behavior.json_lines(data) if format == 'jsonl' else json.dumps(data, ensure_ascii=False, indent=2)
        return Response(content, media_type='application/x-ndjson' if format == 'jsonl' else 'application/json',
                        headers={'Content-Disposition': f'attachment; filename="selfview-ai-{date}.{format}"'})

    class ActivityLabel(BaseModel):
        date: str
        start: float
        end: float
        purpose: Literal['development','reading','video','audio','communication','browsing','work','learning','leisure','games','daily','unknown']
        label: str = Field(default='', max_length=100)
        device: str = Field(default='', max_length=80)

    @app.get('/api/v1/behavior/labels')
    def labels(date: str, _=Depends(owner)):
        checked_document(date)
        with db.connect() as c:
            return [dict(r) for r in c.execute('SELECT * FROM activity_labels WHERE date=? ORDER BY start,created', (date,))]

    @app.post('/api/v1/behavior/labels')
    def label_activity(body: ActivityLabel, tasks: BackgroundTasks, _=Depends(owner)):
        checked_document(body.date)
        start, end = analytics.day_bounds(body.date)
        if not start <= body.start < body.end <= min(end, time.time()):
            raise HTTPException(422, '标注区间须在所选日期且已经发生')
        key = secrets.token_hex(12)
        with db.connect() as c:
            if body.device and not c.execute('SELECT 1 FROM devices WHERE id=?',(body.device,)).fetchone():
                raise HTTPException(422, '设备不存在')
            c.execute('INSERT INTO activity_labels VALUES(?,?,?,?,?,?,?,?)',
                      (key, body.date, body.start, body.end, body.purpose, body.label.strip(), time.time(),body.device))
            observations.dirty(c, [body.date])
        tasks.add_task(behavior.materialize, [body.date])
        return {'id': key, 'ok': True}

    @app.delete('/api/v1/behavior/labels/{key}')
    def remove_activity_label(key: str, tasks: BackgroundTasks, _=Depends(owner)):
        with db.connect() as c:
            row = c.execute('SELECT date FROM activity_labels WHERE id=?', (key,)).fetchone()
            if not row: raise HTTPException(404, '标注不存在')
            c.execute('DELETE FROM activity_labels WHERE id=?', (key,))
            observations.dirty(c, [row['date']])
        tasks.add_task(behavior.materialize, [row['date']])
        return {'ok': True}

    class AppPurpose(BaseModel):
        app: str = Field(min_length=1, max_length=200)
        purpose: Literal['development','reading','video','audio','communication','browsing','work','learning','leisure','games','daily','unknown']
        label: str = Field(default='', max_length=100)

    @app.get('/api/v1/behavior/app-rules')
    def app_rules(_=Depends(owner)):
        with db.connect() as c:
            return {'purposes': behavior.PURPOSES, 'rules': [dict(r) for r in c.execute('SELECT * FROM app_purposes ORDER BY app')]}

    @app.put('/api/v1/behavior/app-rules')
    def set_app_rule(body: AppPurpose, _=Depends(owner)):
        with db.connect() as c:
            c.execute('INSERT OR REPLACE INTO app_purposes VALUES(?,?,?)', (body.app, body.purpose, body.label.strip()))
        return {'ok': True}

    @app.delete('/api/v1/behavior/app-rules/{app_name:path}')
    def delete_app_rule(app_name: str, _=Depends(owner)):
        with db.connect() as c:
            c.execute('DELETE FROM app_purposes WHERE app=?', (app_name,))
        return {'ok': True}


    class DormPolicy(BaseModel):
        lunch_start: str = Field(pattern=r"^(?:[01]\d|2[0-3]):[0-5]\d$")
        lunch_end: str = Field(pattern=r"^(?:[01]\d|2[0-3]):[0-5]\d$")
        place_ids: list[str] | None = Field(default=None, max_length=20)


    @app.put("/api/v1/dorm-policy")
    def change_dorm_policy(body: DormPolicy, _=Depends(owner)):
        try:
            return dorm_limit.save_policy(body.lunch_start, body.lunch_end, body.place_ids)
        except ValueError as error:
            raise HTTPException(422, str(error))


    class WakeTime(BaseModel):
        wake_at: float = Field(gt=0)


    @app.put("/api/v1/sleep/{date}/wake")
    def change_wake(date: str, body: WakeTime, _=Depends(owner)):
        try:
            return sleep_edits.save(date, body.wake_at)
        except ValueError as error:
            raise HTTPException(422, str(error))


    @app.delete("/api/v1/sleep/{date}/wake")
    def restore_wake(date: str, _=Depends(owner)):
        try:
            sleep_edits.restore(date)
        except ValueError as error:
            raise HTTPException(422, str(error))
        return {"ok": True}


    @app.get("/api/v1/export")
    def export(date: str, scope:Literal['all','phone']='all',_=Depends(owner)):
        if scope == 'phone':
            with db.connect() as c:
                c.execute('BEGIN')
                data = phone_view.day(date, c)
        else:
            data = day(date, None, True)
        return JSONResponse(data, headers={"Content-Disposition": f'attachment; filename="selfview-{date}.json"'})


    @app.get("/api/v1/demo")
    def demo(date: str):
        from .demo import make_demo
        try:
            from . import experience
            data=make_demo(date)
            for i,stay in enumerate(data['stays']):
                stay.setdefault('device','phone')
                if not stay.get('place_id'):
                    stay['place_id']='demo-place-'+str(i)
                    data['places'].append(dict(id=stay['place_id'],name=stay['name'],lat=stay['lat'],lon=stay['lon'],radius=60))
            document,reading=experience.preview(data)
            return phone_view.project(data,document)
        except ValueError:
            raise HTTPException(422, "日期格式应为 YYYY-MM-DD")


    @app.get("/healthz")
    def health():
        return {"ok": True, "version": VERSION, 'space_id':space.id}


    @app.get("/downloads/{name}")
    def download(name: str):
        if name not in {"selfview-android.apk", "selfview-windows.zip"}:
            raise HTTPException(404)
        path = ROOT / "dist" / name
        if not path.is_file():
            raise HTTPException(404, "安装包尚未生成")
        return FileResponse(path, filename=name)


    @app.get("/")
    def index(request:Request):
        return HTMLResponse(space.render((ROOT / 'web' / 'index.html').read_text(encoding='utf-8'),request))


    @app.get("/map-frame")
    def map_frame(request:Request,_=Depends(owner)):
        return HTMLResponse(space.render((ROOT / 'web' / 'map-frame.html').read_text(encoding='utf-8'),request))


    app.mount("/assets", StaticFiles(directory=ROOT / "web"), name="assets")

    from .mcp_interface import install as install_mcp
    mcp_server, mcp_oauth = install_mcp(app, owner, rate_limit)


    return app


app = create_app()
