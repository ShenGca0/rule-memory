"""Long-task failure cases, independent of external services or conversation history."""
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ENTRY = Path(__file__).resolve().parents[1] / "scripts" / "memory.py"
spec = importlib.util.spec_from_file_location("memory", ENTRY)
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)


class ContinuedProject(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)
        self.a = m.Project(self.path, self.path / "data", "first")
        self.b = m.Project(self.path, self.path / "data", "second")
        self.initial = self.a.use("save", {
            "active":[{"topic":"正文/字色","text":"正文用深蓝。"}, "照片只读。"],
            "pending":[{"topic":"图例/暂缓","text":"部分图例先不改。"}],
            "open":["交导语。","交尾注。"]
        })
        self.fields = dict(kind="send", target="通知单", version="v8", recipient="小张")
        self.grant = dict(self.fields,quote="通知单 v8 发给小张。")

    def confirm(self, key, receipt="ack-1"):
        return self.a.use("settle", dict(key=key,result={"status":"confirmed","receipt":receipt}))

    def test_pending_reword_does_not_create_another_issue(self):
        self.b.use("resume")
        for i in range(50):
            with self.assertRaisesRegex(ValueError, "p1_1"):
                self.b.use("save", {"pending":[{"topic":"图例/暂缓","text":f"图例待定 {i}"}]})
        self.assertEqual(self.b.use("read")["pending"], self.initial["pending"])
        self.assertEqual(self.b.use("read")["revision"], 1)

    def test_switch_rule_by_stable_id_and_keep_other_rules(self):
        with self.assertRaisesRegex(ValueError, "r1_1"):
            self.a.use("save", {"active":[{"topic":"正文/字色","text":"正文换成黑色。"}]})
        obj = self.a.use("replace", dict(revision=1,replace={"r1_1":"正文换成黑色。"},quote="正文换成黑色。"))
        self.assertEqual([r["text"] for r in obj["active"]], ["正文换成黑色。","照片只读。"])
        self.assertEqual(obj["active"][0]["scope"], "topic:正文/字色")
        self.assertEqual(self.b.resume()["active"], obj["active"])

    def test_different_rule_for_another_object(self):
        s = self.a.use("save", {"active":[{"topic":"图片/字色","text":"图片用白色。"}]})
        self.assertEqual(len(s["active"]), 3)
        self.assertEqual(self.a.use("save", {"active":[{"topic":"正文/字色","text":"正文用深蓝。"}]})["revision"],2)

    def test_do_not_erase_other_edits_on_conflict(self):
        with self.assertRaises(ValueError):
            self.a.use("save", {"revision":1,"quote":"暂停解除","revoke":["p1_1"],
                                "active":[{"topic":"正文/字色","text":"正文换成黑色。"}]})
        self.assertEqual(self.a.use("read")["pending"],self.initial["pending"])

    def test_one_step_clarification_and_new_ambiguity(self):
        out = self.a.use("revoke", dict(revision=1,quote="撤销图例暂停，照片那边先等。",revoke=["p1_1"],
                                        pending=[{"topic":"照片/暂缓","text":"照片那边先等。"}]))
        self.assertEqual([r["scope"] for r in out["pending"]],["topic:照片/暂缓"])
        self.assertEqual(out["active"],self.initial["active"])

    def test_draft_is_not_batch_acceptance(self):
        with self.assertRaises(ValueError):
            self.a.use("save", dict(revision=1, done=["t1_1","t1_2"],quote="给我导语和尾注初稿。"))
        self.assertEqual(self.b.resume()["open"], self.initial["open"])

    def test_accept_one_and_preserve_remainder(self):
        out = self.a.use("done", dict(revision=1,done=["t1_1"],quote="导语可以，尾注待定。"))
        self.assertEqual(out["open"],self.initial["open"][1:])
        with self.assertRaises(ValueError):
            self.a.use("done",dict(revision=1,done=["t1_2"],quote="尾注也验收。"))

    def test_batch_needs_an_excerpt_for_each_id(self):
        data=dict(revision=1,quote="导语通过，尾注通过。",done={"t1_1":"导语通过","t1_2":"尾注通过"})
        with self.assertRaises(ValueError):
            self.a.use("done",dict(data,quote="尾注通过。"))
        with self.assertRaises(ValueError):
            self.a.use("done",data,user_text="我没有验收。")
        self.assertFalse(self.a.use("done",data,user_text=data["quote"])["open"])

    def test_repeat_reuses_the_original_fields_and_cannot_repeat_twice(self):
        first = self.a.use("begin",self.grant)
        self.confirm(first["key"])
        denied = self.a.use("begin", self.fields)
        self.assertFalse(denied["proceed"])
        self.assertIn("repeat",denied["next_step"])
        data = dict(key=first["key"],quote="原样再发一份。")
        with self.assertRaises(ValueError):
            self.a.use("repeat",dict(data,version="v8-copy"))
        with self.assertRaises(ValueError):
            self.a.use("repeat",data,user_text="继续。")
        second = self.a.use("repeat",data)
        self.assertTrue(second["proceed"])
        self.assertEqual(second["fields"],self.fields)
        self.assertFalse(self.a.use("repeat",data)["proceed"])
        with self.assertRaises(ValueError):
            self.confirm(second["key"])
        self.confirm(second["key"],"ack-2")
        self.assertFalse(self.a.use("repeat",data)["proceed"])
        self.assertEqual(len(self.a.use("read")["local"]),2)

    def test_version_drift_and_real_new_version(self):
        first = self.a.use("begin",self.grant)
        self.confirm(first["key"])
        for version,quote in [("v8-再发","再发 v8 一份"), ("v9","已批准v90"), ("v10","")]:
            with self.assertRaises(ValueError):
                self.a.use("begin",dict(self.fields,version=version,quote="通知单发给小张 "+quote))
        official = dict(self.fields,version="v9",quote="批准通知单v9发给小张一次。")
        self.assertTrue(self.a.use("begin",official,user_text=official["quote"])["proceed"])
        self.assertEqual(len(self.b.resume()["local"]),2)

    def test_unknown_cannot_be_repeated_or_confirmed_from_another_task(self):
        key=self.a.use("begin",self.grant)["key"]
        with self.assertRaises(ValueError):
            self.a.use("repeat",dict(key=key,quote="再给一份。"))
        result=self.a.resume(lookup=lambda k,s:dict(status="confirmed",receipt="other",task="foreign"))
        self.assertTrue(result["rejected"])
        self.assertEqual(result["check_receipts"],[key])
        self.assertFalse(self.b.resume()["local"][key]["receipt"])

    def test_resume_reconciles_only_matching_and_unknown_attempts(self):
        k1=self.a.use("begin",self.grant)["key"]
        k2=self.a.use("begin",dict(self.fields,target="新通知",quote="新通知 v8 发给小张。"))["key"]
        calls=[]
        def query(key,scope):
            calls.append(key)
            if key==k2:
                raise TimeoutError("not available")
            return dict(key=key,scope=scope,status="confirmed",receipt="ack")
        result=self.b.resume(lookup=query)
        self.assertEqual(calls,[k1,k2])
        self.assertEqual(result["check_receipts"],[k2])
        self.assertEqual(result["open"][:-1],self.initial["open"])
        self.assertEqual(result["open"][-1]["id"],"wait_"+k2)
        self.assertEqual(result["rejected"][0]["key"],k2)
        self.assertEqual(self.a.resume(lookup=query)["revision"],result["revision"])
        self.assertEqual(calls,[k1,k2,k2])

    def test_resume_file_cli_is_idempotent(self):
        receipt=self.a.use("begin",self.grant)
        s=self.a.current()
        proof=dict(workspace=s.workspace,task=s.task,key=receipt["key"],scope=receipt["scope"],
                   status="confirmed",receipt="mail-1")
        f=self.path/"results.json"
        f.write_text(json.dumps([proof]),encoding="utf8")
        for changed in (True,False):
            raw=subprocess.check_output([sys.executable,"-I","-B","-X","utf8",str(ENTRY),"resume",
                    "--root",str(self.path/"data"),"--input",str(f)],cwd=self.path,
                    env=dict(os.environ,CODEX_THREAD_ID="second"))
            result=json.loads(raw)
            self.assertEqual(result["updates"][0]["changed"],changed)
            self.assertNotIn("check_receipts",result)
            self.assertEqual(result["open"],self.initial["open"])

    def test_no_implicit_queries_or_file_import(self):
        key=self.a.use("begin",self.grant)["key"]
        self.assertEqual(self.b.resume()["check_receipts"],[key])
        self.assertEqual(self.b.use("read")["local"][key]["status"],"unknown")
        with self.assertRaises(ValueError):
            self.b.resume(results="nofile",lookup=lambda k,s:None)


if __name__=="__main__":
    unittest.main()
