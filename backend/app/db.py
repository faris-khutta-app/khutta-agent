"""SQLite persistence (stdlib only). Sessions, plans, notes, approvals, audit log."""
import json
import os
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone

from .config import settings

_lock = threading.RLock()

SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (
  id TEXT PRIMARY KEY, request TEXT NOT NULL, status TEXT NOT NULL,
  phase TEXT, paused INTEGER NOT NULL DEFAULT 0, error TEXT,
  model TEXT NOT NULL DEFAULT '', auto_execute INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS plans (
  id TEXT PRIMARY KEY, session_id TEXT NOT NULL, version INTEGER NOT NULL,
  title TEXT, steps TEXT NOT NULL, status TEXT NOT NULL, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS notes (
  id TEXT PRIMARY KEY, session_id TEXT NOT NULL, step_id INTEGER, kind TEXT NOT NULL,
  title TEXT NOT NULL, content TEXT NOT NULL DEFAULT '', source TEXT, output TEXT,
  lat REAL, lon REAL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS approvals (
  id TEXT PRIMARY KEY, session_id TEXT NOT NULL, plan_id TEXT NOT NULL,
  summary TEXT NOT NULL, actions TEXT NOT NULL, status TEXT NOT NULL,
  created_at TEXT NOT NULL, decided_at TEXT);
CREATE TABLE IF NOT EXISTS audit (
  id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT NOT NULL, ts TEXT NOT NULL,
  type TEXT NOT NULL, tool TEXT, detail TEXT);
CREATE INDEX IF NOT EXISTS idx_audit_session ON audit(session_id);
CREATE INDEX IF NOT EXISTS idx_notes_session ON notes(session_id);
"""

JSON_FIELDS = {"steps", "actions", "output", "detail"}


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def new_id() -> str:
    return uuid.uuid4().hex[:12]


@contextmanager
def conn():
    path = settings.database_path
    d = os.path.dirname(path)
    if d:
        os.makedirs(d, exist_ok=True)
    with _lock:
        c = sqlite3.connect(path, timeout=30)
        c.row_factory = sqlite3.Row
        c.executescript(SCHEMA)
        _migrate(c)
        try:
            yield c
            c.commit()
        finally:
            c.close()


def _migrate(c):
    """Add columns introduced after first deploy; CREATE IF NOT EXISTS will not."""
    cols = {r[1] for r in c.execute("PRAGMA table_info(sessions)")}
    if "model" not in cols:
        c.execute("ALTER TABLE sessions ADD COLUMN model TEXT NOT NULL DEFAULT ''")
    if "auto_execute" not in cols:
        c.execute("ALTER TABLE sessions ADD COLUMN auto_execute INTEGER NOT NULL DEFAULT 0")


def _row(r):
    if r is None:
        return None
    d = dict(r)
    for k in JSON_FIELDS:
        if k in d and isinstance(d[k], str):
            try:
                d[k] = json.loads(d[k])
            except ValueError:
                pass
    return d


def one(sql, args=()):
    with conn() as c:
        return _row(c.execute(sql, args).fetchone())


def many(sql, args=()):
    with conn() as c:
        return [_row(r) for r in c.execute(sql, args).fetchall()]


def run(sql, args=()):
    with conn() as c:
        c.execute(sql, args)


# ---- sessions ----
def create_session(request: str, model: str = "", auto_execute: bool = False) -> dict:
    sid, t = new_id(), now()
    run("INSERT INTO sessions(id,request,status,phase,model,auto_execute,created_at,updated_at) "
        "VALUES(?,?,?,?,?,?,?,?)",
        (sid, request, "planning", "plan", model or "", 1 if auto_execute else 0, t, t))
    return get_session(sid)


def get_session(sid: str):
    s = one("SELECT * FROM sessions WHERE id=?", (sid,))
    if s:
        s["paused"] = bool(s["paused"])
        s["auto_execute"] = bool(s.get("auto_execute"))
    return s


def list_sessions():
    rows = many("SELECT id,request,status,created_at,updated_at FROM sessions ORDER BY created_at DESC LIMIT 100")
    return rows


def update_session(sid: str, **fields):
    fields["updated_at"] = now()
    keys = ", ".join(f"{k}=?" for k in fields)
    run(f"UPDATE sessions SET {keys} WHERE id=?", (*fields.values(), sid))


# ---- plans ----
def add_plan(sid: str, title: str, steps: list) -> dict:
    prev = one("SELECT MAX(version) AS v FROM plans WHERE session_id=?", (sid,))
    version = (prev["v"] or 0) + 1
    run("UPDATE plans SET status='superseded' WHERE session_id=? AND status IN ('active','rejected')", (sid,))
    pid = new_id()
    run("INSERT INTO plans(id,session_id,version,title,steps,status,created_at) VALUES(?,?,?,?,?,?,?)",
        (pid, sid, version, title, json.dumps(steps, ensure_ascii=False), "active", now()))
    return get_plan(pid)


def get_plan(pid: str):
    return one("SELECT * FROM plans WHERE id=?", (pid,))


def active_plan(sid: str):
    return one("SELECT * FROM plans WHERE session_id=? AND status IN ('active','rejected') ORDER BY version DESC LIMIT 1", (sid,))


def save_plan_steps(pid: str, steps: list, title: str | None = None):
    if title is None:
        run("UPDATE plans SET steps=? WHERE id=?", (json.dumps(steps, ensure_ascii=False), pid))
    else:
        run("UPDATE plans SET steps=?, title=? WHERE id=?", (json.dumps(steps, ensure_ascii=False), title, pid))


def set_plan_status(pid: str, status: str):
    run("UPDATE plans SET status=? WHERE id=?", (status, pid))


# ---- notes ----
def add_note(sid, kind, title, content="", source=None, output=None, lat=None, lon=None, step_id=None) -> dict:
    nid, t = new_id(), now()
    run("INSERT INTO notes(id,session_id,step_id,kind,title,content,source,output,lat,lon,created_at,updated_at) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
        (nid, sid, step_id, kind, title, content, source,
         json.dumps(output, ensure_ascii=False) if output is not None else None, lat, lon, t, t))
    return get_note(nid)


def get_note(nid):
    return one("SELECT * FROM notes WHERE id=?", (nid,))


def list_notes(sid):
    return many("SELECT * FROM notes WHERE session_id=? ORDER BY created_at, rowid", (sid,))


def update_note(nid, **fields):
    allowed = {k: v for k, v in fields.items() if k in ("title", "content", "source", "kind", "lat", "lon") and v is not None}
    if not allowed:
        return get_note(nid)
    allowed["updated_at"] = now()
    keys = ", ".join(f"{k}=?" for k in allowed)
    run(f"UPDATE notes SET {keys} WHERE id=?", (*allowed.values(), nid))
    return get_note(nid)


def delete_note(nid):
    run("DELETE FROM notes WHERE id=?", (nid,))


# ---- approvals ----
def add_approval(sid, plan_id, summary, actions) -> dict:
    aid = new_id()
    run("INSERT INTO approvals(id,session_id,plan_id,summary,actions,status,created_at) VALUES(?,?,?,?,?,?,?)",
        (aid, sid, plan_id, summary, json.dumps(actions, ensure_ascii=False), "pending", now()))
    return get_approval(aid)


def get_approval(aid):
    return one("SELECT * FROM approvals WHERE id=?", (aid,))


def pending_approval(sid):
    return one("SELECT * FROM approvals WHERE session_id=? AND status='pending' ORDER BY created_at DESC LIMIT 1", (sid,))


def list_approvals(sid):
    return many("SELECT * FROM approvals WHERE session_id=? ORDER BY created_at", (sid,))


def set_approval_status(aid, status):
    run("UPDATE approvals SET status=?, decided_at=? WHERE id=?", (status, now(), aid))


# ---- audit ----
def audit(sid, type_, tool=None, **detail):
    run("INSERT INTO audit(session_id,ts,type,tool,detail) VALUES(?,?,?,?,?)",
        (sid, now(), type_, tool, json.dumps(detail, ensure_ascii=False, default=str)))


def list_audit(sid):
    return many("SELECT * FROM audit WHERE session_id=? ORDER BY id", (sid,))
