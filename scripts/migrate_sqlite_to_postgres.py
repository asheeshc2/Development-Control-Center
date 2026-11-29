#!/usr/bin/env python3
"""Idempotently copy existing SQLite Control Center records into PostgreSQL."""
import argparse, sqlite3, sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"apps"/"control-center-api"))
import server
from database import IS_POSTGRES
ORDER=["projects","roles","admin_users","tasks","sessions","runs","approvals","audit_events","events","role_skills","agent_profiles","usage_records","webhook_events","connector_configs","outbox"]
def main():
 p=argparse.ArgumentParser()
 p.add_argument("--apply",action="store_true")
 p.add_argument("--source",default=str(ROOT/"data"/"control-center.db"))
 a=p.parse_args()
 if not IS_POSTGRES: raise SystemExit("Set CC_DATABASE_URL to target PostgreSQL.")
 if not Path(a.source).exists(): raise SystemExit("SQLite source database not found.")
 server.init(); src=sqlite3.connect(a.source); src.row_factory=sqlite3.Row; report={}
 with server.connect() as dst:
  for table in ORDER:
   if not src.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",(table,)).fetchone(): continue
   sc=[r["name"] for r in src.execute(f'PRAGMA table_info("{table}")')]
   dc={r["column_name"] for r in dst.execute("SELECT column_name FROM information_schema.columns WHERE table_schema=current_schema() AND table_name=%s",(table,))}
   cols=[x for x in sc if x in dc]
   rows=src.execute(f'SELECT {",".join(chr(34)+x+chr(34) for x in cols)} FROM "{table}"').fetchall()
   inserted=0
   for row in rows:
    names=",".join('"'+x+'"' for x in cols); marks=",".join(["%s"]*len(cols))
    cur=dst.execute(f'INSERT INTO "{table}" ({names}) VALUES ({marks}) ON CONFLICT DO NOTHING',tuple(row[x] for x in cols))
    inserted+=cur.rowcount
   report[table]=(len(rows),inserted)
  if a.apply: dst.commit()
  else: dst.rollback()
 src.close()
 print("APPLY" if a.apply else "DRY RUN")
 for t,(n,i) in report.items(): print(f"{t}: source={n}, inserted={i}, already-present={n-i}")
 if not a.apply: print("Nothing committed. Run again with --apply.")
if __name__=="__main__": main()
