import importlib.util, json, tempfile, threading, unittest, urllib.request, urllib.error, sys
from unittest.mock import patch
import subprocess
from http.server import ThreadingHTTPServer
from pathlib import Path
API_PATH=Path(__file__).resolve().parents[1]/"apps/control-center-api/server.py"
sys.path.insert(0,str(API_PATH.parent))
spec=importlib.util.spec_from_file_location("cc_server",API_PATH); api=importlib.util.module_from_spec(spec); spec.loader.exec_module(api)
class Flow(unittest.TestCase):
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
  status,audit=self.call("/api/audit"); self.assertEqual(status,200); self.assertGreaterEqual(len(audit),4)
  status,o=self.call("/api/overview"); self.assertEqual(status,200); self.assertEqual(o["pending_approvals"],0)
  self.assertEqual(self.call("/api/approvals/"+a["id"],"PATCH",{"status":"approved"})[0],409)
  self.assertEqual(self.call("/api/tasks/"+t["id"],"PATCH",{"status":"running"})[0],409)
  self.assertEqual(self.call("/api/tasks","POST",["not","an","object"])[0],400)
if __name__=="__main__": unittest.main(verbosity=2)
