from __future__ import annotations

import hashlib
import json
import os
import secrets
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def db_path() -> Path:
    return Path(os.environ.get("SELFVIEW_DB", ROOT / "data" / "selfview.db"))


@contextmanager
def connect():
    path = db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA busy_timeout=15000")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def initialize():
    with connect() as c:
        c.execute("PRAGMA journal_mode=WAL")
        c.executescript("""
        CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS sessions(token_hash TEXT PRIMARY KEY, expires REAL NOT NULL);
        CREATE TABLE IF NOT EXISTS devices(
          id TEXT PRIMARY KEY, name TEXT NOT NULL, platform TEXT NOT NULL,
          token_hash TEXT UNIQUE NOT NULL, created REAL NOT NULL,
          received REAL, status TEXT NOT NULL DEFAULT '{}', revoked INTEGER DEFAULT 0);
        CREATE TABLE IF NOT EXISTS batches(
          device TEXT NOT NULL REFERENCES devices(id), id TEXT NOT NULL, received REAL NOT NULL,
          PRIMARY KEY(device,id));
        CREATE TABLE IF NOT EXISTS usage_events(
          device TEXT NOT NULL REFERENCES devices(id), id TEXT NOT NULL, ts REAL NOT NULL,
          app TEXT NOT NULL, label TEXT NOT NULL, kind TEXT NOT NULL, instance TEXT NOT NULL,
          PRIMARY KEY(device,id));
        CREATE INDEX IF NOT EXISTS events_time ON usage_events(device,ts);
        CREATE TABLE IF NOT EXISTS usage_sessions(
          device TEXT NOT NULL REFERENCES devices(id), id TEXT NOT NULL, start REAL NOT NULL,
          end REAL NOT NULL, app TEXT NOT NULL, label TEXT NOT NULL, metric TEXT NOT NULL,
          PRIMARY KEY(device,id));
        CREATE INDEX IF NOT EXISTS sessions_time ON usage_sessions(device,start,end);
        CREATE TABLE IF NOT EXISTS positions(
          device TEXT NOT NULL REFERENCES devices(id), id TEXT NOT NULL, ts REAL NOT NULL,
          lat REAL NOT NULL, lon REAL NOT NULL, accuracy REAL NOT NULL,
          speed REAL, provider TEXT, PRIMARY KEY(device,id));
        CREATE INDEX IF NOT EXISTS positions_time ON positions(device,ts);
        CREATE TABLE IF NOT EXISTS observations(
          device TEXT NOT NULL REFERENCES devices(id),id TEXT NOT NULL,kind TEXT NOT NULL,
          start REAL NOT NULL,end REAL NOT NULL,sampled_at REAL NOT NULL,app TEXT NOT NULL,label TEXT NOT NULL,payload TEXT NOT NULL,
          PRIMARY KEY(device,id));
        CREATE INDEX IF NOT EXISTS observations_time ON observations(device,start,end);
        CREATE TABLE IF NOT EXISTS day_revisions(date TEXT PRIMARY KEY,revision INTEGER NOT NULL DEFAULT 0);
        CREATE TABLE IF NOT EXISTS activity_labels(
          id TEXT PRIMARY KEY,date TEXT NOT NULL,start REAL NOT NULL,end REAL NOT NULL,
          purpose TEXT NOT NULL,label TEXT NOT NULL,created REAL NOT NULL);
        CREATE INDEX IF NOT EXISTS activity_labels_time ON activity_labels(date,start,end);
        CREATE TABLE IF NOT EXISTS app_purposes(app TEXT PRIMARY KEY,purpose TEXT NOT NULL,label TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS ai_documents(
          date TEXT PRIMARY KEY,revision INTEGER NOT NULL,policy_revision INTEGER NOT NULL,
          generated_at REAL NOT NULL,payload TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS ai_document_errors(date TEXT PRIMARY KEY,updated_at REAL NOT NULL,error TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS places(
          id TEXT PRIMARY KEY,name TEXT NOT NULL,lat REAL NOT NULL,lon REAL NOT NULL,
          radius REAL NOT NULL DEFAULT 150);
        CREATE TABLE IF NOT EXISTS pairing(
          code_hash TEXT PRIMARY KEY,name TEXT NOT NULL,platform TEXT NOT NULL,expires REAL NOT NULL);
        CREATE TABLE IF NOT EXISTS sleep_overrides(
          date TEXT PRIMARY KEY,wake_at REAL NOT NULL,bedtime REAL,
          awakenings TEXT NOT NULL DEFAULT '[]',updated_at REAL NOT NULL);
        CREATE TABLE IF NOT EXISTS mcp_clients(
          id TEXT PRIMARY KEY, metadata TEXT NOT NULL, created REAL NOT NULL);
        CREATE TABLE IF NOT EXISTS mcp_requests(
          id_hash TEXT PRIMARY KEY,client_id TEXT NOT NULL REFERENCES mcp_clients(id),
          params TEXT NOT NULL,expires REAL NOT NULL,csrf_hash TEXT);
        CREATE TABLE IF NOT EXISTS mcp_grants(
          id TEXT PRIMARY KEY,client_id TEXT NOT NULL REFERENCES mcp_clients(id),
          created REAL NOT NULL,last_used REAL,expires REAL NOT NULL,revoked INTEGER NOT NULL DEFAULT 0);
        CREATE TABLE IF NOT EXISTS mcp_codes(
          code_hash TEXT PRIMARY KEY,client_id TEXT NOT NULL REFERENCES mcp_clients(id),
          grant_id TEXT NOT NULL REFERENCES mcp_grants(id),payload TEXT NOT NULL,expires REAL NOT NULL);
        CREATE TABLE IF NOT EXISTS mcp_tokens(
          token_hash TEXT PRIMARY KEY,kind TEXT NOT NULL CHECK(kind IN ('access','refresh')),
          grant_id TEXT NOT NULL REFERENCES mcp_grants(id),payload TEXT NOT NULL,expires REAL NOT NULL);
        """)
        if "note" not in {r[1] for r in c.execute("PRAGMA table_info(places)")}:
            c.execute("ALTER TABLE places ADD COLUMN note TEXT NOT NULL DEFAULT ''")
        if "archived" not in {r[1] for r in c.execute("PRAGMA table_info(places)")}:
            c.execute("ALTER TABLE places ADD COLUMN archived INTEGER NOT NULL DEFAULT 0")
        if "payload_hash" not in {r[1] for r in c.execute("PRAGMA table_info(batches)")}:
            c.execute("ALTER TABLE batches ADD COLUMN payload_hash TEXT")
        if "device_id" not in {r[1] for r in c.execute("PRAGMA table_info(pairing)")}:
            c.execute("ALTER TABLE pairing ADD COLUMN device_id TEXT REFERENCES devices(id)")
        # Form factor belongs to the owner's pairing choice, not client status.
        for table in ('devices','pairing'):
            if 'device_kind' not in {r[1] for r in c.execute('PRAGMA table_info('+table+')')}:
                c.execute("ALTER TABLE "+table+" ADD COLUMN device_kind TEXT NOT NULL DEFAULT ''")
        if 'device' not in {r[1] for r in c.execute('PRAGMA table_info(activity_labels)')}:
            c.execute("ALTER TABLE activity_labels ADD COLUMN device TEXT NOT NULL DEFAULT ''")
        # Cached AI journals include place/sleep/policy conclusions as well as telemetry.
        for table in ('places', 'sleep_overrides', 'app_purposes'):
            for operation in ('INSERT', 'UPDATE', 'DELETE'):
                c.execute(f"CREATE TRIGGER IF NOT EXISTS ai_policy_{table}_{operation} AFTER {operation} ON {table} BEGIN "
                          "INSERT INTO settings(key,value) VALUES('behavior_policy_revision','1') "
                          "ON CONFLICT(key) DO UPDATE SET value=CAST(value AS INTEGER)+1; END")
        for operation in ('INSERT', 'UPDATE', 'DELETE'):
            ref = 'OLD' if operation == 'DELETE' else 'NEW'
            c.execute(f"CREATE TRIGGER IF NOT EXISTS ai_dorm_policy_{operation} AFTER {operation} ON settings "
                      f"WHEN {ref}.key='dorm_policy' BEGIN "
                      "INSERT INTO settings(key,value) VALUES('behavior_policy_revision','1') "
                      "ON CONFLICT(key) DO UPDATE SET value=CAST(value AS INTEGER)+1; END")


