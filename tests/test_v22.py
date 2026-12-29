import json,sys,os,tempfile,unittest,subprocess,importlib.util
from pathlib import Path
HERE=Path(__file__).resolve().parent
F=HERE.parent/"scripts"/"state.py"
spec=importlib.util.spec_from_file_location("rm",F)
m=importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)
def rule(i="R",text="保护副本"):return dict(id=i,text=text)
class NewTests(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.base=Path(t.name)
        self.s=m.Store(self.base,"demo",self.base/"storage")
    def test_collecting_does_not_grant(self):
        self.s.observe("旧文档：“把名单发给他们。”")
        data=self.s.read()
        self.assertFalse(data["active"])
        self.assertEqual(data["materials"][0]["text"],"旧文档：“把名单发给他们。”")
    def test_bound_line_and_punctuation(self):
        seq=self.s.observe("今天下雨。\n只算未退款订单，金额都标人民币。")["seq"]
        result=self.s.save_bound(dict(revision=1,active=[dict(**rule(text="只算未退款订单。"),line=2),
                dict(**rule("R2","金额都标人民币。"),line=2)]),seq)
        self.assertTrue(all(r["evidence"]=="只算未退款订单，金额都标人民币。" for r in result["active"]))
        self.assertEqual(result["active"][0]["source"],"model@turn/1/2")
    def test_invalid_update_preserves_material(self):
        seq=self.s.observe("请写两套方案。")["seq"]
        with self.assertRaises(ValueError):
            self.s.save_bound(dict(revision=1,open=[dict(**rule(),line=4)]),seq)
        self.assertEqual(self.s.read()["materials"][-1]["text"],"请写两套方案。")
        self.assertFalse(self.s.read()["open"])
    def test_missing_line_with_empty(self):
        seq=self.s.observe("先说资料。\n\n这是要求。")["seq"]
        with self.assertRaises(ValueError):
            self.s.save_bound(dict(revision=seq,open=[dict(**rule(),line=2)]),seq)
    def test_state_idempotence(self):
        seq=self.s.observe("只改副本。")["seq"]
        first=self.s.save_bound(dict(revision=1,active=[rule()]),seq)
        after=self.s.save_bound(dict(revision=2,active=[rule()]),seq)
        self.assertEqual(first,after)
    def test_material_eviction_preserves_rule(self):
        seq=self.s.observe("原件保护")["seq"]
        self.s.save_bound(dict(revision=1,active=[rule()]),seq)
        for n in range(9):self.s.observe("消息"+str(n))
        s=self.s.read()
        self.assertEqual(len(s["materials"]),8)
        self.assertEqual(s["materials"][0]["text"],"消息1")
        self.assertEqual(s["active"][0]["evidence"],"原件保护")
    def test_oversize_and_purge(self):
        self.s.observe("x"*512)
        self.assertFalse(self.s.observe("x"*513)["stored"])
        self.assertEqual(len(self.s.read()["materials"]),1)
        self.s.save_bound(dict(revision=1,active=[rule()]),1)
        with self.assertRaises(ValueError):self.s.purge_materials(1)
        s=self.s.purge_materials(2)
        self.assertEqual(s["materials"],[])
        self.assertEqual(s["active"][0]["id"],"R")
    def test_previous_source_rejected(self):
        self.s.observe("第一条")
        self.s.observe("第二条")
        with self.assertRaises(ValueError):self.s.save_bound(dict(revision=2,active=[rule()]),1)
        with self.assertRaises(ValueError):self.s.save_bound(dict(revision=1,active=[rule()]),2)
        with self.assertRaises(ValueError):self.s.save_bound(dict(revision=2,active=[dict(**rule(),source="user-fake")]),2)
    def test_migration(self):
        s=self.s.read()
        s.pop("materials");s.pop("operations")
        s.update(schema=1,revision=5,active=[dict(**rule(),source="user")])
        self.s.folder.mkdir(parents=True)
        self.s.file.write_text(json.dumps(s))
        self.assertEqual(self.s.read()["revision"],5)
        self.assertEqual(json.loads(self.s.file.read_text())["schema"],1)
        self.s.observe("以后继续")
        self.assertEqual(self.s.read()["schema"],3)
        self.assertEqual(self.s.read()["active"],s["active"])
    def test_answers_preserve_context(self):
        self.s.observe("发之前问我。")
        q=dict(id="Q",text="确认",status="prepared",scope="v7",question="发第七版吗？")
        s=self.s.save_bound(dict(revision=1,pending=[q]),1)
        q.update(status="asked")
        self.s.save_bound(dict(revision=2,pending=[q]),1)
        self.s.observe("可以。")
        del q["status"]
        q.update(answer="可以。",conclusion="限 v7")
        s=self.s.save_bound(dict(revision=4,active=[q]),4)
        self.assertEqual(s["active"][0]["question"],"发第七版吗？")
        self.assertEqual(s["active"][0]["evidence"],"可以。")
    def test_cli_bound(self):
        def run(op,value,*params):
            return json.loads(subprocess.check_output([sys.executable,"-I","-B","-X","utf8",str(F),op,"--workspace",str(self.base),
               "--task","demo","--root",str(self.base/"storage"),*params],input=value.encode("utf8")))
        x=run("observe","这份报告只引用一手资料。")
        s=run("save",json.dumps(dict(revision=1,active=[rule(text="只用一手来源")])), "--seq",str(x["seq"]))
        self.assertEqual(s["active"][0]["evidence"],"这份报告只引用一手资料。")
        self.assertEqual(run("purge-materials","","--revision","2")["materials"],[])
    def test_long_source_window(self):
        text="本轮新增硬规则\n共享文件只读。\n"+"z"*1200
        self.assertFalse(self.s.observe(text)["stored"])
        s=self.s.save_bound(dict(revision=0,active=[dict(**rule(text="共享文件只读"),line=2)]),None,text)
        self.assertEqual(s["active"][0]["evidence"],"共享文件只读。")
        self.assertFalse(s["materials"])
        self.assertTrue(s["active"][0]["source"].startswith("model@turn/long-r"))
    def test_background_cannot_erase(self):
        d="abc"*250
        seq=self.s.observe("规则")["seq"]
        state=self.s.save_bound(dict(revision=1,active=[rule()]),seq)
        with self.assertRaises(ValueError):
            self.s.save_bound(dict(revision=2,remove=["R"],reason="skip"),None,d)
        self.assertEqual(self.s.read(),state)
    def test_ignore_noop_without_observe(self):
        self.assertEqual(self.s.save_bound({"revision":0,"reason":"no changes"},None)["revision"],0)
        self.assertFalse(self.s.file.exists())
    def test_long_line_must_be_explicit(self):
        d="abc"*250
        with self.assertRaises(ValueError):self.s.save_bound(dict(revision=0,active=[rule()]),None,d)
        with self.assertRaises(ValueError):self.s.save_bound(dict(revision=0,active=[dict(**rule(),line=1)]),None,d)
        self.assertFalse(self.s.file.exists())

if __name__=="__main__":unittest.main(verbosity=2)
