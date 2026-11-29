#!/usr/bin/env python3
"""Private AI Development Control Center API with single-admin authentication."""
import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
import threading
import time
import uuid
from datetime import datetime, timezone
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[2]
DB = Path(os.environ.get("CC_DB_PATH", ROOT / "data" / "control-center.db"))
DB.parent.mkdir(parents=True, exist_ok=True)
PORT = int(os.environ.get("CC_API_PORT", "8788"))
WEB_ORIGINS = {x.strip().rstrip("/") for x in os.environ.get(
    "CC_WEB_ORIGINS", "http://192.168.10.80:8080"
).split(",") if x.strip()}
COOKIE_SECURE = os.environ.get("CC_COOKIE_SECURE", "0").lower() in ("1", "true", "yes")
SESSION_SECONDS = 8 * 60 * 60
PBKDF2_ITERATIONS = 310_000
COOKIE_NAME = "cc_session"
LOCK = threading.Lock()
LOGIN_FAILURES = {}
RATE_LIMIT = 5
RATE_WINDOW = 15 * 60

def now():
    return datetime.now(timezone.utc).isoformat()

def connect():
    c = sqlite3.connect(DB, timeout=15)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA foreign_keys=ON")
    c.execute("PRAGMA journal_mode=WAL")
    return c

