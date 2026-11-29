import importlib.util, json, tempfile, threading, unittest, urllib.request, urllib.error, sys, os
from decimal import Decimal
from unittest.mock import patch
import subprocess
from http.server import ThreadingHTTPServer
from pathlib import Path
API_PATH=Path(__file__).resolve().parents[1]/"apps/control-center-api/server.py"
sys.path.insert(0,str(API_PATH.parent))
spec=importlib.util.spec_from_file_location("cc_server",API_PATH); api=importlib.util.module_from_spec(spec); spec.loader.exec_module(api)
class Flow(unittest.TestCase):
 def test_postgres_decimal_json_serialization(self):
  payload={"totals":{"input_tokens":Decimal("1200"),"output_tokens":Decimal("340"),"cost_usd":Decimal("0.0042")}}
  encoded=json.dumps(payload,default=api.json_default)
  decoded=json.loads(encoded)
  self.assertEqual(decoded["totals"]["input_tokens"],1200)
  self.assertEqual(decoded["totals"]["output_tokens"],340)
  self.assertAlmostEqual(decoded["totals"]["cost_usd"],0.0042)
 @classmethod
 def setUpClass(cls):
  cls.tmp=tempfile.TemporaryDirectory(); api.DB=Path(cls.tmp.name)/"test.db"; api.WEB_ORIGINS={"http://control.test"}; api.init()
  cls.http=ThreadingHTTPServer(("127.0.0.1",0),api.Handler); threading.Thread(target=cls.http.serve_forever,daemon=True).start()
  cls.base="http://127.0.0.1:%d"%cls.http.server_address[1]; cls.cookie=None; cls.csrf=None
 @classmethod
 def tearDownClass(cls): cls.http.shutdown(); cls.http.server_close(); cls.tmp.cleanup()
 def call(self,path,method="GET",data=None,auth=True,extra_headers=None):
  h={"Origin":"http://control.test"}
  if data is not None: h["Content-Type"]="application/json"
  if auth and self.cookie: h["Cookie"]=self.cookie
  if auth and self.csrf and method not in ("GET","OPTIONS"): h["X-CSRF-Token"]=self.csrf
  if extra_headers: h.update(extra_headers)
  q=urllib.request.Request(self.base+path,data=json.dumps(data).encode() if data is not None else None,headers=h,method=method)
  try:
   with urllib.request.urlopen(q,timeout=5) as r:
    self.last_headers=r.headers
    b=r.read(); return r.status,json.loads(b) if b else {}
  except urllib.error.HTTPError as e:
   self.last_headers=e.headers
   b=e.read(); return e.code,json.loads(b) if b else {}
 def test_full_flow(self):
  self.assertEqual(self.call("/api/projects",auth=False)[0],401)
  self.assertEqual(self.call("/api/auth/setup","OPTIONS",None,False,{"Access-Control-Request-Headers":"Content-Type, X-Setup-Token","Access-Control-Request-Method":"POST"})[0],204)
  self.assertIn("X-Setup-Token",self.last_headers.get("Access-Control-Allow-Headers",""))
  setup_token=(api.DB.parent/"setup-token").read_text().strip()
  self.assertEqual(self.call("/api/auth/setup","POST",{"username":"badadmin","password":"A-very-long-test-password-2026"},False,{"X-Setup-Token":"wrong-token"})[0],403)
  status,setup=self.call("/api/auth/setup","POST",{"username":"testadmin","password":"A-very-long-test-password-2026"},False,{"X-Setup-Token":setup_token}); self.assertEqual(status,201)
  self.assertFalse((api.DB.parent/"setup-token").exists())
  self.cookie=self.last_headers.get("Set-Cookie").split(";",1)[0]; self.csrf=setup["csrf_token"]
  saved_csrf=self.csrf; self.csrf=None
  self.assertEqual(self.call("/api/projects","POST",{"name":"No CSRF"})[0],403)
  self.csrf=saved_csrf
  self.assertEqual(self.call("/api/auth/setup","POST",{"username":"secondadmin","password":"Another-long-password-2026"},False)[0],409)
  status,p=self.call("/api/projects","POST",{"name":"Test Engineering Project"}); self.assertEqual(status,201)
  with api.connect() as c: self.assertGreaterEqual(c.execute("SELECT count(*) FROM outbox WHERE event_type='project.created'").fetchone()[0],1)
  with tempfile.TemporaryDirectory() as vault:
   os.environ["CC_OBSIDIAN_VAULT"]=vault; os.environ["CC_OBSIDIAN_FOLDER"]="Control-Center"
   status,exported=self.call("/api/integrations/obsidian/export","POST",{"project_id":p["id"]}); self.assertEqual(status,200,exported)
   self.assertTrue(Path(exported["path"]).exists()); self.assertIn("Test Engineering Project",Path(exported["path"]).read_text())
   os.environ.pop("CC_OBSIDIAN_VAULT",None); os.environ.pop("CC_OBSIDIAN_FOLDER",None)
  with patch.object(api,"hermes_cli",return_value="Profile Model Gateway Alias Distribution\n────── ───── ─────── ───── ───────────\n◆default gpt-6.2-astra running — —\ngeneral_talk devstral-small-2:latest running — —"):
   status,profile_sync=self.call("/api/agents/profiles/sync","POST",{}); self.assertEqual(status,200,profile_sync); self.assertEqual(profile_sync["profiles_synced"],2)
  status,mapping=self.call("/api/agents/profiles/default","PATCH",{"role_id":"backend-dev","enabled":True}); self.assertEqual(status,200)
  status,unassigned=self.call("/api/tasks","POST",{"project_id":p["id"],"title":"Not yet dispatched"}); self.assertEqual(status,201)
  self.assertEqual(self.call("/api/tasks/"+unassigned["id"],"PATCH",{"status":"running"})[0],409)
  status,t=self.call("/api/tasks","POST",{"project_id":p["id"],"title":"Test task","priority":"high"}); self.assertEqual(status,201,t)
  status,recovery_task=self.call("/api/tasks","POST",{"project_id":p["id"],"title":"Recover interrupted dispatch"}); self.assertEqual(status,201)
  import datetime
  with api.connect() as c:
   c.execute("INSERT INTO runs(id,task_id,orchestrator,status,created_at) VALUES(?,?,?,?,?)",("stale-run",recovery_task["id"],"hermes-kanban","pending","2020-01-01T00:00:00+00:00"))
  recovery_card={"id":"t_hermes_recovered","status":"ready"}
  with patch.object(api.subprocess,"run",return_value=subprocess.CompletedProcess([],0,json.dumps(recovery_card),"")):
   status,recovered=self.call("/api/tasks/"+recovery_task["id"]+"/dispatch","POST",{})
  self.assertEqual(status,202)
  with api.connect() as c: self.assertEqual(c.execute("SELECT status FROM runs WHERE id='stale-run'").fetchone()["status"],"failed")
  created={"id":"t_hermes_test","status":"ready"}
  with patch.object(api.subprocess,"run",return_value=subprocess.CompletedProcess([],0,json.dumps(created),"")):
   status,dispatch=self.call("/api/tasks/"+t["id"]+"/dispatch","POST",{})
  self.assertEqual(status,202); self.assertEqual(dispatch["hermes_task_id"],"t_hermes_test")
  status,usage=self.call("/api/usage","POST",{"task_id":t["id"],"run_id":dispatch["run_id"],"provider":"openai-codex","model":"gpt-6.2-astra","input_tokens":1200,"output_tokens":340,"cost_usd":0.0042}); self.assertEqual(status,201)
  status,usage_summary=self.call("/api/usage/summary"); self.assertEqual(status,200); self.assertEqual(usage_summary["totals"]["input_tokens"],1200)
  with tempfile.TemporaryDirectory() as hermes_db:
   state_path=Path(hermes_db)/"state.db"; h=__import__("sqlite3").connect(state_path)
   h.execute("CREATE TABLE sessions(id TEXT,source TEXT,profile_name TEXT,cwd TEXT)")
   h.execute("CREATE TABLE session_model_usage(session_id TEXT,model TEXT,billing_provider TEXT,task TEXT,input_tokens INTEGER,output_tokens INTEGER,estimated_cost_usd REAL,actual_cost_usd REAL,cost_status TEXT,cost_source TEXT,last_seen REAL)")
   h.execute("INSERT INTO sessions VALUES(?,?,?,?)",("sess-test","kanban","default",str(api.ROOT/".worktrees"/"t_test")))
   h.execute("INSERT INTO session_model_usage VALUES(?,?,?,?,?,?,?,?,?,?,?)",("sess-test","gpt-6.2-astra","openai-codex","",500,100,0.01,0.01,"reported","provider",1760000000.0));h.commit();h.close()
   os.environ["CC_HERMES_STATE_DB"]=str(state_path)
   imported=api.sync_hermes_usage();self.assertEqual(imported["synced"],1)
   self.assertEqual(api.sync_hermes_usage()["synced"],1)
   with api.connect() as c: self.assertEqual(c.execute("SELECT count(*) FROM usage_records WHERE usage_source='hermes_state'").fetchone()[0],1)
   os.environ.pop("CC_HERMES_STATE_DB",None)
  with tempfile.TemporaryDirectory() as vault:
   os.environ["CC_OBSIDIAN_VAULT"]=vault; os.environ["CC_OBSIDIAN_FOLDER"]="Control-Center"
   status,task_export=self.call("/api/integrations/obsidian/export","POST",{"task_id":t["id"]}); self.assertEqual(status,200,task_export)
   self.assertTrue(Path(task_export["path"]).exists()); self.assertIn("Test task",Path(task_export["path"]).read_text())
   os.environ.pop("CC_OBSIDIAN_VAULT",None); os.environ.pop("CC_OBSIDIAN_FOLDER",None)
  with patch.object(api.subprocess,"run") as duplicate_call:
   status,already=self.call("/api/tasks/"+t["id"]+"/dispatch","POST",{})
   duplicate_call.assert_not_called()
  self.assertEqual(status,200); self.assertEqual(already["status"],"already_dispatched")
  status,failed_task=self.call("/api/tasks","POST",{"project_id":p["id"],"title":"Recover failed Hermes dispatch"}); self.assertEqual(status,201)
  with patch.object(api.subprocess,"run",return_value=subprocess.CompletedProcess([],1,"","simulated Hermes failure")):
   status,failure=self.call("/api/tasks/"+failed_task["id"]+"/dispatch","POST",{})
  self.assertEqual(status,502)
  with api.connect() as c: self.assertEqual(c.execute("SELECT status FROM runs WHERE task_id=?",(failed_task["id"],)).fetchone()["status"],"failed")
  cards=[{"id":"t_hermes_test","status":"running"}]
  with patch.object(api.subprocess,"run",return_value=subprocess.CompletedProcess([],0,json.dumps(cards),"")):
   status,sync=self.call("/api/integrations/hermes/sync","POST",{})
  self.assertEqual(status,200); self.assertEqual(sync["tasks_updated"],1)
  self.assertEqual(self.call("/api/tasks/"+t["id"],"PATCH",{"status":"completed","result":"verified worker summary"})[0],200)
  self.assertEqual(self.call("/api/tasks/"+t["id"],"PATCH",{"status":"completed"})[0],200)
  cards=[{"id":"t_hermes_test","status":"done"}]
  with patch.object(api.subprocess,"run",return_value=subprocess.CompletedProcess([],0,json.dumps(cards),"")):
   status,sync=self.call("/api/integrations/hermes/sync","POST",{})
  self.assertEqual(status,200); self.assertEqual(sync["tasks_updated"],0)
  status,task_rows=self.call("/api/tasks"); task_row=next(x for x in task_rows if x["id"]==t["id"]); self.assertEqual(task_row["status"],"completed"); self.assertEqual(task_row["result"],"verified worker summary")
  status,runs=self.call("/api/runs"); self.assertEqual(status,200); run_row=next(x for x in runs if x["external_id"]=="t_hermes_test"); self.assertEqual(run_row["external_id"],"t_hermes_test")
  status,a=self.call("/api/approvals","POST",{"task_id":t["id"],"run_id":dispatch["run_id"],"action":"deploy","target_ref":"staging.example.test","description":"Test gate"}); self.assertEqual(status,201)
  status,items=self.call("/api/approvals"); self.assertEqual(status,200); self.assertEqual(items[0]["status"],"pending")
  status,d=self.call("/api/approvals/"+a["id"],"PATCH",{"status":"approved","decision_note":"Test only"}); self.assertEqual(status,200); self.assertEqual(d["status"],"approved")
  consume_body={"task_id":t["id"],"run_id":dispatch["run_id"],"action":"deploy","target_ref":"staging.example.test"}
  status,consumed=self.call("/api/approvals/"+a["id"]+"/consume","POST",consume_body); self.assertEqual(status,200,consumed); self.assertTrue(consumed["consumed"])
  self.assertEqual(self.call("/api/approvals/"+a["id"]+"/consume","POST",consume_body)[0],409)
  repo="asheeshc2/Development-Control-Center"; pr_target=repo+":feature/test->main"
  status,pub=self.call("/api/approvals","POST",{"task_id":t["id"],"run_id":dispatch["run_id"],"action":"publish","target_ref":pr_target,"description":"Publish tested feature branch"}); self.assertEqual(status,201)
  self.assertEqual(self.call("/api/approvals/"+pub["id"],"PATCH",{"status":"approved"})[0],200)
  real_run=subprocess.run
  def fake_create(cmd,**kwargs):
   if cmd[0]=="git": return real_run(cmd,**kwargs)
   return subprocess.CompletedProcess(cmd,0,"https://github.com/"+repo+"/pull/77\n","")
  with patch.object(api.subprocess,"run",side_effect=fake_create):
   status,created_pr=self.call("/api/integrations/github/pr","POST",{"task_id":t["id"],"run_id":dispatch["run_id"],"approval_id":pub["id"],"head":"feature/test","base":"main","title":"Test PR","body":"CI gated test"})
  self.assertEqual(status,201,created_pr); self.assertTrue(created_pr["approval_consumed"]); self.assertEqual(created_pr["url"],"https://github.com/"+repo+"/pull/77")
  merge_target=repo+"#77"
  status,merge_approval=self.call("/api/approvals","POST",{"task_id":t["id"],"run_id":dispatch["run_id"],"action":"merge","target_ref":merge_target,"description":"Merge after CI review"}); self.assertEqual(status,201)
  self.assertEqual(self.call("/api/approvals/"+merge_approval["id"],"PATCH",{"status":"approved"})[0],200)
  def fake_merge(cmd,**kwargs):
   if cmd[0]=="git": return real_run(cmd,**kwargs)
   if "view" in cmd: return subprocess.CompletedProcess(cmd,0,json.dumps({"state":"OPEN","url":"https://github.com/"+repo+"/pull/77"}),"")
   return subprocess.CompletedProcess(cmd,0,"Merged pull request #77","" )
  with patch.object(api.subprocess,"run",side_effect=fake_merge):
   status,merged=self.call("/api/integrations/github/merge","POST",{"task_id":t["id"],"run_id":dispatch["run_id"],"approval_id":merge_approval["id"],"pr_number":77})
  self.assertEqual(status,200,merged); self.assertTrue(merged["merged"])
  status,audit=self.call("/api/audit"); self.assertEqual(status,200); self.assertGreaterEqual(len(audit),4)
  status,o=self.call("/api/overview"); self.assertEqual(status,200); self.assertEqual(o["pending_approvals"],0)
  self.assertEqual(self.call("/api/approvals/"+a["id"],"PATCH",{"status":"approved"})[0],409)
  self.assertEqual(self.call("/api/tasks/"+t["id"],"PATCH",{"status":"running"})[0],409)
  self.assertEqual(self.call("/api/tasks","POST",["not","an","object"])[0],400)
if __name__=="__main__": unittest.main(verbosity=2)
