"""An explicitly cooperative caller using local records, without an execution interceptor."""
from pathlib import Path
import tempfile, json, importlib.util

def demo():
    spec=importlib.util.spec_from_file_location("local",Path(__file__).with_name("local.py"))
    app=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(app)
    with tempfile.TemporaryDirectory() as root:
        def reopen():return app.state.Store(root,"transfer-42",root)
        scope="submit|draft-7"
        receiver=[]
        def resume():
            gate=app.note(reopen(),"reserve","A1",scope=scope)
            if gate["proceed"]:
                receiver.append("draft-7")
            return gate["proceed"]
        decisions=[resume(),resume()]
        if reopen().read()["local"]["A1"]["status"]!="unknown":
            raise RuntimeError("response unavailable")
        try:app.note(reopen(),"settle","A1",proof={"status":"not_submitted"})
        except ValueError:pass
        else:raise RuntimeError("accepted stale query")
        # A trusted read now returns the real successful outcome.
        app.note(reopen(),"settle","A1",proof={"status":"confirmed","receipt":"demo-1"})
        decisions.append(resume())
        if decisions!=[True,False,False] or len(receiver)!=1:raise RuntimeError("repeated action")
        return dict(proceed=decisions,received=len(receiver),note=reopen().read()["local"]["A1"])
if __name__=="__main__":print(json.dumps(demo(),ensure_ascii=False))
