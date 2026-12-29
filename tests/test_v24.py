"""Offline unit tests for fast writes, evidence and reconciliation in real temporary directories."""
import json,importlib.util,tempfile,unittest
from pathlib import Path
HERE=Path(__file__).resolve().parent.parent/"scripts"
def load(name):
    spec=importlib.util.spec_from_file_location(name,HERE/(name+".py"))
    mod=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod
state=load("state")
adapter=load("bridge")
Turn=load("turn").Turn
capture=load("lines").capture
class V24(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.root=Path(t.name)
        self.s=self.reopen()
        self.lines=["片名  A-003","  下行：07.00，尾空格  "]
        self.a=adapter.Archive(self.s)
    def reopen(self,task="book"):
        return state.Store(self.root,task,self.root/"private")
    def start(self,status="confirmed"):
        self.s.authorize("K1","send|r1")
        if status!="ready":self.s.dispatch("K1","send|r1",lambda token:"ack" if status=="confirmed" else None)
    def submit(self):
        self.start()
        self.a.publish("K1","send|r1","ack",self.lines)
    def op(self,s):
        return s.read()["operations"]["K1"]
    def bridge(self,store=None,allow=True,query=lambda k,s:{"status":"unknown"}):
        return adapter.Bridge(store or self.s,query,allow_text=lambda k:allow)
    def test_append_then_read_before_change(self):
        t=Turn(self.s,"只改副本")
        data=t.save(dict(active=[dict(id="A",text="只改副本")]))
        self.assertEqual(data["active"][0]["evidence"],"只改副本")
        t=Turn(self.s,"副本也别改")
        patch=dict(active=[dict(id="A",text="副本也别改")])
        with self.assertRaises(ValueError):t.save(patch)
        t.read()
        self.assertEqual(t.save(patch)["active"][0]["text"],"副本也别改")
    def test_conflict_in_fast_append(self):
        old=Turn(self.s,"产品稿")
        Turn(self.reopen(),"新版本")
        with self.assertRaises(ValueError):old.save(dict(active=[dict(id="R",text="冲突")]))
        old.read()
        with self.assertRaises(ValueError):old.save(dict(active=[dict(id="R",text="不能用过期输入")]))
    def test_reserved_id(self):
        t=Turn(self.s,"删除","X")
        t.read()
        with self.assertRaises(ValueError):t.save(dict(remove=["X"],reason="user"))
    def test_multi_line_exact(self):
        t=Turn(self.s,"今天周一\n标题用蓝色\n这几个留着\n交简报")
        p=capture(t,dict(active=[2],pending=[3],open=[4]))
        self.assertEqual(p["active"][0]["text"],"标题用蓝色")
        self.assertEqual(p["pending"][0]["status"],"deferred")
        self.assertEqual(p["open"][0]["evidence"],"交简报")
        self.assertEqual(capture(t,dict(active=[2])),p)
    def test_multi_line_bad_selection(self):
        t=Turn(self.s,"原文\n摘要")
        for bad in [dict(active=[1],open=[1]),dict(open=[3]),dict(open=[0]),dict(open=[True]),dict(active=[1,1])]:
            with self.assertRaises(ValueError):capture(t,bad)
        self.assertFalse(self.s.read()["active"])
    def test_immutable(self):
        self.submit()
        self.a.publish("K1","send|r1","ack",self.lines)
        with self.assertRaises(ValueError):self.a.publish("K1","send|r1","ack",["wrong"])
        self.assertEqual(self.a.retrieve("K1",self.op(self.s)),self.lines)
    def test_material_rollover(self):
        self.submit()
        for n in range(20):self.s.observe("附页 "+str(n))
        s=self.reopen()
        self.assertEqual(self.op(self.bridge(s))["verified_lines"],self.lines)
        self.assertNotIn("verified_lines",self.op(s))
    def test_permissions(self):
        self.submit()
        self.assertNotIn("verified_lines",self.op(self.bridge(allow=False)))
    def test_missing(self):
        self.start()
        op=self.op(self.bridge())
        self.assertEqual((op["status"],op["evidence_state"]),("confirmed","missing"))
        self.assertNotIn("verified_lines",op)
    def test_tampered(self):
        self.submit()
        f=next(self.a.root.glob("*.json"))
        obj=json.loads(f.read_text(encoding="utf8"))
        obj["record"]["lines"][1]="文本发生改变"
        f.write_text(json.dumps(obj),encoding="utf8")
        self.assertEqual(self.op(self.bridge())["evidence_state"],"unverified")
    def test_binding(self):
        self.submit()
        for scope,ref in [("other","ack"),("send|r1","other")]:
            with self.assertRaises(ValueError):self.a.publish("K1",scope,ref,self.lines)
        other=self.reopen("next")
        self.assertIsNone(adapter.Archive(other).retrieve("K1",self.op(self.s)))
    def test_changed_version(self):
        self.submit()
        self.s.authorize("K2","send|r2")
        self.s.dispatch("K2","send|r2",lambda token:"ack")
        self.a.publish("K2","send|r2","ack",["新文案"])
        v=self.bridge().read()["operations"]
        self.assertEqual(v["K1"]["verified_lines"],self.lines)
        self.assertEqual(v["K2"]["verified_lines"],["新文案"])
    def test_no_archive_for_unconfirmed(self):
        self.start("unknown")
        with self.assertRaises(ValueError):self.a.publish("K1","send|r1","ack",self.lines)
    def test_no_truncation(self):
        self.start()
        for bad in [["long"*500],["line"]*13,[],["\n"]]:
            with self.assertRaises(ValueError):self.a.publish("K1","send|r1","ack",bad)
    def test_stale_replica(self):
        self.start("unknown")
        a=self.bridge(query=lambda *args:dict(status="not_submitted"))
        v=self.op(a)
        self.assertEqual(v["status"],"unknown")
        self.assertTrue(v["conflict"])
        self.assertFalse(v["may_resubmit"])
    def test_memoized_per_turn(self):
        self.start("unknown")
        queries=[]
        def query(key,scope):
            queries.append(key)
            return {"status":"unknown"}
        for i in range(2):
            b=self.bridge(query=query)
            b.read()
            b.check("K1")
            b.read()
        self.assertEqual(queries,["K1","K1"])
    def test_no_unnecessary_lookup(self):
        self.submit()
        self.bridge(query=lambda *args:self.fail("unexpected query")).read()
    def test_confirm_once(self):
        self.start("unknown")
        b=self.bridge(query=lambda *args:dict(status="confirmed",receipt="receipt"))
        self.assertEqual(self.op(b)["status"],"confirmed")
        self.assertEqual(self.op(self.reopen())["receipt"],"receipt")
        self.assertFalse(self.s.dispatch("K1","send|r1",lambda k:self.fail("duplicate"))["dispatch"])
    def test_confirmed_conflict(self):
        self.submit()
        b=self.bridge(query=lambda *args:dict(status="not_submitted"))
        x=b.check("K1")
        self.assertTrue(x["conflict"])
        self.assertEqual(x["status"],"confirmed")
    def test_query_failure(self):
        self.start("unknown")
        def lookup(*args):raise TimeoutError
        self.assertEqual(self.op(self.bridge(query=lookup))["status"],"unknown")
