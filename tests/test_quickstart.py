"""Exercise fresh sessions through the installed public entry point, no plugins required."""
from pathlib import Path
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest

ENTRY = Path(__file__).resolve().parents[1] / "scripts" / "memory.py"
spec = importlib.util.spec_from_file_location("memory", ENTRY)
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)


class QuickStart(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "项目 甲"
        self.path.mkdir()
        self.root = Path(tmp.name)/"data"
        self.a = m.Project(self.path, self.root, "chat-a")
        self.b = m.Project(self.path, self.root, "chat-b")

    def cli(self, thread, action, data=None):
        env = dict(os.environ, CODEX_THREAD_ID=thread, LOCALAPPDATA=str(self.root))
        r = subprocess.run([sys.executable,"-I","-B","-X","utf8",str(ENTRY),action],
                           cwd=self.path,env=env,capture_output=True,encoding="utf8",timeout=15,
                           input=json.dumps(data,ensure_ascii=False))
        self.assertEqual(r.returncode,0,r.stdout+r.stderr)
        return json.loads(r.stdout)

    def test_new_session_uses_same_file(self):
        self.assertEqual(self.cli("a","read")["status"],"unbound")
        self.assertFalse(self.root.exists())
        note=self.cli("a","save",{"active":["只改副本。"],"open":["提交清单。"]})
        resumed=self.cli("b","resume")
        self.assertEqual(note["task"],resumed["task"])
        self.assertEqual(resumed["active"][0]["text"],"只改副本。")
        done=self.cli("b","save",dict(revision=resumed["revision"],done=[resumed["open"][0]["id"]],quote="清单已验收。"))
        self.assertFalse(done["open"])
        self.assertEqual(self.cli("a","read")["active"],note["active"])

    def test_same_chat_separate_task(self):
        first=self.a.use("save",dict(open=["A"]))
        second=self.a.use("new",dict(open=["B"]))
        self.assertNotEqual(first["task"],second["task"])
        self.assertEqual(self.b.use("resume")["status"],"choose")
        self.assertIsNone(self.b.current())
        self.assertEqual(self.b.use("resume",key=first["task"])["open"][0]["text"],"A")
        self.assertEqual(self.a.use("read")["open"][0]["text"],"B")

    def test_isolation(self):
        self.a.use("save",dict(active=["A"]))
        other=m.Project(self.path.parent,self.root,"chat-a")
        self.assertEqual(other.use("resume")["status"],"missing")

    def test_parallel_edits(self):
        first=self.a.use("save",dict(active=["A"]))
        self.b.use("resume")
        self.a.use("save",dict(active=["C"]))
        with self.assertRaises(ValueError):
            self.b.use("save",dict(revision=first["revision"],quote="Cancel A",revoke=["r1_1"]))

    def test_exact_duplicate_is_noop(self):
        p=dict(active=["R","R"],open=["D"])
        s=self.a.use("save",p)
        self.assertEqual(len(s["active"]),1)
        self.assertEqual(self.a.use("save",p)["revision"],s["revision"])

    def test_precise_change(self):
        s=self.a.use("save",dict(active=["blue"],pending=["which folder?"]))
        self.a.use("save",dict(revision=s["revision"],replace={"r1_1":"green"},quote="now green"))
        s=self.a.use("save",dict(revision=2,revoke=["p1_1"],active=["test only"],quote="test only"))
        self.assertEqual([r["text"] for r in s["active"]],["green","test only"])
        self.assertFalse(s["pending"])
        self.assertEqual(self.a.current().read()["materials"][-1]["text"],"test only")

    def test_delivery_cannot_remove_rule(self):
        self.a.use("save",dict(active=["no upload"]))
        with self.assertRaises(ValueError):
            self.a.use("save",dict(revision=1,done=["r1_1"],quote="accepted"))
        self.assertEqual(self.a.use("read")["revision"],1)

    def test_receipt_binding_across_sessions(self):
        self.a.use("save",dict(active=["once"]))
        args=dict(kind="archive",target="D",version="v3",quote="Archive D v3.")
        k=self.a.use("begin",args)
        self.b.use("resume")
        self.assertFalse(self.b.use("begin",args)["proceed"])
        pending=self.b.use("read")
        with self.assertRaises(ValueError):
            self.b.use("save",dict(revision=pending["revision"],done=[pending["open"][0]["id"]],quote="done"))
        event=dict(key=k["key"],result=dict(status="confirmed",receipt="receipt-3"))
        self.assertFalse(self.b.use("settle",event)["remaining"])
        self.assertFalse(self.a.use("begin",args)["proceed"])

    def test_no_automatic_new_attempt(self):
        with self.assertRaises(ValueError):
            self.a.use("begin",dict(kind="send",target="book"))
        self.assertEqual(self.a.use("list")["candidates"],[])

    def test_bad_batch_retained(self):
        self.a.use("save",dict(open=["draft"]))
        with self.assertRaises(ValueError):
            self.a.use("collect",dict(source="one\ntwo",items=[]))
        self.assertEqual(self.a.use("read")["pending"][0]["text"],"one\ntwo")

    def test_damaged_binding_is_not_a_new_task(self):
        self.a.use("save",dict(active=["old"]))
        self.a.pin.write_text("invalid/task",encoding="utf8")
        with self.assertRaises(ValueError):self.a.use("save",dict(active=["other"]))
        self.assertEqual(len(self.a.catalog()),1)


if __name__ == "__main__":
    unittest.main()
