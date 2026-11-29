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
import sqlite3
import threading
import time
import uuid
import urllib.request
import urllib.error
from datetime import datetime, timezone, timedelta
from decimal import Decimal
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

def json_default(value):
    """Serialize PostgreSQL aggregate numerics without losing integer token counts."""
    if isinstance(value, Decimal):
        if value == value.to_integral_value():
            return int(value)
        return float(value)
    raise TypeError(f"Object of type {type(value).__name__} is not JSON serializable")

def now():
    return datetime.now(timezone.utc).isoformat()

def safe_slug(value):
    value = re.sub(r"[^A-Za-z0-9._-]+", "-", str(value)).strip("-._")
    return (value[:72] or "item")

def github_repo_slug():
    proc = subprocess.run(["git","-C",str(ROOT),"remote","get-url","origin"],capture_output=True,text=True,timeout=5)
    if proc.returncode:
        raise RuntimeError("GitHub origin remote is not configured")
    match = re.search(r"github\.com[:/]([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+?)(?:\.git)?$",proc.stdout.strip())
    if not match:
        raise RuntimeError("Origin is not a supported GitHub repository URL")
    return match.group(1)

def approval_matches(conn, approval_id, task_id, run_id, action, target_ref):
    row = conn.execute("SELECT status,task_id,run_id,action,target_ref,consumed_at FROM approvals WHERE id=?",(approval_id,)).fetchone()
    return bool(row and row["status"]=="approved" and row["consumed_at"] is None and
        row["task_id"]==task_id and row["run_id"]==run_id and row["action"]==action and row["target_ref"]==target_ref)

def consume_approval_row(conn, approval_id, task_id, run_id, action, target_ref, actor, stamp):
    cur = conn.execute("UPDATE approvals SET consumed_at=?,consumed_by=? WHERE id=? AND task_id=? AND action=? AND target_ref=? AND status='approved' AND consumed_at IS NULL AND ((run_id=?) OR (run_id IS NULL AND ? IS NULL))",
        (stamp,actor,approval_id,task_id,action,target_ref,run_id,run_id))
    return cur.rowcount

def obsidian_note_path(kind, identifier, title):
    vault = Path(os.environ.get("CC_OBSIDIAN_VAULT", "/opt/obsidian-vault")).expanduser().resolve()
    folder = safe_slug(os.environ.get("CC_OBSIDIAN_FOLDER", "AI-Development-Control-Center"))
    target_dir = (vault / folder).resolve()
    if target_dir == vault or vault not in target_dir.parents:
        raise ValueError("invalid_obsidian_folder")
    target_dir.mkdir(parents=True, exist_ok=True)
    filename = f"{safe_slug(title)}-{identifier[:8]}.md"
    target = (target_dir / filename).resolve()
    if target_dir not in target.parents:
        raise ValueError("invalid_obsidian_path")
    return target

def write_obsidian_note(kind, identifier, title, content):
    target = obsidian_note_path(kind, identifier, title)
    temp = target.with_suffix(target.suffix + ".tmp")
    temp.write_text(content, encoding="utf-8")
    os.replace(temp, target)
    return str(target)

def enqueue_outbox(conn, event_type, payload):
    event_id = str(uuid.uuid4())
    event = {"source":"control-center","event":event_type,"event_id":event_id,"occurred_at":now(),"data":payload}
    conn.execute("INSERT INTO outbox(id,event_type,payload,status,attempts,created_at) VALUES(?,?,?,'pending',0,?)",
        (event_id,event_type,json.dumps(event,ensure_ascii=False),now()))
    return event_id

