"""Run with python -I -B -X utf8 tests/test_store.py from the bundle root."""
import json,sys,tempfile,unittest,subprocess,importlib.util,os
from pathlib import Path
from unittest.mock import patch
BASE=Path(__file__).resolve().parents[1]
FILE=BASE/"scripts"/"state.py"
spec=importlib.util.spec_from_file_location("state",FILE)
m=importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)

def rule(i="R1",text="仅限副本"):return dict(id=i,text=text,source="用户第 2 轮")
class TestStore(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.work=Path(t.name)/"workspace"
        self.work.mkdir()
        self.root=Path(t.name)/"private"
        self.store=m.Store(self.work,"test",self.root)
        self.start={"revision":0,"active":[rule()]}
    def test_new_does_not_write(self):
        self.assertEqual(self.store.read()["revision"],0)
        self.assertFalse(self.root.exists())
    def test_restart_and_isolation(self):
        s=self.store.patch(self.start)
        self.assertEqual(s,m.Store(self.work,"test",self.root).read())
        self.assertEqual(m.Store(self.work,"test2",self.root).read()["revision"],0)
        self.assertEqual(m.Store(self.work.parent,"test",self.root).read()["revision"],0)
    def test_stale_patch(self):
        s=self.store.patch(self.start)
        with self.assertRaises(ValueError):self.store.patch(self.start)
        self.assertEqual(self.store.read(),s)
    def test_keep_unrelated(self):
        self.store.patch(self.start)
        current=self.store.patch(dict(revision=1,active=[rule("R2","表格 UTF-8")]))
        self.assertEqual(len(current["active"]),2)
        after=self.store.patch(dict(revision=2,active=[rule("R2","不再输出表格")]))
        self.assertEqual(after["active"][0],rule())
    def test_reject_bad_binding(self):
        self.store.patch(self.start)
        broken=self.store.read()
        broken["task"]="other"
        self.store.file.write_text(json.dumps(broken))
        with self.assertRaises(ValueError):self.store.read()
        with self.assertRaises(ValueError):self.store.patch(self.start)
    def test_invalid_json_readonly(self):
        self.store.patch(self.start)
        self.store.file.write_bytes(b"{invalid")
        with self.assertRaises(ValueError):self.store.patch(self.start)
        self.assertEqual(self.store.file.read_bytes(),b"{invalid")
    def test_remove(self):
        self.store.patch(self.start)
        with self.assertRaises(ValueError):self.store.patch(dict(revision=1,remove=["R1"]))
        s=self.store.patch(dict(revision=1,remove=["R1"],reason="明确取消"))
        self.assertEqual(s["active"],[])
    def test_pending_and_open(self):
        q={**rule("Q1","发哪一版"),"scope":"v7","question":"发第7版吗？","status":"prepared"}
        item={**rule("D1","外发"),"status":"waiting"}
        self.store.patch(dict(revision=0,pending=[q],open=[item]))
        q["status"]="asked"
        s=self.store.patch(dict(revision=1,pending=[q]))
        self.assertEqual(s["open"],[item])
        q.pop("status")
        with self.assertRaises(ValueError):self.store.patch(dict(revision=2,active=[q]))
        answer={**q,"answer":"可以","conclusion":"仅本次 v7"}
        with self.assertRaises(ValueError):self.store.patch(dict(revision=2,active=[{**answer,"scope":"v8"}]))
        s=self.store.patch(dict(revision=2,active=[answer]))
        self.assertFalse(s["pending"])
        self.assertEqual(s["active"][0]["question"],"发第7版吗？")
        self.assertEqual(s["open"],[item])
    def test_skipped(self):
        self.store.patch(dict(revision=0,pending=[{**rule("P","范围没定"),"status":"skipped"}]))
        self.assertEqual(self.store.read()["pending"][0]["status"],"skipped")
    def test_lock_conflict(self):
        self.store.patch(self.start)
        lock=self.store.file.with_suffix(".lock")
        lock.touch()
        with self.assertRaises(ValueError):self.store.patch(dict(revision=1,active=[rule()]))
        self.assertTrue(lock.exists())
    def test_failed_replace(self):
        s=self.store.patch(self.start)
        with patch.object(m.os,"replace",side_effect=OSError("simulated interruption")):
            with self.assertRaises(OSError):self.store.patch(dict(revision=1,active=[rule("R2")]))
        self.assertEqual(self.store.read(),s)
        self.assertEqual(list(self.store.folder.iterdir()),[self.store.file])
    def test_invalid_record(self):
        cases=[dict(revision=0),dict(revision=0,active=[rule(),rule()]),
               dict(revision=0,pending=[{**rule(),"status":"asked"}]),
               dict(revision=0,open=[rule()]),dict(revision=False,active=[rule()]),
               dict(revision=0,active=[{**rule(),"answer":"可以"}]),
               dict(revision=0,active=[{**rule(),"unknown":"no"}])]
        for d in cases:
            with self.assertRaises(ValueError):self.store.patch(d)
        self.assertFalse(self.store.file.exists())
    def test_capacity(self):
        s=self.store.patch(self.start)
        with self.assertRaises(ValueError):
            self.store.patch(dict(revision=1,active=[rule("T"+str(i),"汉"*3900) for i in range(15)]))
        self.assertEqual(self.store.read(),s)
    def test_task_id(self):
        for name in ("", "../other", "X/Y","a"*65,"Z:"):
            with self.assertRaises(ValueError):m.Store(self.work,name,self.root)
    def test_cli(self):
        def run(op,payload=None):
            return subprocess.run([sys.executable,"-I","-B","-X","utf8",str(FILE),op,"--task","test",
                          "--workspace",str(self.work),"--root",str(self.root)],
                          input=payload,capture_output=True)
        body=json.dumps(self.start,ensure_ascii=False).encode("utf-8-sig")
        self.assertEqual(run("patch",body).returncode,0)
        self.assertEqual(json.loads(run("read").stdout)["active"],[rule()])
        self.assertEqual(run("patch",body).returncode,2)

    def test_no_change(self):
        s=self.store.patch(self.start)
        with self.assertRaises(ValueError):
            self.store.patch(dict(revision=1,active=[rule()]))
        self.assertEqual(s,self.store.read())
    def test_latest_evidence(self):
        a={**rule(),"evidence":"仅限副本"}
        s=self.store.patch(dict(revision=0,active=[a]),source_text="今天仅限副本。")
        with self.assertRaises(ValueError):
            self.store.patch(dict(revision=1,active=[{**a,"id":"R2"}]),source_text="新增规则是禁止外发。")
        self.assertEqual(s,self.store.read())
    def test_no_partial_commit(self):
        correct={**rule(),"evidence":"仅限副本"}
        with self.assertRaises(ValueError):
            self.store.patch(dict(revision=0,active=[correct,rule("R2")]),source_text="仅限副本")
        self.assertEqual(0,self.store.read()["revision"])
    def test_cli_evidence(self):
        change=self.work/"update.json"
        message=self.work/"message.txt"
        message.write_text("保留原件，仅限副本",encoding="utf8")
        change.write_text(json.dumps(dict(revision=0,active=[{**rule(),"evidence":"另一个任务"}])))
        cmd=[sys.executable,"-I","-B","-X","utf8",str(FILE),"patch","--task","test",
              "--workspace",str(self.work),"--root",str(self.root),"--input",str(change),"--source-file",str(message)]
        self.assertEqual(subprocess.run(cmd,capture_output=True).returncode,2)
        change.write_text(json.dumps(dict(revision=0,active=[{**rule(),"evidence":"仅限副本"}])))
        self.assertEqual(subprocess.run(cmd,capture_output=True).returncode,0)
        self.assertEqual(self.store.read()["revision"],1)

if __name__=="__main__":unittest.main(verbosity=2)
