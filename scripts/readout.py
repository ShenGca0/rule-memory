"""Explicit local inspection of one known order. No model, network, writes, or new authorization."""
import argparse,importlib.util,json,sys
from pathlib import Path
def module(name):
    spec=importlib.util.spec_from_file_location(name,Path(__file__).with_name(name+".py"))
    obj=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(obj)
    return obj
state=module("state")
bridge=module("bridge")

def inspect_order(store,key,*,include_original=False):
    """The caller checks access. The response describes stored evidence, not live service availability."""
    if not state.key_ok(key):raise ValueError("invalid order id")
    snap=store.read()
    op=snap["operations"].get(key)
    result=dict(task=snap["task"],revision=snap["revision"],key=key,source="local",status="unknown",
                evidence_state="not_requested",lines=None,may_resubmit=False)
    if op is None and key in snap.get("local",{}):
        note=snap["local"][key]
        result.update(source="local_advisory",status=note["status"],receipt=note["receipt"],scope=note["scope"],
                      evidence_state="not_verified",notice="仅为本地记账，未经独立业务核验。不得据此重提。")
        return result
    if op is None:
        result.update(evidence_state="no_local_order",notice="找不到本地记录，先核实任务绑定与业务端回执。")
        return result
    result.update(status=op["status"],receipt=op["receipt"],scope=op["scope"])
    if op["status"]!="confirmed":
        result.update(evidence_state="not_confirmed",notice="仅列本地状态。未核实业务结果，不自动重试。")
    elif include_original:
        try:lines=bridge.Archive(store).retrieve(key,op)
        except (ValueError,OSError,KeyError,TypeError,RecursionError):
            result.update(evidence_state="unverified")
        else:
            result.update(lines=lines,evidence_state="verified" if lines is not None else "missing")
    return result
if __name__=="__main__":
    ap=argparse.ArgumentParser()
    for f in ("workspace","task","order"):ap.add_argument("--"+f,required=True)
    ap.add_argument("--root")
    ap.add_argument("--include-original",action="store_true")
    args=ap.parse_args()
    try:
        print(json.dumps(inspect_order(state.Store(args.workspace,args.task,args.root),args.order,
                                      include_original=args.include_original),ensure_ascii=False))
    except (ValueError,TypeError,KeyError,OSError,RecursionError):
        print(json.dumps(dict(status="unknown",may_resubmit=False,error="check binding or corrupt state")))
        sys.exit(2)