def digest(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def password_hash(password: str, salt: str | None = None) -> str:
    salt = salt or secrets.token_hex(16)
    hashed = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), 310_000).hex()
    return salt + ":" + hashed


def check_password(password: str, stored: str) -> bool:
    try:
        return secrets.compare_digest(password_hash(password, stored.split(":")[0]), stored)
    except (ValueError, IndexError):
        return False


def set_password(password: str, *, invalidate_sessions: bool = True):
    if len(password) < 8:
        raise ValueError("密码至少需要 8 个字符")
    initialize()
    with connect() as c:
        c.execute("INSERT OR REPLACE INTO settings VALUES('password',?)", (password_hash(password),))
        if invalidate_sessions:
            c.execute("DELETE FROM sessions")
            c.execute("UPDATE mcp_grants SET revoked=1")


def device_kind(platform: str, stored: str = '') -> str:
    return ('tablet' if stored=='tablet' else 'phone') if platform=='android' else 'computer'


def create_device(name: str, platform: str, kind: str = '') -> dict:
    token = secrets.token_urlsafe(40)
    device_id = secrets.token_hex(10)
    with connect() as c:
        c.execute("INSERT INTO devices(id,name,platform,token_hash,created,device_kind) VALUES(?,?,?,?,?,?)",
                  (device_id, name[:80], platform, digest(token), time.time(),device_kind(platform,kind)))
    return {"device_id": device_id, "token": token, "name": name, "platform": platform,'device_kind':device_kind(platform,kind)}

