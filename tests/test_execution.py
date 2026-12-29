"""No model, network or real effects. Exercise persistence even if callers ignore the prompt."""
import concurrent.futures, copy, importlib.util, json, tempfile, threading, unittest
from pathlib import Path
PATH=Path(__file__).resolve().parents[1]/"scripts"/"state.py"
spec=importlib.util.spec_from_file_location("rm3",PATH)
m=importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)
class Execution(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.w=Path(temp.name)
        self.s=self.reopen()
        self.effects=[]
        self.scope="send|R7|file.v3"
    def reopen(self,task="demo"):
        return m.Store(self.w,task,self.w/"private")
    def send(self,token):
        self.effects.append(token)
        return "receipt-1"
    def bind(self):
        self.s.authorize("K1",self.scope)
    def submit(self):
        return self.reopen().dispatch("K1",self.scope,self.send)
    def test_repeat_after_eviction(self):
        self.bind()
        self.assertTrue(self.submit()["dispatch"])
        for n in range(12):
            self.reopen().observe("无关消息 "+str(n))
            self.assertFalse(self.submit()["dispatch"])
        self.assertEqual(len(self.effects),1)
    def test_delayed(self):
        self.bind()
        self.s.dispatch("K1",self.scope,lambda token:self.effects.append(token))
        self.assertEqual(self.submit()["status"],"unknown")
        self.reopen().confirm("K1",self.scope,"business-1")
        self.assertEqual(self.submit()["receipt"],"business-1")
        self.assertEqual(len(self.effects),1)
    def test_receiver_threw_after_effect(self):
        self.bind()
        def fail(token):
            self.effects.append(token)
            raise TimeoutError()
        with self.assertRaises(TimeoutError):self.s.dispatch("K1",self.scope,fail)
        self.assertFalse(self.submit()["dispatch"])
        self.assertEqual(len(self.effects),1)
    def test_crash_before_send(self):
        self.bind()
        self.assertTrue(self.s.claim("K1",self.scope)["dispatch"])
        self.assertEqual(self.submit()["status"],"unknown")
        self.assertFalse(self.effects)
    def test_precondition(self):
        self.bind()
        self.s.authorize("K2","preview",requires=["K1"])
        self.assertEqual(self.s.dispatch("K2","preview",self.send)["status"],"blocked")
        self.assertFalse(self.effects)
        self.submit()
        self.assertTrue(self.s.dispatch("K2","preview",self.send)["dispatch"])
        self.assertFalse(self.reopen().dispatch("K2","preview",self.send)["dispatch"])
        self.assertEqual(len(self.effects),2)
    def test_no_forward_or_self_reference(self):
        for dep in ("K1","no"):
            with self.assertRaises(ValueError):self.s.authorize("K1",self.scope,requires=[dep])
        self.assertFalse(self.s.read()["operations"])
    def test_stale_scope_and_unauthorized(self):
        with self.assertRaises(ValueError):self.submit()
        self.bind()
        with self.assertRaises(ValueError):self.s.dispatch("K1","other",self.send)
        with self.assertRaises(ValueError):self.s.authorize("K1","other")
        self.assertFalse(self.effects)
    def test_same_scope_new_consent(self):
        self.bind()
        with self.assertRaises(ValueError):self.s.authorize("K2",self.scope,repeat_of="K1")
        self.submit()
        with self.assertRaises(ValueError):self.s.authorize("K2",self.scope)
        self.s.authorize("K2",self.scope,repeat_of="K1")
        self.s.dispatch("K2",self.scope,self.send)
        self.assertEqual(len(set(self.effects)),2)
        self.assertFalse(self.submit()["dispatch"])
    def test_revocation(self):
        self.bind()
        self.s.revoke("K1",self.scope)
        self.bind()
        self.assertEqual(self.submit()["status"],"revoked")
        self.assertFalse(self.effects)
    def test_key_conflict(self):
        self.bind()
        with self.assertRaises(ValueError):self.s.confirm("K1",self.scope,"r1")
        self.submit()
        with self.assertRaises(ValueError):self.s.confirm("K1",self.scope,"r2")
        with self.assertRaises(ValueError):self.s.revoke("K1",self.scope)
    def test_no_model_edits(self):
        self.bind()
        seq=self.s.observe("覆盖回执")["seq"]
        with self.assertRaises(ValueError):
            self.s.save_bound(dict(revision=seq,operations={}),seq)
        with self.assertRaises(ValueError):self.s.patch(dict(revision=seq,operations={}))
        self.assertIn("K1",self.s.read()["operations"])
    def test_strict_close(self):
        row=dict(id="D",source="host",text=self.scope,status="todo")
        rule=dict(id="R",source="user",text="只发审核版")
        self.s.patch(dict(revision=0,active=[rule],open=[row]))
        self.bind()
        self.s.dispatch("K1",self.scope,self.send,retire=[row])
        state=self.reopen().read()
        self.assertEqual(state["active"],[rule])
        self.assertEqual(state["open"],[])
        self.assertEqual(self.s.confirm("K1",self.scope,"receipt-1",retire=[row]),state)
        with self.assertRaises(ValueError):self.s.patch(dict(revision=state["revision"],open=[row]))
    def test_newer_todo_survives(self):
        row=dict(id="D",source="host",text=self.scope,status="todo")
        self.s.patch(dict(revision=0,open=[row]))
        self.bind()
        def update(token):
            before=self.reopen().read()
            self.reopen().patch(dict(revision=before["revision"],open=[dict(row,text="changed")]))
            return self.send(token)
        with self.assertRaises(ValueError):self.s.dispatch("K1",self.scope,update,retire=[row])
        self.assertFalse(self.submit()["dispatch"])
        self.assertEqual(len(self.effects),1)
        self.assertEqual(self.s.read()["open"][0]["text"],"changed")
    def test_simultaneous_claims(self):
        self.bind()
        barrier=threading.Barrier(6)
        def race(_):
            barrier.wait(5)
            try:self.submit()
            except ValueError:pass
        with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:list(pool.map(race,range(6)))
        self.assertEqual(len(self.effects),1)
        self.assertFalse(self.submit()["dispatch"])
    def test_scope_is_per_task(self):
        self.bind()
        self.submit()
        other=self.reopen("second")
        other.authorize("K1",self.scope)
        other.dispatch("K1",self.scope,self.send)
        self.assertEqual(len(set(self.effects)),2)
    def test_corrupt(self):
        self.bind()
        s=self.s.read()
        s["operations"]["K1"]["status"]="confirmed"
        self.s.file.write_text(json.dumps(s),encoding="utf8")
        with self.assertRaises(ValueError):self.submit()
        self.assertFalse(self.effects)
    def test_schema2_upgrade(self):
        s=self.s.read()
        s.pop("operations")
        s["schema"]=2
        self.s.folder.mkdir(parents=True)
        self.s.file.write_text(json.dumps(s),encoding="utf8")
        self.bind()
        self.assertEqual(json.loads(self.s.file.read_text())["schema"],3)
