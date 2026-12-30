"""Regression fixtures for long CLI output and scoped grants. No network."""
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


class Recovery(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)
        self.root = self.path / "tasks"
        self.p = m.Project(self.path, self.root, "case")
        self.p.use("save", {"active":["原件只读。"], "open":["交尾注。"], "pending":["一部分待定。"]})
        self.job = dict(kind="send", target="样张", version="v2", recipient="审校组")
        self.grant = dict(self.job, quote="把样张 v2 发给审校组一次。")

    def cli(self, *args, code=0, data=None, script=ENTRY):
        result = subprocess.run([sys.executable,"-I","-B","-X","utf8",str(script),*args,"--root",str(self.root)],
            cwd=self.path, env=dict(os.environ,CODEX_THREAD_ID="case"), capture_output=True,
            input=json.dumps(data).encode("utf8") if data else None)
        self.assertEqual(result.returncode,code,result.stderr[:120])
        return json.loads(result.stdout)

    def fill(self,n=120):
        return self.p.use("save",dict(active=["记录%04d "%i+"文"*26 for i in range(n)]))

    def test_no_new_scope_from_generic_continuation_or_missing_grant(self):
        for data in (self.job, dict(self.job,quote="继续处理已到期的事项。"),
                     dict(self.job,quote="把样张 v2 发给另一组。"),dict(self.job,quote="给审校组样张 v20。")):
            with self.assertRaises(ValueError):
                self.p.use("begin",data)
        self.assertEqual(self.p.use("read")["revision"],1)

    def test_no_shortcut_via_second_cli(self):
        self.assertFalse(self.cli("begin","--task","case",data=self.job,script=ENTRY.with_name("once.py"),
                                  code=2)["proceed"])

    def test_duplicate_check_without_regrant_and_no_repeat_after_shortcut(self):
        k=self.p.use("begin",self.grant)["key"]
        self.p.use("settle",dict(key=k,result=dict(status="confirmed",receipt="ack")))
        self.assertFalse(self.p.use("begin",self.job)["proceed"])
        with self.assertRaises(ValueError):
            self.p.use("begin",dict(self.grant, repeat_after=k))
        self.assertEqual(len(self.p.use("read")["local"]),1)

    def test_current_user_binding(self):
        with self.assertRaises(ValueError):
            self.p.use("begin",self.grant,user_text="继续。")
        ok=self.p.use("begin",self.grant,user_text=self.grant["quote"])
        self.assertTrue(ok["proceed"])
        self.assertEqual(ok["fields"],self.job)

    def test_bounded_first_page_and_complete_traversal(self):
        key=self.p.use("begin",self.grant)["key"]
        original=self.fill()
        page=self.cli("resume")
        self.assertEqual(page["check_receipts"],[key])
        self.assertEqual(page["local"][key]["status"],"unknown")
        self.assertEqual(page["open"][0]["text"],"交尾注。")
        self.assertEqual(page["pending"][0]["text"],"一部分待定。")
        self.assertLess(len(json.dumps(page,ensure_ascii=False).encode()),8192)
        got=[]
        while True:
            got.extend(item["id"] for item in page["active"])
            cursor=page["page"]["next"]
            if not cursor: break
            page=self.cli("read","--cursor",cursor)
        self.assertEqual(got,[item["id"] for item in original["active"]])
        self.assertEqual(original["active"],self.cli("read","--full")["active"])

    def test_page_invalidated_by_revision_or_other_task(self):
        self.fill()
        token=self.cli("read")["page"]["next"]
        self.p.use("save",dict(active=["蓝色。"]))
        self.assertIn("error",self.cli("read","--cursor",token,code=2))
        self.p.use("new",dict(active=["其他任务。"]))
        self.fill()
        self.assertIn("error",self.cli("read","--cursor",token,code=2))
        self.assertIn("error",self.cli("read","--cursor","-1x",code=2))

    def test_warning_near_capacity(self):
        self.fill(410)
        out=self.cli("read")
        self.assertGreaterEqual(out["capacity"]["bytes"], m.state.LIMIT*.8)

    def test_error_points_to_member_and_write_is_atomic(self):
        with self.assertRaisesRegex(ValueError,r"pending\[2\]"):
            self.p.use("save",dict(active=["另一条"],pending=["甲"," "]))
        self.assertEqual(self.p.use("read")["revision"],1)

    def test_stale_lock_location_and_age_but_no_automatic_break(self):
        lock=self.p.current().file.with_suffix(".lock")
        lock.touch()
        with self.assertRaisesRegex(ValueError,"age="):
            self.p.use("save",dict(active=["再加一条"]))
        self.assertTrue(lock.exists())

    def test_explicit_wrong_task_does_not_mutate(self):
        self.assertIn("error",self.cli("save","--task","wrong",data=dict(active=["x"]),code=2))
        self.assertEqual(self.cli("save","--task","case",data=dict(active=["y"]))["revision"],2)

    def test_draft_survives_another_session_and_waits_for_acceptance(self):
        draft = {"t1_1":"风停了。"}
        out = self.p.use("save",dict(revision=1,draft=draft))
        self.assertEqual(out["open"][0]["status"],"waiting")
        self.assertEqual(out["open"][0]["text"],"交尾注。")
        self.assertEqual(self.p.use("save",dict(revision=2,draft=draft))["revision"],2)
        other = m.Project(self.path,self.root,"fresh")
        self.assertEqual(other.resume()["open"][0]["conclusion"],"风停了。")
        out=other.use("save",dict(revision=2,draft={"t1_1":"风又起了。"}))
        self.assertEqual(out["open"][0]["conclusion"],"风又起了。")
        self.assertFalse(out.get("local"))
        self.assertFalse(other.use("done",dict(revision=3,quote="尾注验收了。",done=["t1_1"]))["open"])

    def test_draft_is_not_a_grant_or_a_way_to_change_protected_rows(self):
        k=self.p.use("begin",self.grant)["key"]
        for key in ("wait_"+k,"p1_1","r1_1","absent"):
            with self.assertRaises(ValueError):
                self.p.use("save",dict(revision=2,draft={key:"ok"}))
        for data in [dict(draft={"t1_1":"ok"}),dict(revision=2,draft={"t1_1":" "}),
                     dict(revision=2,draft={"t1_1":"ok"},done=["t1_1"],quote="完成")]:
            with self.assertRaises(ValueError):
                self.p.use("save",data)
        self.assertEqual(self.p.use("read")["revision"],2)

    def test_partial_acceptance_keeps_the_second_draft(self):
        self.p.use("save",dict(open=["交标题。"]))
        self.p.use("save",dict(revision=2,draft={"t1_1":"月升。","t2_1":"月下"}))
        out=self.p.use("done",dict(revision=3,quote="尾注通过，标题待定。",done=["t1_1"]))
        self.assertEqual([(x["id"],x["status"],x["conclusion"]) for x in out["open"]],
                         [("t2_1","waiting","月下")])

    def test_same_text_cannot_jump_sections_in_bulk_or_normal_updates(self):
        for action,payload in [
            ("save",dict(active=["一部分待定。"])),
            ("save",dict(revision=1,replace={"p1_1":"原件只读。"},quote="原件只读。")),
            ("save",dict(active=["范围待定"],pending=["范围待定"])),
            ("collect",dict(source="一部分待定。",items=[dict(quote="待定",mark="明确")]))]:
            with self.assertRaises(ValueError):
                self.p.use(action,payload)
        self.assertEqual(self.p.use("read")["revision"],1)

    def test_old_duplicate_warns_without_dropping_or_blocking_other_work(self):
        self.p.current().patch(dict(revision=1,active=[
            dict(id="legacy",text="一部分待定。",source="skill-user")]))
        s=self.p.resume()
        self.assertEqual(s["review_conflict"],["legacy","p1_1"])
        s=self.p.use("save",dict(open=["补一份注释。"]))
        self.assertEqual(len(s["open"]),2)
        s=self.p.use("revoke",dict(revision=3,quote="撤销误登记的重复项",revoke=["legacy"]))
        self.assertNotIn("review_conflict",s)
        self.assertEqual(len(s["pending"]),1)

    def test_shortened_topic_cannot_silently_fork_a_rule(self):
        self.p.use("save",dict(active=[dict(topic="项目/装订/方向",text="竖版")]))
        for short in ("方向","装订/方向"):
            with self.assertRaisesRegex(ValueError,"r2_1"):
                self.p.use("save",dict(revision=2,quote="改横版",revoke=["p1_1"],
                                       active=[dict(topic=short,text="横版")]))
        after=self.p.use("read")
        self.assertEqual(after["revision"],2)
        self.assertEqual(after["pending"][0]["id"],"p1_1")
        updated=self.p.use("save",dict(revision=2,quote="改横版",replace={"r2_1":"横版"}))
        self.assertEqual(updated["active"][-1]["scope"],"topic:项目/装订/方向")

    def test_distinct_qualified_objects_can_share_one_attribute(self):
        data=[dict(topic="甲/字色",text="甲用黑色"),dict(topic="乙/字色",text="乙用蓝色"),
              dict(topic="本项目/缺省字色",text="缺省用灰色")]
        self.assertEqual(len(self.p.use("save",dict(active=data))["active"]),4)
