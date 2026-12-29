import json
import tempfile
import threading
import unittest
import importlib.util
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1] / "scripts"
def load(name):
    spec=importlib.util.spec_from_file_location(name, ROOT / (name+".py"))
    m=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


once, local, lines, turn = map(load, ("once","local","lines","turn"))


class Attempts(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name)
        self.store = once.state.Store(self.path, "news", self.path/"store")
        self.fields = dict(kind="send",target="letter",version="v8",recipient="Alice")
        self.events = self.path/"result.json"
        self.calls = []
        self.ok = dict(status="confirmed",receipt="paid-20")

    def start(self):
        return once.begin(self.store, **self.fields)

    def slow(self, binding):
        self.calls.append(binding)
        return {"status":"unknown"}

    def run_slow(self):
        return once.run_once(self.store, self.slow, **self.fields)

    def test_different_description_same_business_values(self):
        first=self.start()
        again=once.begin(self.store, **dict(self.fields, kind=" SEND ",target=" letter "))
        self.assertTrue(first["proceed"])
        self.assertFalse(again["proceed"])
        self.assertEqual(first["key"],again["key"])

    def test_new_revision_and_recipient(self):
        self.start()
        for args in ({"recipient":"Bob"},{"version":"v9"}):
            self.assertTrue(once.begin(self.store,**dict(self.fields,**args))["proceed"])

    def test_crash_holds_unknown(self):
        def timeout(ctx):
            raise TimeoutError("unknown")
        with self.assertRaises(TimeoutError):
            once.run_once(self.store, timeout, **self.fields)
        self.assertFalse(self.run_slow()["executed"])
        self.assertFalse(self.calls)
        self.assertEqual(self.store.read()["open"][0]["status"],"unknown")

    def test_stale_status(self):
        key=self.run_slow()["key"]
        lookup=lambda k,s: {"status":"not_submitted"}
        self.assertEqual(once.lookup_once(self.store,key,lookup)["status"],"unknown")
        once.lookup_once(self.store,key,lambda k,s:self.ok)
        self.assertEqual(once.lookup_once(self.store,key,lookup)["status"],"confirmed")
        self.assertEqual(self.store.read()["open"],[])

    def test_race(self):
        gate=threading.Barrier(6)
        def work():
            gate.wait()
            try:self.run_slow()
            except ValueError:pass
        threads=[threading.Thread(target=work) for _ in range(6)]
        for t in threads:t.start()
        for t in threads:t.join()
        self.assertEqual(len(self.calls),1)
        self.assertEqual(len(self.store.read()["open"]),1)

    def test_explicit_repeat(self):
        first=self.run_slow()["key"]
        with self.assertRaises(ValueError):once.begin(self.store,repeat_after=first,**self.fields)
        once.apply(self.store,first,self.calls[0]["scope"],self.ok)
        again=once.begin(self.store,repeat_after=first,**self.fields)
        self.assertTrue(again["proceed"])
        self.assertFalse(once.begin(self.store,repeat_after=first,**self.fields)["proceed"])
        self.assertFalse(self.start()["proceed"])

    def test_real_delayed_file_after_restart(self):
        saved=self.run_slow()["key"]
        restarted=once.state.Store(self.path,"news",self.path/"store")
        def delayed():
            part=self.path/"part"
            part.write_text(json.dumps([{**self.calls[0],**self.ok}]),encoding="utf8")
            part.replace(self.events)
        publisher=threading.Timer(0.05,delayed)
        publisher.start()
        try:info=once.wait_for(restarted,self.events,saved,5)
        finally:publisher.join()
        self.assertTrue(info["done"])
        self.assertFalse(restarted.read()["open"])
        version=restarted.read()["revision"]
        self.assertFalse(once.read_results(restarted,self.events)["updates"][0]["changed"])
        self.assertEqual(restarted.read()["revision"],version)
        self.assertFalse(self.run_slow()["executed"])
        self.assertEqual(len(self.calls),1)

    def test_wrong_target_rejected(self):
        self.run_slow()
        for field in ["task","workspace","key","scope"]:
            r=once.refresh(self.store,[dict(self.calls[0],**self.ok,**{field:"other"})])
            self.assertTrue(r["rejected"])
            self.assertEqual(len(r["state"]["open"]),1)
        r=once.refresh(self.store,[dict(self.calls[0],status="confirmed",receipt="")])
        self.assertTrue(r["rejected"])
        self.assertEqual(len(r["state"]["open"]),1)

    def test_no_evidence_no_closure(self):
        key=self.run_slow()["key"]
        self.assertFalse(once.wait_for(self.store,self.events,key,0)["done"])
        r=once.refresh(self.store,[dict(self.calls[0],status="queued",receipt="queued")])
        self.assertEqual(r["state"]["local"][key]["status"],"unknown")
        with self.assertRaises(ValueError):
            self.store.patch(dict(revision=self.store.read()["revision"],remove=["wait_"+key],reason="cleanup"))

    def test_only_exact_waiting_item_retired(self):
        self.store.patch(dict(revision=0,active=[dict(id="R",text="protect",source="user")],
            open=[dict(id="D",status="todo",text="letter",source="user")],
            pending=[dict(id="P",text="range",status="deferred",source="user")]))
        self.run_slow()
        second=once.run_once(self.store,self.slow,**dict(self.fields,target="other"))
        r=once.refresh(self.store,[dict(self.calls[0],**self.ok)])["state"]
        self.assertEqual([i["id"] for i in r["open"]],["D","wait_"+second["key"]])
        self.assertEqual(len(r["active"]),1)
        self.assertEqual(len(r["pending"]),1)

    def test_mismatched_response(self):
        k=self.run_slow()["key"]
        with self.assertRaises(ValueError):
            once.lookup_once(self.store,k,lambda *_:dict(self.ok,key="another"))
        self.assertEqual(self.store.read()["local"][k]["status"],"unknown")

    def test_terminal_conflict(self):
        self.run_slow()
        once.refresh(self.store,[dict(self.calls[0],**self.ok)])
        r=once.refresh(self.store,[dict(self.calls[0],status="confirmed",receipt="other")])
        self.assertTrue(r["rejected"])

    def test_numbered(self):
        self.store.patch(dict(revision=0,open=[dict(id="W",source="work-order",text="K1 / book",status="todo")]))
        local.note(self.store,"reserve","K1",scope="book")
        self.assertEqual(once.lookup_once(self.store,"K1",lambda *_:self.ok)["closed"],"W")

    def test_reordered_quotes_preserve_distinct_lines(self):
        snap=local.collect(self.store,"归档只用 PDF。\n这是样本。\n按那份改。",items=[
            dict(quote="那份",mark="待定"),dict(quote="样本",mark="跳过"),dict(quote="PDF",mark="明确")])
        self.assertEqual(lines.checklist(snap),dict(active=["归档只用 PDF。"],pending=["按那份改。"]))

    def test_failed_capture_survives_rollover_and_corrected_batch(self):
        source="禁止对外共享。\n我先看一下。"
        for _ in range(2):
            with self.assertRaisesRegex(ValueError,"held for review"):
                local.collect(self.store,source,items=[dict(quote="多出的行",mark="明确")])
        for i in range(12):self.store.observe(str(i))
        snapshot=self.store.read()
        self.assertEqual(snapshot["active"],[])
        self.assertEqual([r["text"] for r in snapshot["pending"]],[source])
        result=local.collect(self.store,source,items=[
            dict(quote="禁止",mark="明确"),dict(quote="先看",mark="跳过")])
        self.assertEqual(result["pending"],[])
        self.assertEqual(result["active"][0]["text"],source.splitlines()[0])

    def test_bad_annotation_does_not_partially_commit(self):
        t=turn.Turn(self.store,"第一句\n第二句")
        for values in [["第一"],["第一","第一"],["第三","第二"],["第一","句"]]:
            with self.assertRaises(ValueError):
                lines.identify(t,{"items":[dict(quote=v,mark="明确") for v in values]})
            self.assertEqual(self.store.read()["active"],[])


if __name__=="__main__":
    unittest.main()
