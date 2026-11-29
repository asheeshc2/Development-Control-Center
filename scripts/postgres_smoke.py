#!/usr/bin/env python3
"""Small PostgreSQL integration smoke test used by CI."""
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "apps" / "control-center-api"))
import server
from database import IS_POSTGRES

if not IS_POSTGRES:
    raise SystemExit("CC_DATABASE_URL must point to PostgreSQL for this smoke test")
server.init()
with server.connect() as conn:
    tables = {r["table_name"] for r in conn.execute(
        "SELECT table_name FROM information_schema.tables WHERE table_schema=current_schema()"
    )}
    required = {"projects","tasks","roles","runs","approvals","usage_records","agent_profiles","outbox"}
    missing = required - tables
    if missing:
        raise SystemExit("Missing PostgreSQL tables: " + ", ".join(sorted(missing)))
    project_id = "ci-smoke-project"
    conn.execute("INSERT INTO projects(id,name,description,status,created_at) VALUES(?,?,?,?,?) ON CONFLICT(id) DO NOTHING",
        (project_id,"CI PostgreSQL smoke test","temporary smoke record","active","2026-01-01T00:00:00+00:00"))
    count = conn.execute("SELECT count(*) FROM projects WHERE id=?", (project_id,)).fetchone()[0]
    if count != 1:
        raise SystemExit("PostgreSQL insert/select failed")
    conn.execute("DELETE FROM projects WHERE id=?", (project_id,))
    conn.commit()
print("PostgreSQL schema and parameterized CRUD smoke test passed.")