def deliver_outbox_batch(limit=20):
    webhook = os.environ.get("CC_N8N_WEBHOOK_URL", "")
    if not webhook:
        return {"sent":0,"pending":0,"configured":False}
    sent = 0
    with connect(DB) as c:
        rows = c.execute("SELECT id,payload,attempts FROM outbox WHERE status='pending' AND (next_attempt_at IS NULL OR next_attempt_at<=?) ORDER BY created_at LIMIT ?",(now(),limit)).fetchall()
    for row in rows:
        try:
            request = urllib.request.Request(webhook,data=row["payload"].encode(),headers={"Content-Type":"application/json","X-Event-ID":row["id"]},method="POST")
            with urllib.request.urlopen(request,timeout=8) as response:
                if not 200 <= response.status < 300:
                    raise RuntimeError("n8n returned HTTP "+str(response.status))
            with connect(DB) as c:
                c.execute("UPDATE outbox SET status='sent',sent_at=?,last_error=NULL WHERE id=? AND status='pending'",(now(),row["id"]))
                c.commit()
            sent += 1
        except Exception as e:
            attempts = row["attempts"] + 1
            delay = min(3600, 15 * (2 ** min(attempts,8)))
            next_at = (datetime.now(timezone.utc) + timedelta(seconds=delay)).isoformat()
            with connect(DB) as c:
                c.execute("UPDATE outbox SET attempts=?,next_attempt_at=?,last_error=? WHERE id=? AND status='pending'",
                    (attempts,next_at,str(e)[:1000],row["id"]))
                c.commit()
    with connect(DB) as c:
        pending = c.execute("SELECT count(*) FROM outbox WHERE status='pending'").fetchone()[0]
    return {"sent":sent,"pending":pending,"configured":True}

def outbox_worker():
    while True:
        try:
            deliver_outbox_batch()
        except Exception:
            pass
        threading.Event().wait(5)

def sync_hermes_board():
    raw = hermes_cli(["kanban","--board",HERMES_BOARD,"list","--json"])
    cards = parse_json_output(raw)
    changed = 0
    with connect(DB) as c:
        for card in cards if isinstance(cards,list) else []:
            external_id = card.get("id")
            local = hermes_status_to_local(card.get("status"))
            if not external_id or not local:
                continue
            row = c.execute("SELECT id,status FROM tasks WHERE hermes_task_id=?", (external_id,)).fetchone()
            if not row:
                continue
            stamp_sync = now()
            if row["status"] != local:
                c.execute("UPDATE tasks SET status=?,updated_at=? WHERE id=?", (local,stamp_sync,row["id"]))
                c.execute("INSERT INTO events VALUES(?,?,?,?,?)", (str(uuid.uuid4()),row["id"],
                    "task."+local,"Hermes status synchronized: "+str(card.get("status")),stamp_sync))
                audit(c,"hermes","task.status_synced","task",row["id"],{"hermes_task_id":external_id,"status":card.get("status")})
                enqueue_outbox(c,"task.status_synced",{"task_id":row["id"],"hermes_task_id":external_id,"status":card.get("status")})
                changed += 1
            terminal = card.get("status") in ("done","blocked","archived")
            c.execute("UPDATE runs SET status=?,finished_at=CASE WHEN ? THEN COALESCE(finished_at,?) ELSE finished_at END WHERE task_id=? AND external_id=?",
                (card.get("status"),bool(terminal),stamp_sync,row["id"],external_id))
        c.commit()
    return {"ok":True,"cards_seen":len(cards) if isinstance(cards,list) else 0,"tasks_updated":changed}

def hermes_sync_worker():
    interval = max(10,int(os.environ.get("CC_HERMES_SYNC_INTERVAL","20")))
    while True:
        try:
            with connect(DB) as c:
                pending = c.execute("SELECT count(*) FROM tasks WHERE hermes_task_id IS NOT NULL").fetchone()[0]
            if pending:
                sync_hermes_board()
        except Exception:
            pass
        threading.Event().wait(interval)

