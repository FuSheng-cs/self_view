"""Persistent owner consent and token storage; OAuth parsing and PKCE use the MCP SDK."""
import html
import json
import re
import secrets
import time
from urllib.parse import urlparse

from fastapi import HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from mcp.server.auth.provider import (AccessToken, AuthorizationCode, AuthorizationParams, AuthorizeError,
                                      RefreshToken, RegistrationError, TokenError, construct_redirect_uri)
from mcp.shared.auth import OAuthClientInformationFull, OAuthToken

from . import db
from .space import Space

READ_SCOPE = "selfview.read"
ACCESS_SECONDS = 3600
GRANT_SECONDS = 90 * 86400
REFRESH_SECONDS = 30 * 86400


class StoredCode(AuthorizationCode):
    grant_id: str


class StoredRefresh(RefreshToken):
    grant_id: str


class OwnerOAuth:
    def __init__(self, base, space=None):
        self.space=space or Space.configured()
        self.base = base.rstrip("/")
        self.resource = self.base + "/mcp"

    def valid_redirect(self, address):
        u = urlparse(str(address))
        if u.username or u.password or u.fragment or u.query:
            return False
        if u.scheme == "https" and u.hostname == "chatgpt.com" and u.port in (None, 443):
            return u.path == "/connector_platform_oauth_redirect" or bool(re.fullmatch(r"/connector/oauth/[A-Za-z0-9_-]{6,200}", u.path))
        # Local callback listeners are available only on a local development issuer.
        return (urlparse(self.base).hostname in {"127.0.0.1", "localhost"}
                and u.scheme == "http" and u.hostname in {"127.0.0.1", "localhost"})

    async def get_client(self, client_id):
        with db.connect() as c:
            r = c.execute("SELECT metadata FROM mcp_clients WHERE id=?", (client_id,)).fetchone()
        return OAuthClientInformationFull.model_validate_json(r[0]) if r else None

    async def register_client(self, client_info):
        if client_info.token_endpoint_auth_method != "none":
            raise RegistrationError("invalid_client_metadata", "Use the advertised public-client method 'none' with S256 PKCE")
        if not client_info.redirect_uris or len(client_info.redirect_uris) > 4 or not all(self.valid_redirect(u) for u in client_info.redirect_uris):
            raise RegistrationError("invalid_redirect_uri", "Only ChatGPT OAuth callbacks are accepted")
        if set(client_info.grant_types) - {"authorization_code", "refresh_token"}:
            raise RegistrationError("invalid_client_metadata", "Unsupported grant type")
        if len(client_info.model_dump_json()) > 8000:
            raise RegistrationError("invalid_client_metadata", "Client metadata too large")
        with db.connect() as c:
            c.execute("DELETE FROM mcp_requests WHERE expires<?", (time.time(),))
            c.execute("DELETE FROM mcp_clients WHERE created<? AND NOT EXISTS(SELECT 1 FROM mcp_grants g WHERE g.client_id=mcp_clients.id) "
                      "AND NOT EXISTS(SELECT 1 FROM mcp_requests r WHERE r.client_id=mcp_clients.id)", (time.time()-7*86400,))
            if c.execute("SELECT COUNT(*) FROM mcp_clients").fetchone()[0] >= 1000:
                raise RegistrationError("invalid_client_metadata", "Client registration capacity reached")
            c.execute("INSERT INTO mcp_clients VALUES(?,?,?)", (client_info.client_id, client_info.model_dump_json(), time.time()))

    async def authorize(self, client, params):
        if params.resource != self.resource:
            raise AuthorizeError("invalid_target", "The resource must match the advertised Self View MCP URL")
        if not re.fullmatch(r"[A-Za-z0-9_-]{43}", params.code_challenge):
            raise AuthorizeError("invalid_request", "A valid S256 PKCE challenge is required")
        if set(params.scopes or [READ_SCOPE]) != {READ_SCOPE}:
            raise AuthorizeError("invalid_scope", "Only selfview.read is available")
        request_id = secrets.token_urlsafe(32)
        params.scopes = [READ_SCOPE]
        with db.connect() as c:
            c.execute("DELETE FROM mcp_requests WHERE expires<?", (time.time(),))
            c.execute("INSERT INTO mcp_requests(id_hash,client_id,params,expires) VALUES(?,?,?,?)",
                      (db.digest(request_id), client.client_id, params.model_dump_json(), time.time() + 600))
        return self.base + "/oauth/consent?request=" + request_id

    async def load_authorization_code(self, client, authorization_code):
        with db.connect() as c:
            row = c.execute("SELECT payload FROM mcp_codes WHERE code_hash=? AND client_id=? AND expires>?",
                            (db.digest(authorization_code), client.client_id, time.time())).fetchone()
        if not row:
            return None
        value = json.loads(row[0]); value["code"] = authorization_code
        return StoredCode.model_validate(value)

    def issue_tokens(self, c, client_id, scopes, grant):
        now = int(time.time())
        access = "sv_at_" + secrets.token_urlsafe(40)
        refresh = "sv_rt_" + secrets.token_urlsafe(48)
        access_expiry = min(now + ACCESS_SECONDS, int(grant["expires"]))
        refresh_expiry = min(now + REFRESH_SECONDS, int(grant["expires"]))
        common = dict(client_id=client_id, scopes=scopes, resource=self.resource, subject="owner")
        at = AccessToken(token="", expires_at=access_expiry, claims={"iss": self.base}, **common)
        rt = StoredRefresh(token="", expires_at=refresh_expiry, grant_id=grant["id"], **common)
        for raw, kind, model, expiry in ((access,"access",at,access_expiry),(refresh,"refresh",rt,refresh_expiry)):
            c.execute("INSERT INTO mcp_tokens VALUES(?,?,?,?,?)", (db.digest(raw), kind, grant["id"], model.model_dump_json(), expiry))
        return OAuthToken(access_token=access, token_type="Bearer", expires_in=access_expiry-now,
                          refresh_token=refresh, scope=" ".join(scopes))

    async def exchange_authorization_code(self, client, authorization_code):
        with db.connect() as c:
            c.execute("BEGIN IMMEDIATE")
            r = c.execute("SELECT 1 FROM mcp_codes WHERE code_hash=? AND client_id=? AND expires>?",
                          (db.digest(authorization_code.code), client.client_id, time.time())).fetchone()
            grant = c.execute("SELECT * FROM mcp_grants WHERE id=? AND revoked=0 AND expires>?",
                              (authorization_code.grant_id, time.time())).fetchone()
            if not r or not grant:
                raise TokenError("invalid_grant", "Authorization code expired, consumed, or revoked")
            c.execute("DELETE FROM mcp_codes WHERE code_hash=?", (db.digest(authorization_code.code),))
            return self.issue_tokens(c, client.client_id, authorization_code.scopes, grant)

    async def load_refresh_token(self, client, refresh_token):
        row = self.token_row(refresh_token, "refresh")
        if not row:
            return None
        model = StoredRefresh.model_validate_json(row["payload"])
        if model.client_id != client.client_id:
            return None
        model.token = refresh_token
        return model

    async def exchange_refresh_token(self, client, refresh_token, scopes):
        if set(scopes) != {READ_SCOPE}:
            raise TokenError("invalid_scope", "Only selfview.read is available")
        with db.connect() as c:
            c.execute("BEGIN IMMEDIATE")
            row = c.execute("SELECT 1 FROM mcp_tokens WHERE token_hash=? AND kind='refresh' AND expires>?",
                            (db.digest(refresh_token.token), time.time())).fetchone()
            grant = c.execute("SELECT * FROM mcp_grants WHERE id=? AND revoked=0 AND expires>?",
                              (refresh_token.grant_id, time.time())).fetchone()
            if not row or not grant:
                raise TokenError("invalid_grant", "Refresh token expired, rotated, or revoked")
            c.execute("DELETE FROM mcp_tokens WHERE grant_id=?", (grant["id"],))
            return self.issue_tokens(c, client.client_id, scopes, grant)

    def token_row(self, token, kind):
        if not 20 <= len(token) <= 300:
            return None
        with db.connect() as c:
            row = c.execute("SELECT t.*,g.last_used FROM mcp_tokens t JOIN mcp_grants g ON g.id=t.grant_id "
                            "WHERE t.token_hash=? AND t.kind=? AND t.expires>? AND g.revoked=0 AND g.expires>?",
                            (db.digest(token), kind, time.time(), time.time())).fetchone()
        return dict(row) if row else None

    async def load_access_token(self, token):
        row = self.token_row(token, "access")
        if not row:
            return None
        result = AccessToken.model_validate_json(row["payload"])
        if result.resource != self.resource or result.scopes != [READ_SCOPE]:
            return None
        result.token = token
        return result

    async def verify_token(self, token):
        result = await self.load_access_token(token)
        if result:
            with db.connect() as c:
                c.execute("UPDATE mcp_grants SET last_used=? WHERE id=(SELECT grant_id FROM mcp_tokens WHERE token_hash=?) "
                          "AND (last_used IS NULL OR last_used<?)", (time.time(), db.digest(token), time.time()-60))
        return result

    async def revoke_token(self, token):
        row = self.token_row(token.token, "refresh" if isinstance(token, RefreshToken) else "access")
        if row:
            self.revoke_grant(row["grant_id"])

    def revoke_grant(self, grant_id):
        with db.connect() as c:
            c.execute("UPDATE mcp_grants SET revoked=1 WHERE id=?", (grant_id,))
            c.execute("DELETE FROM mcp_tokens WHERE grant_id=?", (grant_id,))
            c.execute("DELETE FROM mcp_codes WHERE grant_id=?", (grant_id,))

    def consent_row(self, request_id):
        if not re.fullmatch(r"[A-Za-z0-9_-]{43}", request_id):
            raise HTTPException(400, "授权请求无效，请从 ChatGPT 重新连接")
        with db.connect() as c:
            row = c.execute("SELECT r.*,c.metadata FROM mcp_requests r JOIN mcp_clients c ON c.id=r.client_id "
                            "WHERE r.id_hash=? AND r.expires>?", (db.digest(request_id), time.time())).fetchone()
        if not row:
            raise HTTPException(400, "授权请求已过期或已处理，请重新连接")
        return dict(row)

    def consent_page(self, request, request_id, logged_in, error="", status=200):
        row = self.consent_row(request_id)
        csrf = request.cookies.get(self.space.csrf_cookie, "")
        if not re.fullmatch(r"[A-Za-z0-9_-]{43}", csrf):
            csrf = secrets.token_urlsafe(32)
        with db.connect() as c:
            c.execute("UPDATE mcp_requests SET csrf_hash=? WHERE id_hash=?", (db.digest(csrf), row["id_hash"]))
        name = html.escape(str(json.loads(row["metadata"]).get("client_name") or "ChatGPT"))[:160]
        receiver = html.escape(urlparse(json.loads(row["params"])["redirect_uri"]).hostname or "ChatGPT")
        password = '' if logged_in else '<label for="password">Self View 访问密码</label><input id="password" name="password" type="password" autocomplete="current-password" maxlength="500" required><p>密码仅提交到本站，不会交给 ChatGPT。</p>'
        page = f'''<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Self View · 只读授权</title><link rel="stylesheet" href="/assets/oauth.css"></head><body><main><a class="brand" href="/">Self View</a><h1>连接你的日常记录</h1><p>允许 <strong>{name}</strong> 在聊天中按日、按周读取你的记录。</p><p class="receiver">回调接收方：{receiver}</p><ul><li>手机应用时长、每小时统计和电脑独立时长</li><li>地点停留、地点顺序及定位不确定性说明</li><li>最近同步时间和设备记录状态</li></ul><p>接口不提供修改、删除、控制设备或读取原始坐标的工具。授权最长90天，可随时在网站“设备”页撤销。</p><p class="error" role="alert">{html.escape(error)}</p><form method="post" action="/oauth/consent"><input type="hidden" name="request" value="{request_id}"><input type="hidden" name="csrf" value="{csrf}">{password}<button name="decision" value="allow" type="submit">允许只读访问</button><button class="secondary" name="decision" value="deny" type="submit" formnovalidate>取消</button></form></main></body></html>'''
        # HTML form POSTs under no-referrer may send Origin: null. Send only the
        # origin (never the request query) so same-origin CSRF validation works.
        page=page.replace('连接你的日常记录','连接'+html.escape(self.space.name())+'的日常记录')
        response = HTMLResponse(self.space.render(page,request), status_code=status, headers={"Cache-Control":"no-store", "Referrer-Policy":"strict-origin"})
        response.set_cookie(self.space.csrf_cookie, csrf, httponly=True, secure=self.base.startswith("https:"),
                            samesite="lax", max_age=600, path=self.space.path('/oauth'))
        return response

    def approve(self, request_id):
        if self.space.must_change_password():
            raise HTTPException(403,'请先在空间网页修改临时密码，再连接聊天服务')
        with db.connect() as c:
            c.execute("BEGIN IMMEDIATE")
            row = c.execute("SELECT * FROM mcp_requests WHERE id_hash=? AND expires>?",
                            (db.digest(request_id), time.time())).fetchone()
            if not row:
                raise HTTPException(400, "授权请求已过期或已使用")
            params = AuthorizationParams.model_validate_json(row["params"])
            grant_id = secrets.token_hex(16); now = time.time()
            c.execute("INSERT INTO mcp_grants(id,client_id,created,expires) VALUES(?,?,?,?)",
                      (grant_id, row["client_id"], now, now+GRANT_SECONDS))
            code = secrets.token_urlsafe(40)
            model = StoredCode(code="", client_id=row["client_id"], grant_id=grant_id, scopes=[READ_SCOPE],
                               expires_at=now+120, code_challenge=params.code_challenge, redirect_uri=params.redirect_uri,
                               redirect_uri_provided_explicitly=params.redirect_uri_provided_explicitly,
                               resource=self.resource, subject=self.space.id)
            c.execute("INSERT INTO mcp_codes VALUES(?,?,?,?,?)", (db.digest(code), row["client_id"], grant_id,
                                                                 model.model_dump_json(), now+120))
            c.execute("DELETE FROM mcp_requests WHERE id_hash=?", (row["id_hash"],))
        return RedirectResponse(construct_redirect_uri(str(params.redirect_uri), code=code, state=params.state, iss=self.base),
                                status_code=303, headers={"Cache-Control":"no-store", "Referrer-Policy":"no-referrer"})
