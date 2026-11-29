#!/usr/bin/env python3
"""Private AI Development Control Center API with single-admin authentication."""
import hashlib
import hmac
import json
import os
import re
import secrets
import shutil
import subprocess
import threading
import time
import uuid
from datetime import datetime, timezone, timedelta
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse
from database import connect as db_connect, columns, IS_POSTGRES, INTEGRITY_ERRORS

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
HERMES_BIN = os.environ.get("CC_HERMES_BIN") or shutil.which("hermes") or "/root/.local/bin/hermes"
HERMES_BOARD = os.environ.get("CC_HERMES_BOARD", "ai-engineering-control-center")
HERMES_PROJECT = os.environ.get("CC_HERMES_PROJECT", "ai-development-control-center")
HERMES_PROFILE = os.environ.get("CC_HERMES_PROFILE", "default")
HERMES_TIMEOUT = 30
LOCK = threading.Lock()
LOGIN_FAILURES = {}
RATE_LIMIT = 5
RATE_WINDOW = 15 * 60

def connect(db_path=None):
    return db_connect(db_path or DB)

def now():
    return datetime.now(timezone.utc).isoformat()

def init():
    with connect(DB) as c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS projects(id TEXT PRIMARY KEY,name TEXT NOT NULL,description TEXT DEFAULT '',status TEXT NOT NULL DEFAULT 'active',created_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS roles(id TEXT PRIMARY KEY,name TEXT NOT NULL,description TEXT NOT NULL,skills TEXT NOT NULL,created_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS tasks(id TEXT PRIMARY KEY,project_id TEXT NOT NULL REFERENCES projects(id),title TEXT NOT NULL,description TEXT DEFAULT '',status TEXT NOT NULL DEFAULT 'queued',priority TEXT NOT NULL DEFAULT 'normal',role_id TEXT REFERENCES roles(id),result TEXT DEFAULT '',created_at TEXT NOT NULL,updated_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS events(id TEXT PRIMARY KEY,task_id TEXT REFERENCES tasks(id),kind TEXT NOT NULL,message TEXT NOT NULL,created_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS admin_users(id TEXT PRIMARY KEY,username TEXT NOT NULL UNIQUE,password_hash TEXT NOT NULL,password_salt TEXT NOT NULL,created_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS sessions(token_hash TEXT PRIMARY KEY,username TEXT NOT NULL,csrf_hash TEXT NOT NULL,created_at DOUBLE PRECISION NOT NULL,expires_at DOUBLE PRECISION NOT NULL,csrf_token TEXT);
        CREATE TABLE IF NOT EXISTS runs(id TEXT PRIMARY KEY,task_id TEXT NOT NULL REFERENCES tasks(id),orchestrator TEXT NOT NULL DEFAULT 'hermes',status TEXT NOT NULL DEFAULT 'pending',role_id TEXT REFERENCES roles(id),model TEXT,started_at TEXT,finished_at TEXT,result TEXT DEFAULT '',error TEXT DEFAULT '',created_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS approvals(id TEXT PRIMARY KEY,task_id TEXT NOT NULL REFERENCES tasks(id),run_id TEXT REFERENCES runs(id),action TEXT NOT NULL,target_ref TEXT NOT NULL,description TEXT NOT NULL,status TEXT NOT NULL DEFAULT 'pending',requested_by TEXT NOT NULL,decided_by TEXT,decision_note TEXT,created_at TEXT NOT NULL,decided_at TEXT);
        CREATE TABLE IF NOT EXISTS audit_events(id TEXT PRIMARY KEY,actor TEXT NOT NULL,action TEXT NOT NULL,entity_type TEXT NOT NULL,entity_id TEXT,details TEXT NOT NULL DEFAULT '{}',created_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS role_skills(role_id TEXT NOT NULL REFERENCES roles(id),skill TEXT NOT NULL,PRIMARY KEY(role_id,skill));
        CREATE TABLE IF NOT EXISTS agent_profiles(profile_id TEXT PRIMARY KEY,role_id TEXT REFERENCES roles(id),model TEXT,enabled INTEGER NOT NULL DEFAULT 1,description TEXT NOT NULL DEFAULT '',capabilities TEXT NOT NULL DEFAULT '[]',created_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS usage_records(id TEXT PRIMARY KEY,task_id TEXT REFERENCES tasks(id),run_id TEXT REFERENCES runs(id),provider TEXT NOT NULL,model TEXT NOT NULL,input_tokens BIGINT,output_tokens BIGINT,cost_usd DOUBLE PRECISION,usage_source TEXT NOT NULL DEFAULT 'reported',recorded_at TEXT NOT NULL,details TEXT NOT NULL DEFAULT '{}');
        CREATE TABLE IF NOT EXISTS webhook_events(id TEXT PRIMARY KEY,source TEXT NOT NULL,event_id TEXT NOT NULL,payload TEXT NOT NULL,created_at TEXT NOT NULL,processed_at TEXT,UNIQUE(source,event_id));
        CREATE TABLE IF NOT EXISTS connector_configs(name TEXT PRIMARY KEY,status TEXT NOT NULL DEFAULT 'not_configured',last_checked TEXT,detail TEXT NOT NULL DEFAULT '',updated_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS outbox(id TEXT PRIMARY KEY,event_type TEXT NOT NULL,payload TEXT NOT NULL,status TEXT NOT NULL DEFAULT 'pending',attempts INTEGER NOT NULL DEFAULT 0,next_attempt_at TEXT,created_at TEXT NOT NULL,sent_at TEXT,last_error TEXT);
        """)
        approval_columns = columns(c, "approvals")
        if "target_ref" not in approval_columns:
            c.execute("ALTER TABLE approvals ADD COLUMN target_ref TEXT NOT NULL DEFAULT ''")
        for col in ("consumed_at", "consumed_by"):
            if col not in approval_columns:
                c.execute("ALTER TABLE approvals ADD COLUMN "+col+" TEXT")
        task_columns = columns(c, "tasks")
        if "hermes_task_id" not in task_columns:
            c.execute("ALTER TABLE tasks ADD COLUMN hermes_task_id TEXT")
        run_columns = columns(c, "runs")
        if "external_id" not in run_columns:
            c.execute("ALTER TABLE runs ADD COLUMN external_id TEXT")
        c.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_runs_active_task ON runs(task_id) WHERE status IN ('pending','dispatching','queued','running')")
        session_columns = columns(c, "sessions")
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
    if not admin_exists() and not os.environ.get("CC_SETUP_TOKEN"):
        token_file = DB.parent / "setup-token"
        if not token_file.exists():
            token = secrets.token_urlsafe(32)
            try:
                fd = os.open(token_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                with os.fdopen(fd, "w") as f:
                    f.write(token)
            except FileExistsError:
                pass
        try:
            token_file.chmod(0o600)
        except OSError:
            pass

def password_hash(password, salt):
    return hashlib.pbkdf2_hmac("sha256", password.encode(), salt, PBKDF2_ITERATIONS).hex()

def audit(c, actor, action, entity_type, entity_id=None, details=None):
    c.execute("INSERT INTO audit_events VALUES(?,?,?,?,?,?,?)", (
        str(uuid.uuid4()), actor, action, entity_type, entity_id,
        json.dumps(details or {}, ensure_ascii=False), now()
    ))

def hermes_cli(args, timeout=HERMES_TIMEOUT):
    env = os.environ.copy()
    env.setdefault("HOME", "/root")
    proc = subprocess.run(
        [HERMES_BIN, *args], cwd=str(ROOT), env=env,
        capture_output=True, text=True, timeout=timeout, check=False
    )
    if proc.returncode != 0:
        raise RuntimeError((proc.stderr or proc.stdout or "Hermes command failed")[-3000:])
    return proc.stdout

def parse_json_output(raw):
    raw = raw.strip()
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        start = raw.find("{")
        end = raw.rfind("}")
        if start >= 0 and end > start:
            return json.loads(raw[start:end+1])
        raise ValueError("Hermes returned invalid JSON")

def hermes_status_to_local(status):
    return {
        "todo": "queued", "ready": "queued", "scheduled": "queued",
        "running": "running", "review": "review", "done": "completed",
        "blocked": "blocked", "archived": "cancelled"
    }.get(status)

def admin_exists():
    with connect(DB) as c:
        return c.execute("SELECT 1 FROM admin_users LIMIT 1").fetchone() is not None

def create_session(username):
    token = secrets.token_urlsafe(40)
    csrf = secrets.token_urlsafe(32)
    created = time.time()
    with connect(DB) as c:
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
            data = json.loads(self.rfile.read(n) or b"{}")
            if not isinstance(data, dict):
                raise ValueError("json_object_required")
            return data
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
        with connect(DB) as c:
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
            ("Access-Control-Allow-Headers", "Content-Type, X-CSRF-Token, X-Setup-Token"),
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
        with connect(DB) as c:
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
            if p == "/api/integrations/hermes/status":
                return self.send(200, {"configured": Path(HERMES_BIN).exists() or shutil.which(HERMES_BIN) is not None,
                    "board": HERMES_BOARD, "project": HERMES_PROJECT, "profile": HERMES_PROFILE})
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
                expected_setup = os.environ.get("CC_SETUP_TOKEN", "")
                token_file = DB.parent / "setup-token"
                if not expected_setup and token_file.exists():
                    expected_setup = token_file.read_text().strip()
                supplied_setup = self.headers.get("X-Setup-Token", "")
                if not expected_setup or not supplied_setup or not hmac.compare_digest(expected_setup, supplied_setup):
                    return self.send(403, {"error": "setup_token_invalid"})
                if len(password) < 12 or len(password) > 256:
                    return self.send(400, {"error": "password_must_be_12_to_256_characters"})
                salt = secrets.token_bytes(16)
                with connect(DB) as c:
                    c.execute("BEGIN IMMEDIATE")
                    if c.execute("SELECT 1 FROM admin_users LIMIT 1").fetchone():
                        c.commit()
                        return self.send(409, {"error": "admin_already_configured"})
                    c.execute("INSERT INTO admin_users VALUES(?,?,?,?,?)", (
                        str(uuid.uuid4()), username, password_hash(password, salt),
                        salt.hex(), now()
                    ))
                    c.commit()
                if not os.environ.get("CC_SETUP_TOKEN"):
                    try:
                        (DB.parent / "setup-token").unlink()
                    except FileNotFoundError:
                        pass
                token, csrf = create_session(username)
                return self.send(201, {"authenticated": True, "username": username, "csrf_token": csrf},
                    [self.session_cookie(token)])
            ip = self.client_address[0]
            if self.rate_limited(ip):
                return self.send(429, {"error": "too_many_attempts_try_later"},
                    [("Retry-After", str(RATE_WINDOW))])
            with connect(DB) as c:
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
            with connect(DB) as c:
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
        if p == "/api/integrations/hermes/sync":
            try:
                raw = hermes_cli(["kanban", "--board", HERMES_BOARD, "list", "--json"])
                cards = parse_json_output(raw)
                changed = 0
                with connect(DB) as c:
                    for card in cards if isinstance(cards, list) else []:
                        external_id = card.get("id")
                        local = hermes_status_to_local(card.get("status"))
                        if not external_id or not local:
                            continue
                        row = c.execute("SELECT id,status FROM tasks WHERE hermes_task_id=?", (external_id,)).fetchone()
                        if not row:
                            continue
                        stamp_sync = now()
                        if row["status"] != local:
                            c.execute("UPDATE tasks SET status=?,updated_at=? WHERE id=?", (local, stamp_sync, row["id"]))
                            c.execute("INSERT INTO events VALUES(?,?,?,?,?)", (str(uuid.uuid4()), row["id"],
                                "task."+local, "Hermes status synchronized: "+str(card.get("status")), stamp_sync))
                            audit(c, "hermes", "task.status_synced", "task", row["id"], {"hermes_task_id": external_id, "status": card.get("status")})
                            changed += 1
                        terminal = card.get("status") in ("done", "blocked", "archived")
                        c.execute("UPDATE runs SET status=?,finished_at=CASE WHEN ? THEN COALESCE(finished_at,?) ELSE finished_at END WHERE task_id=? AND external_id=?",
                            (card.get("status"), bool(terminal), stamp_sync, row["id"], external_id))
                return self.send(200, {"ok": True, "cards_seen": len(cards) if isinstance(cards,list) else 0, "tasks_updated": changed})
            except (RuntimeError, ValueError, subprocess.TimeoutExpired) as e:
                return self.send(502, {"error": "hermes_sync_failed", "detail": str(e)[:1000]})
        try:
            dispatch_bits = p.strip("/").split("/")
            if len(dispatch_bits) == 4 and dispatch_bits[:2] == ["api", "tasks"] and dispatch_bits[3] == "dispatch":
                task_id = dispatch_bits[2]
                with connect(DB) as c:
                    task = c.execute("SELECT t.*,p.name project_name,r.name role_name,r.description role_description FROM tasks t JOIN projects p ON p.id=t.project_id LEFT JOIN roles r ON r.id=t.role_id WHERE t.id=?", (task_id,)).fetchone()
                    if not task:
                        return self.send(404, {"error": "task_not_found"})
                    if task["hermes_task_id"]:
                        return self.send(200, {"id": task_id, "status": "already_dispatched", "hermes_task_id": task["hermes_task_id"]})
                    active = c.execute("SELECT id,status,created_at FROM runs WHERE task_id=? AND status IN ('pending','dispatching','queued','running') ORDER BY created_at DESC LIMIT 1", (task_id,)).fetchone()
                    if active:
                        stale = False
                        if active["status"] == "pending":
                            try:
                                created_at = datetime.fromisoformat(active["created_at"])
                                stale = created_at < datetime.now(timezone.utc) - timedelta(seconds=120)
                            except (TypeError, ValueError):
                                stale = False
                        if not stale:
                            return self.send(409, {"error": "dispatch_already_in_progress"})
                        c.execute("UPDATE runs SET status='failed',error=?,finished_at=? WHERE id=?",
                            ("Recovered stale pending dispatch; retry uses the same Hermes idempotency key.",stamp,active["id"]))
                        audit(c, session["username"], "task.dispatch_recovered", "task", task_id, {"stale_run_id": active["id"]})
                    run_id = str(uuid.uuid4())
                    c.execute("INSERT INTO runs(id,task_id,orchestrator,status,role_id,created_at) VALUES(?,?,?,?,?,?)",
                        (run_id, task_id, "hermes-kanban", "pending", task["role_id"], stamp))
                priority = {"urgent":100,"high":80,"normal":50,"low":20}.get(task["priority"],50)
                role_context = ("Requested specialist role: "+task["role_name"]+" — "+task["role_description"]+"\n") if task["role_name"] else "Requested specialist role: choose based on task requirements.\n"
                body_text = ("Control Center task ID: "+task_id+"\nProject: "+task["project_name"]+"\n"+role_context+
                    "Priority: "+task["priority"]+"\n\nTask description:\n"+(task["description"] or "")+
                    "\n\nExecution policy: work only in the assigned isolated worktree. Do not merge, publish, deploy, spend money, delete data, or change production. Request human approval for any such action.\n")
                try:
                    raw = hermes_cli(["kanban","--board",HERMES_BOARD,"create",task["title"],"--body",body_text,
                        "--assignee",HERMES_PROFILE,"--workspace","worktree","--project",HERMES_PROJECT,
                        "--priority",str(priority),"--idempotency-key","control-center-"+task_id,
                        "--max-runtime","30m","--json"])
                    card = parse_json_output(raw)
                    external_id = card.get("id")
                    if not external_id:
                        raise ValueError("Hermes response did not include a task id")
                    with connect(DB) as c:
                        c.execute("UPDATE tasks SET hermes_task_id=?,updated_at=? WHERE id=?", (external_id,now(),task_id))
                        c.execute("UPDATE runs SET status=?,external_id=?,result=? WHERE id=?",
                            (card.get("status","queued"),external_id,json.dumps(card),run_id))
                        c.execute("INSERT INTO events VALUES(?,?,?,?,?)", (str(uuid.uuid4()),task_id,"task.dispatched","Dispatched to Hermes Kanban: "+external_id,now()))
                        audit(c,session["username"],"task.dispatched","task",task_id,{"hermes_task_id":external_id,"run_id":run_id})
                        c.commit()
                    return self.send(202, {"id":task_id,"run_id":run_id,"status":card.get("status","queued"),"hermes_task_id":external_id})
                except (RuntimeError,ValueError,subprocess.TimeoutExpired) as e:
                    with connect(DB) as c:
                        c.execute("UPDATE runs SET status='failed',error=?,finished_at=? WHERE id=?", (str(e)[:3000],now(),run_id))
                        audit(c,session["username"],"task.dispatch_failed","task",task_id,{"error":str(e)[:1000]})
                        c.commit()
                    return self.send(502, {"error":"hermes_dispatch_failed","detail":str(e)[:1000]})
            with connect(DB) as c:
                if p == "/api/projects":
                    name_value = b.get("name")
                    description = b.get("description", "")
                    if not isinstance(name_value, str) or not isinstance(description, str):
                        return self.send(400, {"error": "name_and_description_must_be_strings"})
                    name = name_value.strip()
                    if not name or len(name) > 160 or len(description) > 10000:
                        return self.send(400, {"error": "name_required_or_field_too_long"})
                    pid = str(uuid.uuid4())
                    c.execute("INSERT INTO projects VALUES(?,?,?,?,?)", (pid, name, b.get("description", ""), "active", stamp))
                    c.execute("INSERT INTO events VALUES(?,?,?,?,?)", (str(uuid.uuid4()), None, "project.created", "Project created: " + name, stamp))
                    audit(c, session["username"], "project.created", "project", pid, {"name": name})
                    c.commit()
                    return self.send(201, {"id": pid, "name": name, "status": "active"})
                if p == "/api/tasks":
                    title_value = b.get("title"); project = b.get("project_id")
                    description = b.get("description", "")
                    priority_value = b.get("priority", "normal")
                    role = b.get("role_id")
                    if not isinstance(title_value, str) or not isinstance(project, str) or not isinstance(description, str):
                        return self.send(400, {"error": "title_project_and_description_types_invalid"})
                    title = title_value.strip()
                    if not title or len(title) > 240 or len(description) > 20000:
                        return self.send(400, {"error": "title_required_or_field_too_long"})
                    if priority_value not in ("low", "normal", "high", "urgent"):
                        return self.send(400, {"error": "invalid_priority"})
                    if role is not None and not isinstance(role, str):
                        return self.send(400, {"error": "invalid_role_id"})
                    if not c.execute("SELECT 1 FROM projects WHERE id=?", (project,)).fetchone():
                        return self.send(404, {"error": "project_not_found"})
                    tid = str(uuid.uuid4())
                    c.execute("INSERT INTO tasks(id,project_id,title,description,status,priority,role_id,result,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
                        (tid, project, title, description, "queued", priority_value, role, "", stamp, stamp))
                    c.execute("INSERT INTO events VALUES(?,?,?,?,?)", (str(uuid.uuid4()), tid, "task.queued", "Task queued for orchestrator dispatch", stamp))
                    audit(c, session["username"], "task.created", "task", tid, {"project_id": project, "role_id": role})
                    c.commit()
                    return self.send(201, {"id": tid, "status": "queued", "message": "Task stored locally. Use the dispatch action to send it to Hermes."})
                if p == "/api/approvals":
                    action = b.get("action")
                    description = b.get("description")
                    target_ref = b.get("target_ref")
                    task_id = b.get("task_id")
                    run_id = b.get("run_id") or None
                    allowed_actions = ("merge", "publish", "deploy", "spend", "delete", "production_change")
                    if action not in allowed_actions or not isinstance(description, str) or not description.strip() or not isinstance(target_ref, str) or not target_ref.strip() or not isinstance(task_id, str):
                        return self.send(400, {"error": "task_action_target_and_description_required"})
                    if len(description) > 10000 or len(target_ref) > 500:
                        return self.send(400, {"error": "approval_field_too_long"})
                    if not c.execute("SELECT 1 FROM tasks WHERE id=?", (task_id,)).fetchone():
                        return self.send(404, {"error": "task_not_found"})
                    if run_id and not c.execute("SELECT 1 FROM runs WHERE id=? AND task_id=?", (run_id, task_id)).fetchone():
                        return self.send(400, {"error": "run_does_not_belong_to_task"})
                    aid = str(uuid.uuid4())
                    c.execute("INSERT INTO approvals(id,task_id,run_id,action,target_ref,description,status,requested_by,created_at) VALUES(?,?,?,?,?,?,?,?,?)",
                        (aid, task_id, run_id, action, target_ref.strip(), description.strip(), "pending", session["username"], stamp))
                    audit(c, session["username"], "approval.requested", "approval", aid, {"action": action, "task_id": task_id, "run_id": run_id, "target_ref": target_ref.strip()})
                    c.execute("INSERT INTO events VALUES(?,?,?,?,?)", (str(uuid.uuid4()), task_id, "approval.requested", "Approval requested: " + action, stamp))
                    c.commit()
                    return self.send(201, {"id": aid, "status": "pending"})
        except INTEGRITY_ERRORS as e:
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
            with connect(DB) as c:
                cur = c.execute("UPDATE approvals SET status=?,decided_by=?,decision_note=?,decided_at=? WHERE id=? AND status='pending'",
                    (decision, session["username"], str(b.get("decision_note", "")), now(), aid))
                if not cur.rowcount:
                    return self.send(409, {"error": "approval_not_pending_or_not_found"})
                audit(c, session["username"], "approval." + decision, "approval", aid, {"decision_note": str(b.get("decision_note", ""))})
                c.execute("INSERT INTO events VALUES(?,?,?,?,?)", (str(uuid.uuid4()), None, "approval." + decision, "Approval " + decision + ": " + aid, now()))
                c.commit()
            return self.send(200, {"id": aid, "status": decision})
        if len(bits) != 3 or bits[0:2] != ["api", "tasks"]:
            return self.send(404, {"error": "not_found"})
        tid = bits[2]
        status = b.get("status")
        if status not in ("queued", "running", "review", "blocked", "completed", "failed", "cancelled"):
            return self.send(400, {"error": "invalid_status"})
        transitions = {
            "queued": {"running", "blocked", "failed", "cancelled"},
            "running": {"review", "completed", "blocked", "failed", "cancelled"},
            "review": {"running", "completed", "failed", "cancelled"},
            "blocked": {"queued", "cancelled"},
            "failed": {"queued", "cancelled"},
            "completed": set(),
            "cancelled": set(),
        }
        with connect(DB) as c:
            current = c.execute("SELECT status,result FROM tasks WHERE id=?", (tid,)).fetchone()
            if not current:
                return self.send(404, {"error": "task_not_found"})
            if status != current["status"] and status not in transitions.get(current["status"], set()):
                return self.send(409, {"error": "invalid_task_transition", "from": current["status"], "to": status})
            if status in ("running", "review", "completed"):
                acknowledged = c.execute("SELECT 1 FROM runs WHERE task_id=? AND external_id IS NOT NULL LIMIT 1", (tid,)).fetchone()
                if not acknowledged:
                    return self.send(409, {"error": "hermes_acknowledgement_required"})
            result_value = b.get("result")
            if result_value is not None and not isinstance(result_value, str):
                return self.send(400, {"error": "result_must_be_a_string"})
            cur = c.execute("UPDATE tasks SET status=?,result=COALESCE(?,result),updated_at=? WHERE id=?",
                (status, result_value, now(), tid))
            c.execute("INSERT INTO events VALUES(?,?,?,?,?)", (str(uuid.uuid4()), tid, "task." + status,
                b.get("message", "Task status changed to " + status), now()))
            audit(c, session["username"], "task.status_changed", "task", tid, {"status": status})
            c.commit()
        self.send(200, {"id": tid, "status": status})

    def do_DELETE(self):
        return self.send(405, {"error": "method_not_allowed"})


if __name__ == "__main__":
    init()
    print("Control Center API listening on", PORT, "allowed origins:", ",".join(sorted(WEB_ORIGINS)), flush=True)
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