def sync_hermes_usage():
    state_path = Path(os.environ.get("CC_HERMES_STATE_DB","/root/.hermes/state.db"))
    if not state_path.is_file():
        return {"synced":0,"matched_tasks":0,"available":False}
    src = sqlite3.connect("file:"+str(state_path)+"?mode=ro",uri=True,timeout=5)
    src.row_factory = sqlite3.Row
    try:
        tables = {r[0] for r in src.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if not {"session_model_usage","sessions"}.issubset(tables):
            return {"synced":0,"matched_tasks":0,"available":False}
        worktree_prefix = str(ROOT / ".worktrees") + "/%"
        rows = src.execute("""SELECT u.session_id,u.model,u.billing_provider,u.task,u.input_tokens,u.output_tokens,
            u.estimated_cost_usd,u.actual_cost_usd,u.cost_status,u.cost_source,u.last_seen,
            s.profile_name,s.cwd FROM session_model_usage u
            JOIN sessions s ON s.id=u.session_id
            WHERE s.source='kanban' AND s.cwd LIKE ?""",(worktree_prefix,)).fetchall()
    finally:
        src.close()
    synced = 0
    matched = 0
    with connect(DB) as dst:
        for row in rows:
            cwd = row["cwd"] or ""
            hermes_task_id = Path(cwd).name
            task = dst.execute("SELECT id FROM tasks WHERE hermes_task_id=?",(hermes_task_id,)).fetchone()
            task_id = task["id"] if task else None
            run = dst.execute("SELECT id FROM runs WHERE external_id=?",(hermes_task_id,)).fetchone()
            run_id = run["id"] if run else None
            if task_id:
                matched += 1
            provider = row["billing_provider"] or "unknown"
            model = row["model"] or "unknown"
            identity = "|".join((row["session_id"],model,provider,row["task"] or ""))
            external_ref = "hermes:"+hashlib.sha256(identity.encode()).hexdigest()
            cost = row["actual_cost_usd"]
            if cost is None and row["cost_status"] in ("estimated","provider_reported","known"):
                cost = row["estimated_cost_usd"]
            details = {"session_id":row["session_id"],"profile":row["profile_name"],"task_type":row["task"],
                "cost_status":row["cost_status"],"cost_source":row["cost_source"],"worktree":cwd}
            recorded = datetime.fromtimestamp(row["last_seen"],timezone.utc).isoformat() if row["last_seen"] else now()
            dst.execute("""INSERT INTO usage_records(id,task_id,run_id,provider,model,input_tokens,output_tokens,cost_usd,usage_source,recorded_at,details,external_ref)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(external_ref) DO UPDATE SET task_id=excluded.task_id,run_id=excluded.run_id,
                input_tokens=excluded.input_tokens,output_tokens=excluded.output_tokens,cost_usd=excluded.cost_usd,
                recorded_at=excluded.recorded_at,details=excluded.details""",
                (str(uuid.uuid4()),task_id,run_id,provider,model,row["input_tokens"],row["output_tokens"],cost,
                 "hermes_state",recorded,json.dumps(details),external_ref))
            synced += 1
        dst.commit()
    return {"synced":synced,"matched_tasks":matched,"available":True}

def hermes_usage_worker():
    interval = max(30,int(os.environ.get("CC_HERMES_USAGE_SYNC_INTERVAL","60")))
    while True:
        try:
            sync_hermes_usage()
        except Exception:
            pass
        threading.Event().wait(interval)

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
        CREATE TABLE IF NOT EXISTS usage_records(id TEXT PRIMARY KEY,task_id TEXT REFERENCES tasks(id),run_id TEXT REFERENCES runs(id),provider TEXT NOT NULL,model TEXT NOT NULL,input_tokens BIGINT,output_tokens BIGINT,cost_usd DOUBLE PRECISION,usage_source TEXT NOT NULL DEFAULT 'reported',recorded_at TEXT NOT NULL,details TEXT NOT NULL DEFAULT '{}',external_ref TEXT);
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
        usage_columns = columns(c, "usage_records")
        if "external_ref" not in usage_columns:
            c.execute("ALTER TABLE usage_records ADD COLUMN external_ref TEXT")
        c.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_usage_external_ref ON usage_records(external_ref)")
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
        raw = b"" if status == 204 else json.dumps(obj, default=json_default).encode()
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
            if p == "/api/integrations/status":
                vault = Path(os.environ.get("CC_OBSIDIAN_VAULT", "/opt/obsidian-vault"))
                webhook = os.environ.get("CC_N8N_WEBHOOK_URL", "")
                remote = subprocess.run(["git", "-C", str(ROOT), "remote", "get-url", "origin"], capture_output=True, text=True, timeout=3)
                return self.send(200, {
                    "database": {"configured": IS_POSTGRES, "engine": "postgresql" if IS_POSTGRES else "sqlite"},
                    "hermes": {"configured": Path(HERMES_BIN).exists() or shutil.which(HERMES_BIN) is not None, "board": HERMES_BOARD, "project": HERMES_PROJECT, "profile": HERMES_PROFILE},
                    "github": {"configured": remote.returncode == 0, "remote": remote.stdout.strip() if remote.returncode == 0 else ""},
                    "n8n": {"configured": bool(webhook), "base_url": os.environ.get("CC_N8N_BASE_URL", ""), "webhook_configured": bool(webhook)},
                    "obsidian": {"configured": vault.is_dir(), "vault": str(vault), "folder": os.environ.get("CC_OBSIDIAN_FOLDER", "AI-Development-Control-Center")}
                })
            if p == "/api/agents/profiles":
                return self.send(200, [dict(x) for x in c.execute("SELECT * FROM agent_profiles ORDER BY profile_id")])
            if p == "/api/usage/summary":
                totals = c.execute("SELECT COALESCE(SUM(input_tokens),0) input_tokens,COALESCE(SUM(output_tokens),0) output_tokens,COALESCE(SUM(cost_usd),0) cost_usd,COUNT(*) records FROM usage_records").fetchone()
                by_model = [dict(x) for x in c.execute("SELECT provider,model,COALESCE(SUM(input_tokens),0) input_tokens,COALESCE(SUM(output_tokens),0) output_tokens,COALESCE(SUM(cost_usd),0) cost_usd,COUNT(*) records FROM usage_records GROUP BY provider,model ORDER BY cost_usd DESC")]
                return self.send(200, {"totals": dict(totals), "by_model": by_model})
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
        if p == "/api/integrations/github/pr":
            task_id=b.get("task_id"); run_id=b.get("run_id") or None; approval_id=b.get("approval_id")
            head=b.get("head"); base=b.get("base","main"); title=b.get("title"); body_text=b.get("body","")
            if not all(isinstance(x,str) and x.strip() for x in (task_id,approval_id,head,base,title)) or not isinstance(body_text,str):
                return self.send(400,{"error":"task_approval_head_base_title_required"})
            if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._/-]{0,199}",head) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._/-]{0,199}",base):
                return self.send(400,{"error":"invalid_branch_name"})
            if len(title)>240 or len(body_text)>20000:
                return self.send(400,{"error":"pull_request_text_too_long"})
            try:
                repo=github_repo_slug()
                target=f"{repo}:{head}->{base}"
                with LOCK:
                    with connect(DB) as c:
                        if not c.execute("SELECT 1 FROM tasks WHERE id=?",(task_id,)).fetchone():
                            return self.send(404,{"error":"task_not_found"})
                        if run_id and not c.execute("SELECT 1 FROM runs WHERE id=? AND task_id=?",(run_id,task_id)).fetchone():
                            return self.send(400,{"error":"run_task_mismatch"})
                        if not approval_matches(c,approval_id,task_id,run_id,"publish",target):
                            return self.send(409,{"error":"matching_approved_publish_record_required","expected_target":target})
                    gh=shutil.which("gh") or "/usr/bin/gh"
                    proc=subprocess.run([gh,"pr","create","--repo",repo,"--head",head,"--base",base,"--title",title,"--body",body_text],
                        cwd=str(ROOT),capture_output=True,text=True,timeout=60,check=False)
                    if proc.returncode:
                        return self.send(502,{"error":"github_pr_create_failed","detail":(proc.stderr or proc.stdout)[-1500:]})
                    url_match=re.search(r"https://github\.com/[^\s]+/pull/\d+",proc.stdout)
                    pr_url=url_match.group(0) if url_match else proc.stdout.strip().splitlines()[-1]
                    stamp_pr=now()
                    with connect(DB) as c:
                        if not consume_approval_row(c,approval_id,task_id,run_id,"publish",target,session["username"],stamp_pr):
                            return self.send(409,{"error":"publish_approval_consumption_failed","pr_url":pr_url})
                        note="GitHub PR: "+pr_url
                        c.execute("UPDATE tasks SET result=CASE WHEN COALESCE(result,'')='' THEN ? ELSE result || ? END,updated_at=? WHERE id=?",
                            (note,"\n\n"+note,stamp_pr,task_id))
                        audit(c,session["username"],"github.pull_request_created","task",task_id,{"repo":repo,"head":head,"base":base,"url":pr_url,"approval_id":approval_id})
                        enqueue_outbox(c,"github.pull_request_created",{"task_id":task_id,"repo":repo,"head":head,"base":base,"url":pr_url})
                        c.commit()
                return self.send(201,{"ok":True,"url":pr_url,"repo":repo,"head":head,"base":base,"approval_consumed":True})
            except (RuntimeError,subprocess.TimeoutExpired) as e:
                return self.send(502,{"error":"github_integration_failed","detail":str(e)[:1000]})
        if p == "/api/integrations/github/merge":
            task_id=b.get("task_id"); run_id=b.get("run_id") or None; approval_id=b.get("approval_id")
            number=b.get("pr_number")
            if not isinstance(task_id,str) or not isinstance(approval_id,str) or not isinstance(number,int) or number<1:
                return self.send(400,{"error":"task_approval_and_positive_pr_number_required"})
            try:
                repo=github_repo_slug(); target=f"{repo}#{number}"
                with LOCK:
                    with connect(DB) as c:
                        if not c.execute("SELECT 1 FROM tasks WHERE id=?",(task_id,)).fetchone():
                            return self.send(404,{"error":"task_not_found"})
                        if run_id and not c.execute("SELECT 1 FROM runs WHERE id=? AND task_id=?",(run_id,task_id)).fetchone():
                            return self.send(400,{"error":"run_task_mismatch"})
                        if not approval_matches(c,approval_id,task_id,run_id,"merge",target):
                            return self.send(409,{"error":"matching_approved_merge_record_required","expected_target":target})
                    gh=shutil.which("gh") or "/usr/bin/gh"
                    view=subprocess.run([gh,"pr","view",str(number),"--repo",repo,"--json","state,url"],cwd=str(ROOT),capture_output=True,text=True,timeout=30,check=False)
                    if view.returncode:
                        return self.send(502,{"error":"github_pr_lookup_failed","detail":(view.stderr or view.stdout)[-1000:]})
                    pr_data=json.loads(view.stdout)
                    if pr_data.get("state")!="OPEN":
                        return self.send(409,{"error":"pull_request_not_open","state":pr_data.get("state")})
                    merge=subprocess.run([gh,"pr","merge",str(number),"--repo",repo,"--squash","--delete-branch"],
                        cwd=str(ROOT),capture_output=True,text=True,timeout=60,check=False)
                    if merge.returncode:
                        return self.send(502,{"error":"github_pr_merge_failed","detail":(merge.stderr or merge.stdout)[-1500:]})
                    stamp_merge=now()
                    with connect(DB) as c:
                        if not consume_approval_row(c,approval_id,task_id,run_id,"merge",target,session["username"],stamp_merge):
                            return self.send(409,{"error":"merge_approval_consumption_failed","pr_url":pr_data.get("url")})
                        note="Merged GitHub PR: "+str(pr_data.get("url",""))
                        c.execute("UPDATE tasks SET result=CASE WHEN COALESCE(result,'')='' THEN ? ELSE result || ? END,updated_at=? WHERE id=?",
                            (note,"\n\n"+note,stamp_merge,task_id))
                        audit(c,session["username"],"github.pull_request_merged","task",task_id,{"repo":repo,"pr_number":number,"url":pr_data.get("url"),"approval_id":approval_id})
                        enqueue_outbox(c,"github.pull_request_merged",{"task_id":task_id,"repo":repo,"pr_number":number,"url":pr_data.get("url")})
                        c.commit()
                return self.send(200,{"ok":True,"merged":True,"url":pr_data.get("url"),"approval_consumed":True})
            except (RuntimeError,ValueError,subprocess.TimeoutExpired) as e:
                return self.send(502,{"error":"github_merge_integration_failed","detail":str(e)[:1000]})
        approval_bits = p.strip("/").split("/")
        if len(approval_bits) == 4 and approval_bits[:2] == ["api","approvals"] and approval_bits[3] == "consume":
            approval_id = approval_bits[2]
            task_id = b.get("task_id"); run_id = b.get("run_id") or None
            action = b.get("action"); target_ref = b.get("target_ref")
            if not all(isinstance(x,str) and x.strip() for x in (task_id,action,target_ref)):
                return self.send(400,{"error":"task_action_and_exact_target_required"})
            with connect(DB) as c:
                consumed = consume_approval_row(c,approval_id,task_id,run_id,action,target_ref,session["username"],stamp)
                if not consumed:
                    return self.send(409,{"error":"approval_not_approved_mismatched_or_already_consumed"})
                audit(c,session["username"],"approval.consumed","approval",approval_id,{"task_id":task_id,"run_id":run_id,"action":action,"target_ref":target_ref})
                enqueue_outbox(c,"approval.consumed",{"approval_id":approval_id,"task_id":task_id,"action":action,"target_ref":target_ref})
                c.commit()
            return self.send(200,{"id":approval_id,"consumed":True,"consumed_at":stamp})
        if p == "/api/agents/profiles/sync":
            try:
                raw = hermes_cli(["profile","list"], timeout=12)
                found = []
                for line in raw.splitlines():
                    parts = line.strip().lstrip("◆").split()
                    if len(parts) >= 3 and parts[0].lower() not in ("profile","────────",""):
                        profile_id, model = parts[0], parts[1]
                        if re.fullmatch(r"[A-Za-z0-9_.-]{1,80}", profile_id):
                            found.append((profile_id,model))
                if not found:
                    return self.send(502, {"error":"hermes_profile_list_unparsed"})
                with connect(DB) as c:
                    for profile_id,model in found:
                        c.execute("INSERT INTO agent_profiles(profile_id,model,enabled,description,capabilities,created_at) VALUES(?,?,1,'Synced from Hermes','[]',?) ON CONFLICT(profile_id) DO UPDATE SET model=excluded.model,enabled=1",
                            (profile_id,model,now()))
                    audit(c,session["username"],"agent_profiles.synced","agent_profiles",None,{"profiles":[x[0] for x in found]})
                    c.commit()
                return self.send(200,{"ok":True,"profiles_synced":len(found),"profiles":[{"profile_id":x[0],"model":x[1]} for x in found]})
            except (RuntimeError,ValueError,subprocess.TimeoutExpired) as e:
                return self.send(502,{"error":"hermes_profile_sync_failed","detail":str(e)[:500]})
        if p == "/api/usage/sync-hermes":
            try:
                result = sync_hermes_usage()
                audit_actor = session["username"]
                with connect(DB) as c:
                    audit(c,audit_actor,"usage.synced_from_hermes","usage",None,result)
                    c.commit()
                return self.send(200,result)
            except (OSError,sqlite3.Error,ValueError) as e:
                return self.send(502,{"error":"hermes_usage_sync_failed","detail":str(e)[:500]})
        if p == "/api/usage":
            provider = b.get("provider"); model = b.get("model")
            inp = b.get("input_tokens"); out = b.get("output_tokens"); cost = b.get("cost_usd")
            task_id = b.get("task_id") or None; run_id = b.get("run_id") or None
            if not isinstance(provider, str) or not provider.strip() or not isinstance(model, str) or not model.strip():
                return self.send(400, {"error": "provider_and_model_required"})
            if inp is not None and (not isinstance(inp, int) or inp < 0): return self.send(400, {"error": "invalid_input_tokens"})
            if out is not None and (not isinstance(out, int) or out < 0): return self.send(400, {"error": "invalid_output_tokens"})
            if cost is not None and (not isinstance(cost, (int,float)) or cost < 0): return self.send(400, {"error": "invalid_cost"})
            with connect(DB) as c:
                if task_id and not c.execute("SELECT 1 FROM tasks WHERE id=?", (task_id,)).fetchone(): return self.send(404, {"error": "task_not_found"})
                if run_id:
                    linked_run = c.execute("SELECT task_id FROM runs WHERE id=?", (run_id,)).fetchone()
                    if not linked_run or (task_id and linked_run["task_id"] != task_id): return self.send(400, {"error": "run_task_mismatch"})
                uid = str(uuid.uuid4())
                c.execute("INSERT INTO usage_records(id,task_id,run_id,provider,model,input_tokens,output_tokens,cost_usd,usage_source,recorded_at,details) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                    (uid,task_id,run_id,provider.strip(),model.strip(),inp,out,cost,str(b.get("usage_source","reported"))[:40],stamp,json.dumps(b.get("details") or {})))
                audit(c,session["username"],"usage.recorded","usage",uid,{"provider":provider,"model":model})
                c.commit()
            return self.send(201, {"id":uid,"recorded":True})
        if p == "/api/integrations/obsidian/export":
            task_id = b.get("task_id"); project_id = b.get("project_id")
            if bool(task_id) == bool(project_id):
                return self.send(400, {"error":"provide_exactly_one_task_id_or_project_id"})
            try:
                with connect(DB) as c:
                    if task_id:
                        row = c.execute("SELECT t.*,p.name project_name,r.name role_name FROM tasks t JOIN projects p ON p.id=t.project_id LEFT JOIN roles r ON r.id=t.role_id WHERE t.id=?", (task_id,)).fetchone()
                        if not row: return self.send(404, {"error":"task_not_found"})
                        title = row["title"]
                        note = ("---\ntype: control-center-task\ntask_id: "+row["id"]+"\nproject: "+json.dumps(row["project_name"])+"\nstatus: "+row["status"]+"\npriority: "+row["priority"]+"\n---\n\n# "+title+"\n\n## Description\n\n"+(row["description"] or "")+"\n\n## Result\n\n"+(row["result"] or "Not completed yet.")+"\n\n## Execution\n\n- Hermes task: "+str(row["hermes_task_id"] or "Not dispatched")+"\n- Specialist: "+str(row["role_name"] or "Selected by Hermes")+"\n- Updated: "+row["updated_at"]+"\n")
                        path = write_obsidian_note("task",row["id"],title,note)
                        entity_id = row["id"]
                    else:
                        project = c.execute("SELECT * FROM projects WHERE id=?", (project_id,)).fetchone()
                        if not project: return self.send(404, {"error":"project_not_found"})
                        rows = c.execute("SELECT t.*,r.name role_name FROM tasks t LEFT JOIN roles r ON r.id=t.role_id WHERE t.project_id=? ORDER BY t.created_at", (project_id,)).fetchall()
                        title = project["name"]
                        lines = ["---","type: control-center-project","project_id: "+project["id"],"status: "+project["status"],"---","","# "+title,"",project["description"] or "","","## Tasks",""]
                        for row in rows:
                            lines.extend(["### "+row["title"],"", "- Status: "+row["status"],"- Priority: "+row["priority"],"- Specialist: "+str(row["role_name"] or "Not assigned"),"- Hermes task: "+str(row["hermes_task_id"] or "Not dispatched"),"",row["description"] or "",""])
                        path = write_obsidian_note("project",project["id"],title,"\n".join(lines))
                        entity_id = project["id"]
                    audit(c,session["username"],"obsidian.exported","project" if project_id else "task",entity_id,{"path":path})
                    c.commit()
                return self.send(200,{"ok":True,"path":path})
            except (OSError,ValueError) as e:
                return self.send(500,{"error":"obsidian_export_failed","detail":str(e)[:500]})
        if p == "/api/integrations/n8n/flush":
            try:
                return self.send(200,deliver_outbox_batch(50))
            except Exception as e:
                return self.send(502,{"error":"n8n_delivery_failed","detail":str(e)[:500]})
        if p == "/api/integrations/n8n/test":
            webhook = os.environ.get("CC_N8N_WEBHOOK_URL", "")
            if not webhook: return self.send(409, {"error":"n8n_webhook_not_configured"})
            payload = json.dumps({"source":"control-center","event":"connection.test","created_at":stamp,"message":"Control Center can reach the configured n8n webhook."}).encode()
            try:
                request = urllib.request.Request(webhook,data=payload,headers={"Content-Type":"application/json"},method="POST")
                with urllib.request.urlopen(request,timeout=8) as response:
                    return self.send(200,{"ok":200 <= response.status < 300,"status":response.status})
            except (urllib.error.URLError,TimeoutError) as e:
                return self.send(502,{"error":"n8n_webhook_failed","detail":str(e)[:500]})
        if p == "/api/integrations/hermes/sync":
            try:
                return self.send(200,sync_hermes_board())
            except (RuntimeError,ValueError,subprocess.TimeoutExpired) as e:
                return self.send(502,{"error":"hermes_sync_failed","detail":str(e)[:1000]})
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
                    mapped = c.execute("SELECT profile_id,model FROM agent_profiles WHERE role_id=? AND enabled=1 ORDER BY profile_id LIMIT 1", (task["role_id"],)).fetchone() if task["role_id"] else None
                    dispatch_profile = mapped["profile_id"] if mapped else HERMES_PROFILE
                    dispatch_model = mapped["model"] if mapped else None
                    run_id = str(uuid.uuid4())
                    c.execute("INSERT INTO runs(id,task_id,orchestrator,status,role_id,created_at) VALUES(?,?,?,?,?,?)",
                        (run_id, task_id, "hermes-kanban", "pending", task["role_id"], stamp))
                priority = {"urgent":100,"high":80,"normal":50,"low":20}.get(task["priority"],50)
                role_context = ("Requested specialist role: "+task["role_name"]+" — "+task["role_description"]+"\n") if task["role_name"] else "Requested specialist role: choose based on task requirements.\n"
                body_text = ("Control Center task ID: "+task_id+"\nProject: "+task["project_name"]+"\n"+role_context+
                    "Priority: "+task["priority"]+"\n\nTask description:\n"+(task["description"] or "")+
                    "\n\nExecution policy: work only in the assigned isolated worktree. Do not merge, publish, deploy, spend money, delete data, or change production. Request human approval for any such action.\n")
                try:
                    command = ["kanban","--board",HERMES_BOARD,"create",task["title"],"--body",body_text,
                        "--assignee",dispatch_profile,"--workspace","worktree","--project",HERMES_PROJECT]
                    if dispatch_model:
                        command += ["--model",dispatch_model]
                    command += ["--priority",str(priority),"--idempotency-key","control-center-"+task_id,
                        "--max-runtime","30m","--json"]
                    raw = hermes_cli(command)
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
                        enqueue_outbox(c,"task.dispatched",{"task_id":task_id,"run_id":run_id,"hermes_task_id":external_id})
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
                    enqueue_outbox(c,"project.created",{"project_id":pid,"name":name})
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
                    enqueue_outbox(c,"task.created",{"task_id":tid,"project_id":project,"title":title,"priority":priority_value})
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
                    enqueue_outbox(c,"approval.requested",{"approval_id":aid,"task_id":task_id,"action":action,"target_ref":target_ref.strip()})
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
                enqueue_outbox(c,"approval."+decision,{"approval_id":aid,"decision_note":str(b.get("decision_note",""))})
                c.execute("INSERT INTO events VALUES(?,?,?,?,?)", (str(uuid.uuid4()), None, "approval." + decision, "Approval " + decision + ": " + aid, now()))
                c.commit()
            return self.send(200, {"id": aid, "status": decision})
        if len(bits) == 4 and bits[0:3] == ["api", "agents", "profiles"]:
            profile_id = bits[3]
            role_id = b.get("role_id") or None
            enabled = b.get("enabled", True)
            if role_id is not None and not isinstance(role_id, str):
                return self.send(400, {"error": "invalid_role_id"})
            if not isinstance(enabled, bool):
                return self.send(400, {"error": "enabled_must_be_boolean"})
            with connect(DB) as c:
                if role_id and not c.execute("SELECT 1 FROM roles WHERE id=?", (role_id,)).fetchone():
                    return self.send(404, {"error": "role_not_found"})
                cur = c.execute("UPDATE agent_profiles SET role_id=?,enabled=? WHERE profile_id=?",
                    (role_id, 1 if enabled else 0, profile_id))
                if not cur.rowcount:
                    return self.send(404, {"error": "profile_not_found"})
                audit(c, session["username"], "agent_profile.updated", "agent_profile", profile_id, {"role_id": role_id, "enabled": enabled})
                c.commit()
            return self.send(200, {"profile_id": profile_id, "role_id": role_id, "enabled": enabled})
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
            enqueue_outbox(c,"task.status_changed",{"task_id":tid,"status":status})
            c.commit()
        self.send(200, {"id": tid, "status": status})

    def do_DELETE(self):
        return self.send(405, {"error": "method_not_allowed"})


if __name__ == "__main__":
    init()
    print("Control Center API listening on", PORT, "allowed origins:", ",".join(sorted(WEB_ORIGINS)), flush=True)
    threading.Thread(target=outbox_worker,daemon=True,name="n8n-outbox").start()
    threading.Thread(target=hermes_sync_worker,daemon=True,name="hermes-sync").start()
    threading.Thread(target=hermes_usage_worker,daemon=True,name="hermes-usage-sync").start()
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
