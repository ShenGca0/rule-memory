"""Run a local-only demonstration with a temporary store. Never contacts an external service."""
import importlib.util, json, tempfile
from pathlib import Path
spec=importlib.util.spec_from_file_location("memory",Path(__file__).with_name("state.py"))
mod=importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)

def demo():
    with tempfile.TemporaryDirectory() as temp:
        def reopen():return mod.Store(temp,"demo",Path(temp)/"private")
        task=reopen()
        scope="deliver|draft-42|v3|reviewer"
        row=dict(id="D1",source="host",text="交付已审核的 v3 一次",status="todo")
        task.patch(dict(revision=0,open=[row]))
        task.authorize("K1",scope)
        received=[]
        def accept(token):
            received.append(token)
            return None
        one=task.dispatch("K1",scope,accept,retire=[row])
        two=reopen().dispatch("K1",scope,accept)
        # A separate trusted read now verifies success.
        reopen().confirm("K1",scope,"demo-receipt-42",retire=[row])
        three=reopen().dispatch("K1",scope,accept)
        if not (len(received)==1 and not reopen().read()["open"] and not two["dispatch"] and not three["dispatch"]):
            raise RuntimeError("unexpected effect")
        return {"states":[d["status"] for d in (one,two,three)],"received":len(received),"open":len(reopen().read()["open"])}
if __name__=="__main__":print(json.dumps(demo()))
