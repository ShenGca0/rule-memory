"""Regression cases for persistent tasks, exercised offline in isolated workspaces."""
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import uuid
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
spec = importlib.util.spec_from_file_location("memory", SCRIPTS / "memory.py")
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)
local = m.load("local")
hint = m.load("resume_hint")


class Edges(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name)
        self.storage = self.path / "data"
        self.thread = str(uuid.uuid4())
        self.p = m.Project(self.path, self.storage, self.thread)
        self.initial = self.p.use("save", dict(active=["归档用 PDF。", "正文用黑色。"], open=["前言", "摘要"]))
        self.s = self.p.current()
        self.job = dict(kind="archive", target="memo", version="v7", recipient="", quote="Archive memo v7.")

    def cli(self, script, args, data=b""):
        return subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", str(SCRIPTS / script),
                               "--workspace",str(self.path),"--root",str(self.storage),*args],
                              input=data,capture_output=True,timeout=12,
                              env=dict(os.environ, CODEX_THREAD_ID=self.thread))

    def test_batch_blank_lines_preserve_source_line(self):
        data = dict(source="仅发布预览。\n\n范围待定。",items=[
            dict(quote="范围",mark="待定"),dict(quote="预览",mark="明确")])
        saved = self.p.use("collect",data)
        self.assertEqual(saved["pending"][0]["text"],"范围待定。")
        self.assertEqual(saved["active"][-1]["text"],"仅发布预览。")

    def test_duplicates_require_explicit_line_and_agreement(self):
        data = dict(source="原件只读。\n原件只读。",items=[
            dict(line=1,quote="原件",mark="明确"),dict(line=2,quote="原件",mark="待定")])
        with self.assertRaises(ValueError):
            self.p.use("collect",data)
        self.assertEqual(len(self.s.read()["pending"]),1)
        data["items"][1]["mark"]="明确"
        s = self.p.use("collect",data)
        self.assertFalse(s["pending"])
        self.assertEqual([r["text"] for r in s["active"]].count("原件只读。"),1)

    def test_failed_batch_retry_is_read_only_and_can_be_retired(self):
        payload = dict(source="不能发。\n不能发。",items=[])
        with self.assertRaises(ValueError):
            self.p.use("collect",payload)
        s = self.s.read()
        with self.assertRaises(ValueError):
            self.p.use("collect",payload)
        self.assertEqual(self.s.read(),s)
        r = self.p.use("revoke",dict(revision=s["revision"],revoke=[s["pending"][0]["id"]],
                                    quote="撤销这批误录的原话。"))
        self.assertFalse(r["pending"])

    def test_collected_items_remain_editable(self):
        s = self.p.use("collect",dict(source="用灰纸。",items=[dict(quote="灰纸",mark="明确")]))
        key = s["active"][-1]["id"]
        a = self.p.use("replace",dict(revision=s["revision"],replace={key:"用白纸。"},quote="用白纸。"))
        self.assertEqual(a["active"][-1]["text"],"用白纸。")
        b = self.p.use("revoke",dict(revision=a["revision"],revoke=[key],quote="不限制纸张。"))
        self.assertEqual(b["active"],self.initial["active"])

    def test_symlink_not_followed(self):
        other = self.path / "external.json"
        self.s.file.rename(other)
        try:
            self.s.file.symlink_to(other)
        except OSError as exc:
            self.skipTest(str(exc))
        with self.assertRaises(ValueError):
            self.s.read()

    def test_success_with_null_error(self):
        k = self.p.use("begin",self.job)["key"]
        out = self.p.use("settle",dict(key=k,result=dict(receipt="received-1",status="confirmed",error=None)))
        self.assertTrue(out["result"]["changed"])
        self.assertEqual(out["remaining"],self.initial["open"])

    def test_numbered_null_error(self):
        local.note(self.s,"reserve","N1",scope="only")
        self.assertEqual(local.note(self.s,"settle","N1",proof=dict(status="confirmed",receipt="R",error=None))["status"],"confirmed")

    def test_numbered_checks_receipt_binding(self):
        local.note(self.s,"reserve","N1",scope="only")
        for field in ["task","workspace","key","scope"]:
            with self.subTest(field=field), self.assertRaises(ValueError):
                local.note(self.s,"settle","N1",proof=dict(status="confirmed",receipt="R",**{field:"wrong"}))

    def test_numbered_repeat_does_not_reuse_receipt(self):
        proof=dict(status="confirmed",receipt="one")
        local.note(self.s,"reserve","N1",scope="only")
        local.note(self.s,"settle","N1",proof=proof)
        local.note(self.s,"reserve","N2",scope="only",repeat_of="N1")
        with self.assertRaises(ValueError):
            local.note(self.s,"settle","N2",proof=proof)

    def test_version_must_match_whole_identifier(self):
        self.p.use("begin",self.job)
        for quote in ["批准 v8.1","批准 v8-draft","批准 beta.v8","批准 old-v8"]:
            with self.subTest(quote=quote),self.assertRaises(ValueError):
                self.p.use("begin",dict(self.job,version="v8",quote="memo "+quote))
        ok=self.p.use("begin",dict(self.job,version="v8",quote="I confirm memo v8."))
        self.assertTrue(ok["proceed"])

    def test_hook_follows_explicit_binding(self):
        other = str(uuid.uuid4())
        project = m.Project(self.path,self.storage,other)
        project.resume()
        evt = dict(source="compact",session_id=other,cwd=str(self.path))
        self.assertIn(self.thread, json.dumps(hint.hint(evt,self.path,self.storage)))
        new = project.use("new",dict(open=["另一件事"]))
        msg=json.dumps(hint.hint(evt,self.path,self.storage),ensure_ascii=False)
        self.assertIn(new["task"],msg)
        self.assertNotIn("另一件事",msg)

    def test_hook_handles_bom_and_malformed_input(self):
        event=dict(source="compact",session_id=self.thread,cwd=str(self.path))
        out=self.cli("resume_hint.py",[],json.dumps(event).encode("utf-8-sig"))
        self.assertEqual(out.returncode,0)
        self.assertIn(self.thread,out.stdout.decode("utf8"))
        for raw in (b"[]",b"null",b"broken",b"\xff",b""):
            bad=self.cli("resume_hint.py",[],raw)
            self.assertEqual((bad.stdout,bad.stderr),(b"",b""))

    def test_replacement_strip_and_collision(self):
        for text in (" 归档用 PDF。 "," 正文用黑色。 "):
            with self.subTest(text=text),self.assertRaises(ValueError):
                self.p.use("replace",dict(revision=1,replace={"r1_1":text},quote="更新"))
        result=self.p.use("replace",dict(revision=1,replace={"r1_1":" 只交图片。 "},quote="只交图片。"))
        self.assertEqual(result["active"][0]["text"],"只交图片。")

    def test_bulk_acceptance_needs_distinguishable_evidence(self):
        for part in ["。","同意"]:
            with self.subTest(part=part),self.assertRaises(ValueError):
                self.p.use("done",dict(revision=1,done={"t1_1":part,"t1_2":part},quote="同意。"))

    def test_empty_acceptance_map_noop(self):
        self.assertEqual(self.p.use("save",dict(done={}))["revision"],1)

    def test_cross_area_topic_requires_resolution(self):
        s=self.p.use("save",dict(pending=[dict(topic="封面/纸张",text="这事再议。")]))
        item=dict(topic="封面/纸张",text="用铜版纸。")
        with self.assertRaises(ValueError):
            self.p.use("save",dict(active=[item]))
        t=self.p.use("save",dict(active=[item],revision=s["revision"],quote="用铜版纸。",revoke=[s["pending"][0]["id"]]))
        self.assertFalse(t["pending"])

    def test_invalid_primary_id_falls_back(self):
        with patch.dict(os.environ,dict(CODEX_THREAD_ID="bad:id",CODEX_SESSION_ID=self.thread),clear=True):
            self.assertEqual(m.Project(self.path,self.storage).thread,self.thread)

    def test_terminal_explicit_session_separation(self):
        with patch.dict(os.environ,dict(RULE_MEMORY_SESSION="night-a"),clear=True):
            a=m.Project(self.path,self.storage)
            a.resume(self.thread)
        with patch.dict(os.environ,dict(RULE_MEMORY_SESSION="night-b"),clear=True):
            b=m.Project(self.path,self.storage)
            b.use("new",dict(active=["B"]))
        self.assertEqual(a.use("read")["task"],self.thread)
        self.assertNotEqual(a.pin,b.pin)

    def test_broken_candidate_cannot_force_wrong_restore(self):
        (self.s.folder/"task-damaged.json").write_bytes(b"{")
        fresh=m.Project(self.path,self.storage,"no-prior")
        listing=fresh.use("list")
        self.assertEqual(len(listing["candidates"]),1)
        self.assertTrue(listing["unreadable"])
        self.assertNotEqual(fresh.resume()["status"],"restored")
        self.assertIsNone(fresh.current())
        self.assertEqual(fresh.resume(self.thread)["task"],self.thread)

    def test_limit_checked_at_cli_boundary(self):
        raw=b'{"kind":"archive","target":"large"}'+b' '*m.state.LIMIT
        f=self.path/"large.json"
        f.write_bytes(raw)
        for script,op in [("once.py","begin"),("local.py","collect")]:
            out=self.cli(script,[op,"--task",self.thread,"--input",str(f)])
            self.assertEqual(out.returncode,2)
            self.assertIn("too large",out.stdout.decode("utf8"))
        self.assertNotIn("local",self.s.read())

    def test_near_limit_short_deletion(self):
        records=[dict(id=f"K{i}",text="x"*3500,source="user") for i in range(36)]
        s=self.s.patch(dict(revision=1,active=records))
        extra=m.state.LIMIT-self.s.file.stat().st_size-400
        self.assertTrue(10<extra<=4000)
        s=self.s.patch(dict(revision=s["revision"],active=[dict(id="Kx",text="y"*extra,source="user")]))
        self.assertLess(m.state.LIMIT-self.s.file.stat().st_size,500)
        out=self.p.use("done",dict(revision=s["revision"],done=["t1_1"],quote="同意"*200))
        self.assertEqual(out["active"],s["active"])
        self.assertEqual(out["open"],s["open"][1:])
        self.assertLessEqual(self.s.file.stat().st_size,m.state.LIMIT)

if __name__=="__main__":
    unittest.main()
