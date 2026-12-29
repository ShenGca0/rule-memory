"""Demonstrate unnumbered delivery, a delayed result file and a fresh reader. No external effects."""
import importlib.util
import json
from pathlib import Path
import tempfile

spec = importlib.util.spec_from_file_location("once", Path(__file__).with_name("once.py"))
once = importlib.util.module_from_spec(spec)
spec.loader.exec_module(once)


def demo():
    with tempfile.TemporaryDirectory() as tmp:
        def task():
            return once.state.Store(tmp, "handoff", Path(tmp)/"data")
        accepted = []
        def simulate(context):
            accepted.append(context)
            return {"status":"unknown"}
        fields = dict(kind="archive",target="summary",version="v1")
        initial = once.run_once(task(),simulate,**fields)
        again = once.run_once(task(),simulate,**fields)
        assert initial["status"]=="unknown" and not again["executed"]
        assert len(task().read()["open"])==1
        path = Path(tmp)/"ack.json"
        event = dict(accepted[0],status="confirmed",receipt="demo-confirmed")
        path.write_text(json.dumps([event]),encoding="utf8")
        incoming = once.read_results(task(),path)
        replay = once.run_once(task(),simulate,**fields)
        assert len(accepted)==1 and not replay["executed"]
        assert incoming["updates"][0]["changed"] and not task().read()["open"]
        print(json.dumps(dict(before=initial["status"],after=replay["status"],
              received=len(accepted),waiting=len(task().read()["open"]))))


if __name__=="__main__":
    demo()
