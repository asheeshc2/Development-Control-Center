import importlib.util, json, tempfile, threading, unittest, urllib.request, urllib.error
from http.server import ThreadingHTTPServer
from pathlib import Path
API_PATH=Path(__file__).resolve().parents[1]/"apps/control-center-api/server.py"
spec=importlib.util.spec_from_file_location("cc_server",API_PATH); api=importlib.util.module_from_spec(spec); spec.loader.exec_module(api)
class Flow(unittest.TestCase):
 @classmethod
 def setUpClass(cls):
  cls.tmp=tempfile.TemporaryDirectory(); api.DB=Path(cls.tmp.name)/"test.db"; api.WEB_ORIGINS={"http://control.test"}; api.init()
  cls.http=ThreadingHTTPServer(("127.0.0.1",0),api.Handler); threading.Thread(target=cls.http.serve_forever,daemon=True).start()
  cls.base="http://127.0.0.1:%d"%cls.http.server_address[1]; cls.cookie=None; cls.csrf=None
 @classmethod
 def tearDownClass(cls): cls.http.shutdown(); cls.http.server_close(); cls.tmp.cleanup()
 def call(self,path,method="GET",data=None,auth=True):
  h={"Origin":"http://control.test"}
  if data is not None: h["Content-Type"]="application/json"
  if auth and self.cookie: h["Cookie"]=self.cookie
  if auth and self.csrf and method not in ("GET","OPTIONS"): h["X-CSRF-Token"]=self.csrf
  q=urllib.request.Request(self.base+path,data=json.dumps(data).encode() if data is not None else None,headers=h,method=method)
  try:
   with urllib.request.urlopen(q,timeout=5) as r:
    b=r.read(); return r.status,json.loads(b) if b else {}
  except urllib.error.HTTPError as e:
   b=e.read(); return e.code,json.loads(b) if b else {}
 def test_full_flow(self):
  self.assertEqual(self.call("/api/projects",auth=False)[0],401)
  status,setup=self.call("/api/auth/setup","POST",{"username":"testadmin","password":"A-very-long-test-password-2026"},False); self.assertEqual(status,201)
  token,csrf=api.create_session("testadmin"); self.cookie="cc_session="+token; self.csrf=csrf
  status,p=self.call("/api/projects","POST",{"name":"Test Engineering Project"}); self.assertEqual(status,201)
  status,t=self.call("/api/tasks","POST",{"project_id":p["id"],"title":"Test task","priority":"high"}); self.assertEqual(status,201)
  status,a=self.call("/api/approvals","POST",{"task_id":t["id"],"action":"deploy","description":"Test gate"}); self.assertEqual(status,201)
  status,items=self.call("/api/approvals"); self.assertEqual(status,200); self.assertEqual(items[0]["status"],"pending")
  status,d=self.call("/api/approvals/"+a["id"],"PATCH",{"status":"approved","decision_note":"Test only"}); self.assertEqual(status,200); self.assertEqual(d["status"],"approved")
  status,audit=self.call("/api/audit"); self.assertEqual(status,200); self.assertGreaterEqual(len(audit),4)
  status,o=self.call("/api/overview"); self.assertEqual(status,200); self.assertEqual(o["pending_approvals"],0)
  self.assertEqual(self.call("/api/approvals/"+a["id"],"PATCH",{"status":"approved"})[0],409)
if __name__=="__main__": unittest.main(verbosity=2)
