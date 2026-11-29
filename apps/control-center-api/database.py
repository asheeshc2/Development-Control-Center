"""SQLite/PostgreSQL compatibility layer for the Control Center."""
import os
import re
import sqlite3

DATABASE_URL = os.environ.get("CC_DATABASE_URL", "").strip()
IS_POSTGRES = DATABASE_URL.startswith(("postgres://", "postgresql://"))

class HybridRow(dict):
    def __init__(self, names, values):
        super().__init__(zip(names, values))
        self._values = tuple(values)
    def __getitem__(self, key):
        if isinstance(key, int):
            return self._values[key]
        return super().__getitem__(key)

def hybrid_row_factory(cursor):
    if cursor.description is None:
        return tuple
    names = [col.name for col in cursor.description]
    return lambda values: HybridRow(names, values)

class PGConnection:
    def __init__(self, raw):
        self.raw = raw
    def execute(self, sql, params=()):
        sql = sql.replace("BEGIN IMMEDIATE", "BEGIN")
        sql = re.sub(r"\?", "%s", sql)
        cur = self.raw.cursor()
        cur.execute(sql, params or ())
        return cur
    def executescript(self, script):
        for statement in script.split(";"):
            statement = statement.strip()
            if statement:
                self.execute(statement)
    def commit(self):
        self.raw.commit()
    def rollback(self):
        self.raw.rollback()
    def close(self):
        self.raw.close()
    def __enter__(self):
        self.raw.__enter__()
        return self
    def __exit__(self, typ, value, tb):
        return self.raw.__exit__(typ, value, tb)

def connect(db_path=None):
    if IS_POSTGRES:
        import psycopg
        raw = psycopg.connect(DATABASE_URL, row_factory=hybrid_row_factory, connect_timeout=5)
        return PGConnection(raw)
    path = db_path or os.environ.get("CC_DB_PATH")
    if not path:
        raise RuntimeError("SQLite database path not configured")
    c = sqlite3.connect(path, timeout=15)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA foreign_keys=ON")
    c.execute("PRAGMA journal_mode=WAL")
    return c

def columns(conn, table):
    if IS_POSTGRES:
        return {r["column_name"] for r in conn.execute(
            "SELECT column_name FROM information_schema.columns WHERE table_schema=current_schema() AND table_name=?",
            (table,))}
    return {r["name"] for r in conn.execute("PRAGMA table_info("+table+")")}

INTEGRITY_ERRORS = (sqlite3.IntegrityError,)
if IS_POSTGRES:
    try:
        import psycopg
        INTEGRITY_ERRORS += (psycopg.IntegrityError,)
    except ImportError:
        pass