def init():
    with connect() as c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS projects(id TEXT PRIMARY KEY,name TEXT NOT NULL,description TEXT DEFAULT '',status TEXT NOT NULL DEFAULT 'active',created_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS roles(id TEXT PRIMARY KEY,name TEXT NOT NULL,description TEXT NOT NULL,skills TEXT NOT NULL,created_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS tasks(id TEXT PRIMARY KEY,project_id TEXT NOT NULL REFERENCES projects(id),title TEXT NOT NULL,description TEXT DEFAULT '',status TEXT NOT NULL DEFAULT 'queued',priority TEXT NOT NULL DEFAULT 'normal',role_id TEXT REFERENCES roles(id),result TEXT DEFAULT '',created_at TEXT NOT NULL,updated_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS events(id TEXT PRIMARY KEY,task_id TEXT REFERENCES tasks(id),kind TEXT NOT NULL,message TEXT NOT NULL,created_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS admin_users(id TEXT PRIMARY KEY,username TEXT NOT NULL UNIQUE,password_hash TEXT NOT NULL,password_salt TEXT NOT NULL,created_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS sessions(token_hash TEXT PRIMARY KEY,username TEXT NOT NULL,csrf_hash TEXT NOT NULL,created_at REAL NOT NULL,expires_at REAL NOT NULL,csrf_token TEXT);
        CREATE TABLE IF NOT EXISTS runs(id TEXT PRIMARY KEY,task_id TEXT NOT NULL REFERENCES tasks(id),orchestrator TEXT NOT NULL DEFAULT 'hermes',status TEXT NOT NULL DEFAULT 'pending',role_id TEXT REFERENCES roles(id),model TEXT,started_at TEXT,finished_at TEXT,result TEXT DEFAULT '',error TEXT DEFAULT '',created_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS approvals(id TEXT PRIMARY KEY,task_id TEXT REFERENCES tasks(id),run_id TEXT REFERENCES runs(id),action TEXT NOT NULL,description TEXT NOT NULL,status TEXT NOT NULL DEFAULT 'pending',requested_by TEXT NOT NULL,decided_by TEXT,decision_note TEXT,created_at TEXT NOT NULL,decided_at TEXT);
        CREATE TABLE IF NOT EXISTS audit_events(id TEXT PRIMARY KEY,actor TEXT NOT NULL,action TEXT NOT NULL,entity_type TEXT NOT NULL,entity_id TEXT,details TEXT NOT NULL DEFAULT '{}',created_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS role_skills(role_id TEXT NOT NULL REFERENCES roles(id),skill TEXT NOT NULL,PRIMARY KEY(role_id,skill));
        """)
        session_columns = {row["name"] for row in c.execute("PRAGMA table_info(sessions)")}
        if "csrf_token" not in session_columns:
            c.execute("ALTER TABLE sessions ADD COLUMN csrf_token TEXT")
        if c.execute("SELECT count(*) FROM roles").fetchone()[0] == 0:
            roles = [
                ("product-analyst","Product Analyst","Requirements, scope and acceptance criteria",["requirements","product discovery"]),
                ("research-analyst","Research Analyst","Evidence gathering and technical research",["research","comparison"]),
                ("architect","Solution Architect","System design, interfaces and trade-offs",["architecture","api design"]),
                ("ux-designer","UI/UX Designer","User flows, interaction and visual design",["ux","accessibility"]),
                ("frontend-dev","Frontend Developer","Dashboard and client application development",["frontend","typescript"]),
                ("backend-dev","Backend Developer","APIs, services and data access",["backend","api"]),
                ("qa-engineer","QA Engineer","Test strategy, automation and regression",["testing","automation"]),
                ("security-reviewer","Security Reviewer","Threat modelling and secure code review",["security","threat modelling"]),
                ("devops-engineer","DevOps Engineer","Containers, CI/CD and observability",["docker","deployment"]),
                ("technical-writer","Technical Writer","Runbooks, API docs and project reports",["documentation","runbooks"])
            ]
            for rid,name,desc,skills in roles:
                c.execute("INSERT INTO roles VALUES(?,?,?,?,?)",(rid,name,desc,json.dumps(skills),now()))

def password_hash(password, salt):
    return hashlib.pbkdf2_hmac("sha256", password.encode(), salt, PBKDF2_ITERATIONS).hex()

def audit(c, actor, action, entity_type, entity_id=None, details=None):
    c.execute("INSERT INTO audit_events VALUES(?,?,?,?,?,?,?)", (
        str(uuid.uuid4()), actor, action, entity_type, entity_id,
        json.dumps(details or {}, ensure_ascii=False), now()
    ))

def admin_exists():
    with connect() as c:
        return c.execute("SELECT 1 FROM admin_users LIMIT 1").fetchone() is not None

def create_session(username):
    token = secrets.token_urlsafe(40)
    csrf = secrets.token_urlsafe(32)
    created = time.time()
    with connect() as c:
        c.execute("DELETE FROM sessions WHERE expires_at < ?", (created,))
        c.execute("INSERT INTO sessions(token_hash,username,csrf_hash,created_at,expires_at,csrf_token) VALUES(?,?,?,?,?,?)", (
            hashlib.sha256(token.encode()).hexdigest(), username,
            hashlib.sha256(csrf.encode()).hexdigest(), created,
            created + SESSION_SECONDS, csrf
        ))
    return token, csrf

class Handler(BaseHTTPRequestHandler):
    server_version = "ControlCenterAPI"
    sys_version = ""

    def log_message(self, *args):
        pass

    def origin_ok(self):
        origin = self.headers.get("Origin", "").rstrip("/")
        return bool(origin and origin in WEB_ORIGINS)

    def cors_headers(self):
        origin = self.headers.get("Origin", "").rstrip("/")
        if origin in WEB_ORIGINS:
            return [
                ("Access-Control-Allow-Origin", origin),
                ("Access-Control-Allow-Credentials", "true"),
                ("Vary", "Origin"),
            ]
        return []

    def send(self, status, obj, headers=None):
        raw = b"" if status == 204 else json.dumps(obj).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        for k, v in self.cors_headers():
            self.send_header(k, v)
        for k, v in (headers or []):
            self.send_header(k, v)
        self.end_headers()
        if status != 204:
            self.wfile.write(raw)

    def body(self):
        try:
            n = int(self.headers.get("Content-Length", "0"))
            if n < 0 or n > 65536:
                raise ValueError("invalid_body_size")
            return json.loads(self.rfile.read(n) or b"{}")
        except (ValueError, json.JSONDecodeError):
            raise ValueError("invalid_json")

    def cookie_token(self):
        try:
            cookie = SimpleCookie()
            cookie.load(self.headers.get("Cookie", ""))
            return cookie[COOKIE_NAME].value if COOKIE_NAME in cookie else None
        except Exception:
            return None

    def load_session(self):
        token = self.cookie_token()
        if not token:
            return None
        token_hash = hashlib.sha256(token.encode()).hexdigest()
        with connect() as c:
            row = c.execute(
                "SELECT username,csrf_hash,csrf_token,expires_at FROM sessions WHERE token_hash=?",
                (token_hash,)
            ).fetchone()
            if not row:
                return None
            if row["expires_at"] < time.time():
                c.execute("DELETE FROM sessions WHERE token_hash=?", (token_hash,))
                return None
            return {"username": row["username"], "csrf_hash": row["csrf_hash"],
                    "csrf_token": row["csrf_token"], "token_hash": token_hash}

    def require_auth(self, write=False):
        session = self.load_session()
        if not session:
            self.send(401, {"error": "authentication_required"})
            return None
        if write:
            supplied = self.headers.get("X-CSRF-Token", "")
            digest = hashlib.sha256(supplied.encode()).hexdigest() if supplied else ""
            if not supplied or not hmac.compare_digest(digest, session["csrf_hash"]):
                self.send(403, {"error": "csrf_check_failed"})
                return None
        return session

    def session_cookie(self, token, max_age=SESSION_SECONDS):
        value = f"{COOKIE_NAME}={token}; Path=/; HttpOnly; SameSite=Strict; Max-Age={max_age}"
        if COOKIE_SECURE:
            value += "; Secure"
        return ("Set-Cookie", value)

    def clear_cookie(self):
        value = f"{COOKIE_NAME}=; Path=/; HttpOnly; SameSite=Strict; Max-Age=0"
        if COOKIE_SECURE:
            value += "; Secure"
        return ("Set-Cookie", value)

    def rate_limited(self, ip):
        now_ts = time.time()
        attempts = [t for t in LOGIN_FAILURES.get(ip, []) if now_ts - t < RATE_WINDOW]
        LOGIN_FAILURES[ip] = attempts
        return len(attempts) >= RATE_LIMIT

    def record_failure(self, ip):
        LOGIN_FAILURES.setdefault(ip, []).append(time.time())

    def do_OPTIONS(self):
        if not self.origin_ok():
            return self.send(403, {"error": "origin_not_allowed"})
        self.send(204, {}, [
            ("Access-Control-Allow-Headers", "Content-Type, X-CSRF-Token"),
            ("Access-Control-Allow-Methods", "GET, POST, PATCH, OPTIONS"),
            ("Access-Control-Max-Age", "600"),
        ])

    def do_GET(self):
        p = urlparse(self.path).path
        if p == "/health":
            return self.send(200, {"ok": True, "service": "control-center-api"})
        if p == "/api/auth/session":
            session = self.load_session()
            if not session:
                return self.send(200, {"authenticated": False, "setup_required": not admin_exists()})
            return self.send(200, {"authenticated": True, "username": session["username"],
                                   "csrf_token": session["csrf_token"]})
        if p.startswith("/api/"):
            if not self.require_auth():
                return
        with connect() as c:
            if p == "/api/projects":
                return self.send(200, [dict(x) for x in c.execute("SELECT * FROM projects ORDER BY created_at DESC")])
            if p == "/api/roles":
                out = []
                for x in c.execute("SELECT * FROM roles ORDER BY name"):
                    d = dict(x); d["skills"] = json.loads(d["skills"]); out.append(d)
                return self.send(200, out)
            if p == "/api/tasks":
                return self.send(200, [dict(x) for x in c.execute("SELECT t.*,p.name project_name,r.name role_name FROM tasks t JOIN projects p ON p.id=t.project_id LEFT JOIN roles r ON r.id=t.role_id ORDER BY t.created_at DESC")])
            if p == "/api/events":
                return self.send(200, [dict(x) for x in c.execute("SELECT * FROM events ORDER BY created_at DESC LIMIT 100")])
            if p == "/api/runs":
                return self.send(200, [dict(x) for x in c.execute(
                    "SELECT r.*,t.title task_title,p.name project_name,ro.name role_name FROM runs r JOIN tasks t ON t.id=r.task_id JOIN projects p ON p.id=t.project_id LEFT JOIN roles ro ON ro.id=r.role_id ORDER BY r.created_at DESC LIMIT 100")])
            if p == "/api/approvals":
                return self.send(200, [dict(x) for x in c.execute(
                    "SELECT a.*,t.title task_title FROM approvals a LEFT JOIN tasks t ON t.id=a.task_id ORDER BY a.created_at DESC LIMIT 100")])
            if p == "/api/audit":
                return self.send(200, [dict(x) for x in c.execute(
                    "SELECT * FROM audit_events ORDER BY created_at DESC LIMIT 200")])
            if p == "/api/overview":
                counts = {r["status"]: r["n"] for r in c.execute("SELECT status,count(*) n FROM tasks GROUP BY status")}
                return self.send(200, {"projects": c.execute("SELECT count(*) FROM projects").fetchone()[0],
                    "tasks": c.execute("SELECT count(*) FROM tasks").fetchone()[0],
                    "roles": c.execute("SELECT count(*) FROM roles").fetchone()[0], "task_status": counts,
                    "runs": c.execute("SELECT count(*) FROM runs").fetchone()[0],
                    "pending_approvals": c.execute("SELECT count(*) FROM approvals WHERE status='pending'").fetchone()[0]})
        self.send(404, {"error": "not_found"})

    def do_POST(self):
        p = urlparse(self.path).path
        if p in ("/api/auth/setup", "/api/auth/login", "/api/auth/logout"):
            if not self.origin_ok():
                return self.send(403, {"error": "origin_not_allowed"})
        if p == "/api/auth/session":
            return self.send(405, {"error": "method_not_allowed"})
        if p in ("/api/auth/setup", "/api/auth/login"):
            try:
                b = self.body()
            except ValueError:
                return self.send(400, {"error": "invalid_json"})
            username = str(b.get("username", "")).strip()
            password = str(b.get("password", ""))
            if not re.fullmatch(r"[A-Za-z0-9_.-]{3,64}", username):
                return self.send(400, {"error": "username_invalid"})
            if p.endswith("/setup"):
                if admin_exists():
                    return self.send(409, {"error": "admin_already_configured"})
                if len(password) < 12 or len(password) > 256:
                    return self.send(400, {"error": "password_must_be_12_to_256_characters"})
                salt = secrets.token_bytes(16)
                with connect() as c:
                    c.execute("INSERT INTO admin_users VALUES(?,?,?,?,?)", (
                        str(uuid.uuid4()), username, password_hash(password, salt),
                        salt.hex(), now()
                    ))
                token, csrf = create_session(username)
                return self.send(201, {"authenticated": True, "username": username, "csrf_token": csrf},
                    [self.session_cookie(token)])
            ip = self.client_address[0]
            if self.rate_limited(ip):
                return self.send(429, {"error": "too_many_attempts_try_later"},
                    [("Retry-After", str(RATE_WINDOW))])
            with connect() as c:
                row = c.execute("SELECT username,password_hash,password_salt FROM admin_users LIMIT 1").fetchone()
            if not row:
                return self.send(409, {"error": "setup_required"})
            salt = bytes.fromhex(row["password_salt"])
            valid = hmac.compare_digest(password_hash(password, salt), row["password_hash"])
            if not valid or username != row["username"]:
                self.record_failure(ip)
                return self.send(401, {"error": "invalid_username_or_password"})
            LOGIN_FAILURES.pop(ip, None)
            token, csrf = create_session(username)
            return self.send(200, {"authenticated": True, "username": username, "csrf_token": csrf},
                [self.session_cookie(token)])
        if p == "/api/auth/logout":
            session = self.require_auth(write=True)
            if not session:
                return
            with connect() as c:
                c.execute("DELETE FROM sessions WHERE token_hash=?", (session["token_hash"],))
            return self.send(200, {"ok": True, "logged_out": True}, [self.clear_cookie()])
        session = self.require_auth(write=True)
        if not session:
            return
        try:
            b = self.body()
        except ValueError:
            return self.send(400, {"error": "invalid_json"})
        stamp = now()
        try:
            with connect() as c:
                if p == "/api/projects":
                    name = (b.get("name") or "").strip()
                    if not name:
                        return self.send(400, {"error": "name_required"})
                    pid = str(uuid.uuid4())
                    c.execute("INSERT INTO projects VALUES(?,?,?,?,?)", (pid, name, b.get("description", ""), "active", stamp))
                    c.execute("INSERT INTO events VALUES(?,?,?,?,?)", (str(uuid.uuid4()), None, "project.created", "Project created: " + name, stamp))
                    audit(c, session["username"], "project.created", "project", pid, {"name": name})
                    return self.send(201, {"id": pid, "name": name, "status": "active"})
                if p == "/api/tasks":
                    title = (b.get("title") or "").strip(); project = b.get("project_id")
                    if not title or not project:
                        return self.send(400, {"error": "title_and_project_id_required"})
                    if not c.execute("SELECT 1 FROM projects WHERE id=?", (project,)).fetchone():
                        return self.send(404, {"error": "project_not_found"})
                    tid = str(uuid.uuid4()); role = b.get("role_id")
                    c.execute("INSERT INTO tasks(id,project_id,title,description,status,priority,role_id,result,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
                        (tid, project, title, b.get("description", ""), "queued", b.get("priority", "normal"), role, "", stamp, stamp))
                    c.execute("INSERT INTO events VALUES(?,?,?,?,?)", (str(uuid.uuid4()), tid, "task.queued", "Task queued for orchestrator dispatch", stamp))
                    audit(c, session["username"], "task.created", "task", tid, {"project_id": project, "role_id": role})
                    return self.send(201, {"id": tid, "status": "queued", "message": "Task stored. Hermes dispatch adapter is not connected yet."})
                if p == "/api/approvals":
                    action = str(b.get("action", "")).strip()
                    description = str(b.get("description", "")).strip()
                    task_id = b.get("task_id") or None
                    if not action or not description:
                        return self.send(400, {"error": "action_and_description_required"})
                    if task_id and not c.execute("SELECT 1 FROM tasks WHERE id=?", (task_id,)).fetchone():
                        return self.send(404, {"error": "task_not_found"})
                    aid = str(uuid.uuid4())
                    c.execute("INSERT INTO approvals(id,task_id,action,description,status,requested_by,created_at) VALUES(?,?,?,?,?,?,?)",
                        (aid, task_id, action, description, "pending", session["username"], stamp))
                    audit(c, session["username"], "approval.requested", "approval", aid, {"action": action, "task_id": task_id})
                    c.execute("INSERT INTO events VALUES(?,?,?,?,?)", (str(uuid.uuid4()), task_id, "approval.requested", "Approval requested: " + action, stamp))
                    return self.send(201, {"id": aid, "status": "pending"})
        except sqlite3.IntegrityError as e:
            return self.send(400, {"error": "invalid_reference", "detail": str(e)})
        self.send(404, {"error": "not_found"})

    def do_PATCH(self):
        p = urlparse(self.path).path
        session = self.require_auth(write=True)
        if not session:
            return
        bits = p.strip("/").split("/")
        try:
            b = self.body()
        except ValueError:
            return self.send(400, {"error": "invalid_json"})
        if len(bits) == 3 and bits[0:2] == ["api", "approvals"]:
            aid = bits[2]
            decision = b.get("status")
            if decision not in ("approved", "rejected"):
                return self.send(400, {"error": "approval_status_must_be_approved_or_rejected"})
            with connect() as c:
                cur = c.execute("UPDATE approvals SET status=?,decided_by=?,decision_note=?,decided_at=? WHERE id=? AND status='pending'",
                    (decision, session["username"], str(b.get("decision_note", "")), now(), aid))
                if not cur.rowcount:
                    return self.send(409, {"error": "approval_not_pending_or_not_found"})
                audit(c, session["username"], "approval." + decision, "approval", aid, {"decision_note": str(b.get("decision_note", ""))})
                c.execute("INSERT INTO events VALUES(?,?,?,?,?)", (str(uuid.uuid4()), None, "approval." + decision, "Approval " + decision + ": " + aid, now()))
            return self.send(200, {"id": aid, "status": decision})
        if len(bits) != 3 or bits[0:2] != ["api", "tasks"]:
            return self.send(404, {"error": "not_found"})
        tid = bits[2]
        status = b.get("status")
        if status not in ("queued", "running", "completed", "failed", "cancelled"):
            return self.send(400, {"error": "invalid_status"})
        with connect() as c:
            cur = c.execute("UPDATE tasks SET status=?,result=?,updated_at=? WHERE id=?",
                (status, b.get("result", ""), now(), tid))
            if not cur.rowcount:
                return self.send(404, {"error": "task_not_found"})
            c.execute("INSERT INTO events VALUES(?,?,?,?,?)", (str(uuid.uuid4()), tid, "task." + status,
                b.get("message", "Task status changed to " + status), now()))
            audit(c, session["username"], "task.status_changed", "task", tid, {"status": status})
        self.send(200, {"id": tid, "status": status})

    def do_DELETE(self):
        return self.send(405, {"error": "method_not_allowed"})


if __name__ == "__main__":
    init()
    print("Control Center API listening on", PORT, "allowed origins:", ",".join(sorted(WEB_ORIGINS)), flush=True)
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
