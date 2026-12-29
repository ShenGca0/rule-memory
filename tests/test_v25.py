"""Local contract tests for the shipped advisory notebook and acknowledgement path."""
import json, subprocess, sys, unittest, tempfile, importlib.util
from pathlib import Path
root=Path(__file__).resolve().parent.parent/"scripts"
def load(name):
    spec=importlib.util.spec_from_file_location(name,root/(name+".py"))
    m=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m
local=load("local")
bridge=load("bridge")
proof={"status":"confirmed","receipt":"r001"}

class Journal(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir=tmp.name
        self.s=self.reopen()
    def reopen(self,task="a"):
        return local.state.Store(self.dir,task,self.dir)
    def reserve(self):
        return local.note(self.s,"reserve","K1",scope="save|item|v3")
    def settle(self):
        return local.note(self.s,"settle","K1",proof=proof)
    def seed(self):
        data=self.s.patch(dict(revision=0,active=[dict(id="R",text="只改副本",source="prior")],
            pending=[dict(id="P",text="哪项",status="deferred",source="prior")],
            open=[dict(id="W",text="K1 / save|item|v3",status="todo",source="work-order"),
                dict(id="D",text="短稿",scope="text",status="todo",source="prior"),
                dict(id="U",text="未回执",scope="text",status="unknown",source="prior")]))
        return data
    def test_first_decision_and_reopen(self):
        out=self.reserve()
        self.assertTrue(out["proceed"])
        self.assertNotIn("status",out)
        self.assertEqual(self.reopen().read()["local"]["K1"]["status"],"unknown")
        self.assertFalse(local.note(self.reopen(),"reserve","K1")["proceed"])
    def test_settle_can_not_grant(self):
        self.reserve()
        self.assertFalse(self.settle()["proceed"])
        self.assertFalse(self.reserve()["proceed"])
        self.assertFalse(self.reopen().read()["operations"])
    def test_exact_terminal(self):
        self.seed()
        self.reserve()
        self.settle()
        self.assertEqual([o["id"] for o in self.reopen().read()["open"]],["D","U"])
    def test_reject_unconfirmed(self):
        self.seed()
        self.reserve()
        before=self.s.file.read_bytes()
        for p in [None,"回执暂不可用",{},dict(status="unknown",detail="已受理"),
                  dict(status="pending",receipt="temp"),dict(status="confirmed",receipt=""),
                  dict(status="confirmed",error="unreliable",receipt="temp")]:
            with self.assertRaises(ValueError):local.note(self.s,"settle","K1",proof=p)
            self.assertEqual(before,self.s.file.read_bytes())
    def test_other_grant_requires_ack(self):
        self.reserve()
        with self.assertRaises(ValueError):local.note(self.s,"reserve","K2",scope="save|item|v3",repeat_of="K1")
        self.settle()
        with self.assertRaises(ValueError):local.note(self.s,"reserve","K2",scope="save|item|v3")
        self.assertTrue(local.note(self.s,"reserve","K2",scope="save|item|v3",repeat_of="K1")["proceed"])
    def test_no_receipt_substitution(self):
        self.reserve()
        self.settle()
        with self.assertRaises(ValueError):local.note(self.s,"settle","K1",proof=dict(proof,receipt="diff"))
    def test_no_scope_switch(self):
        self.reserve()
        with self.assertRaises(ValueError):local.note(self.s,"reserve","K1",scope="save|item|v4")
    def test_fail_if_unknown_order(self):
        with self.assertRaises(ValueError):self.settle()
        with self.assertRaises(ValueError):local.note(self.s,"reserve","K1")
    def test_host_is_separate(self):
        self.s.authorize("K1","save|item|v3")
        with self.assertRaises(ValueError):self.reserve()
        with self.assertRaises(ValueError):local.note(self.s,"reserve","K2",scope="save|item|v3")
    def test_reverse_switch(self):
        self.reserve()
        with self.assertRaises(ValueError):self.s.authorize("A","save|item|v3")
    def test_old_turn_stale(self):
        t=load("turn").Turn(self.s,"调整色调")
        self.reserve()
        with self.assertRaises(ValueError):t.save({"active":[dict(id="r",text="色调")]})
    def test_different_task(self):
        self.reserve()
        self.assertNotIn("local",self.reopen("b").read())
    def test_ack_good(self):
        self.seed()
        self.s.observe("短稿收到，确认验收")
        out=local.acknowledge(self.s,2,["D"],"短稿收到，确认验收")
        self.assertEqual([i["id"] for i in out["open"]],["W","U"])
        self.assertTrue(out["active"] and out["pending"])
    def test_ack_invalid(self):
        self.seed()
        self.s.observe("确认短稿")
        before=self.s.file.read_bytes()
        for ids in [["D","W"],["U"],["P"],["R"],["R1"],["D","D"],[]]:
            with self.assertRaises(ValueError):local.acknowledge(self.s,2,ids,"确认短稿")
        self.assertEqual(self.s.file.read_bytes(),before)
    def test_ack_wrong_source(self):
        self.seed()
        self.s.observe("确认短稿")
        with self.assertRaises(ValueError):local.acknowledge(self.s,1,["D"],"确认短稿")
        with self.assertRaises(ValueError):local.acknowledge(self.s,2,["D"],"短稿")
    def test_ledger_preserved_when_purging(self):
        self.reserve()
        self.s.observe("x")
        self.s.purge_materials(2)
        self.assertFalse(self.reserve()["proceed"])
    def test_lock(self):
        self.s.folder.mkdir()
        self.s.file.with_suffix(".lock").touch()
        with self.assertRaises(ValueError):self.reserve()
    def test_no_change_on_corruption(self):
        self.reserve()
        data=self.s.read()
        data["local"]["K1"]["receipt"]="bad"
        self.s.file.write_text(json.dumps(data),encoding="utf-8")
        with self.assertRaises(ValueError):self.reserve()
    def test_bulk(self):
        out=local.collect(self.s,"本阶段只用蓝色。\n天气不错。\n旧的那份先不要动。",[1],[3])
        self.assertEqual(out["active"][0]["text"],"本阶段只用蓝色。")
        self.assertEqual(out["pending"][0]["text"],"旧的那份先不要动。")
        self.assertFalse(out["open"])
    def test_ready(self):
        self.s.authorize("A","save")
        self.s.authorize("B","review",requires=["A"])
        b=bridge.Bridge(self.s,lambda *_:dict(status="not_submitted"))
        self.assertTrue(b.check("A")["first_submission_allowed"])
        self.assertFalse(b.check("B")["first_submission_allowed"])
        self.assertFalse(bridge.Bridge(self.s,lambda *_:proof).check("A")["first_submission_allowed"])
    def test_advisory_readout(self):
        self.reserve()
        self.settle()
        obj=load("readout").inspect_order(self.s,"K1",include_original=True)
        self.assertEqual(obj["source"],"local_advisory")
        self.assertEqual(obj["status"],"confirmed")
        self.assertIsNone(obj["lines"])
        self.assertFalse(obj["may_resubmit"])
    def test_cli(self):
        def run(*args,stdin=None):
            output=subprocess.check_output([sys.executable,"-I","-B","-X","utf8",str(root/"local.py"),*args,
                "--workspace",self.dir,"--task","a","--root",self.dir],input=stdin)
            return json.loads(output)
        self.assertTrue(run("reserve","--key","K1","--scope","demo")["proceed"])
        self.assertFalse(run("settle","--key","K1",stdin=json.dumps(proof).encode())["proceed"])
        self.assertFalse(run("reserve","--key","K1")["proceed"])
        self.assertEqual(run("read")["local"]["K1"]["receipt"],"r001")
if __name__=="__main__":unittest.main()
