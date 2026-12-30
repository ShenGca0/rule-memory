"""Local advisory journal. Nothing in this module runs a business operation or authenticates a receipt."""
import argparse
import importlib.util
import json
import sys
from pathlib import Path


def module(name):
    spec=importlib.util.spec_from_file_location(name,Path(__file__).with_name(name+".py"))
    m=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


state=module("state")
check=state.check


def note(store,action,key,*,scope=None,proof=None,repeat_of=None):
    """The caller verifies the grant, key and terminal receipt. This is a voluntary preflight."""
    snap=store.read()
    check(state.key_ok(key) and key not in snap["operations"],"check key or use host")
    check(action in ("reserve","settle"),"unsupported action")
    prior=snap.get("local",{}).get(key)
    linked=[r for r in snap["open"] if r["source"]=="work-order" and r["text"].startswith(key+" / ")]
    check(len(linked)<=1,"ambiguous binding")
    known=linked[0]["text"][len(key)+3:] if linked else None
    original=prior["scope"] if prior else known
    if scope is None:scope=original
    check(state.valid_text(scope) and scope==scope.strip(),"exact scope required")
    check(all(s is None or s==scope for s in (original,known)),"scope changed")
    check(not any(op["scope"]==scope for op in snap["operations"].values()),"use host")
    receipt=None
    proceed=False
    if action=="reserve":
        check(proof is None,"reserve before calling")
        if not prior:
            # Refuse aliases unless the new grant is explicitly linked to a settled predecessor.
            same=[k for k,v in snap.get("local",{}).items() if v["scope"]==scope]
            check(repeat_of==(same[-1] if same else None),"same scope, verify separate grant and repeat_of")
            if same:check(snap["local"][same[-1]]["status"]=="confirmed","unresolved prior")
            def reserve(s):
                s["schema"]=4
                s.setdefault("local",{})[key]=dict(scope=scope,status="unknown",receipt=None,repeat_of=repeat_of,closed=None)
            snap=store._mutate(dict(revision=snap["revision"]),host=reserve)
            proceed=True
    else:
        check(type(proof) is dict and proof.get("status")=="confirmed" and proof.get("error") is None,
              "keep unknown until a confirmed result with receipt")
        receipt=proof.get("receipt")
        check(prior and state.valid_text(receipt) and repeat_of is None,"need prior attempt and terminal receipt")
        check(all(proof.get(k,v)==v for k,v in dict(task=store.task,workspace=store.workspace,
              key=key,scope=scope).items()),"response for another attempt")
        if prior["repeat_of"]:
            check(all(k==key or row["scope"]!=scope or row["receipt"]!=receipt
                      for k,row in snap["local"].items()),"previous receipt cannot confirm a repeat")
        check(prior["receipt"] in (None,receipt),"receipt conflict")
        if prior["status"]!="confirmed":
            def settle(s):
                row=s["local"][key]
                row.update(status="confirmed",receipt=receipt)
                if linked and not any(k in linked[0] for k in ("question","answer","conclusion")):
                    row["closed"]=linked[0]["id"]
                    s["open"].remove(linked[0])
            snap=store._mutate(dict(revision=snap["revision"]),host=settle)
    return decision(snap,key,proceed)


def decision(snap,key,proceed):
    # Recovery always sees unknown, even after a crash before the first attempt.
    # Only the winning caller receives a single-use instruction to act now.
    if proceed:
        return dict(key=key,proceed=True,source="local",revision=snap["revision"],
                    scope=snap["local"][key]["scope"],next_step="立即按原授权执行一次，完成后按真实回执核销")
    return dict(key=key,proceed=False,source="local",revision=snap["revision"],**snap["local"][key])


def acknowledge(store,revision,ids,quote):
    """User-acknowledged text only. Caller checks meaning. Bind the exact quote to the latest message."""
    s=store.read()
    check(type(revision) is int and revision==s["revision"],"read current snapshot")
    check(state.valid_text(quote) and s["materials"] and s["materials"][-1]["seq"]==revision
          and s["materials"][-1]["text"]==quote,"need verbatim current user acknowledgement")
    check(type(ids) is list and ids and all(state.key_ok(k) for k in ids) and len(ids)==len(set(ids)),"invalid selection")
    rows={r["id"]:r for r in s["open"]}
    for k in ids:
        row=rows.get(k)
        check(row and row["source"]!="work-order" and row["status"]=="todo" and "question" not in row
              and row.get("scope")=="text","select acknowledged text only")
    return store.patch(dict(revision=revision,remove=ids,reason=quote))


def collect(store,source,active=None,pending=None,items=None):
    if items is not None:
        check(active is None and pending is None,"use one mode")
        return module("lines").collect_batch(store,source,items)
    turn=module("turn").Turn(store,source)
    return module("lines").capture(turn,dict(active=active or [],pending=pending or []))


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("action",choices=["reserve","settle","read","ack","collect","checklist"])
    ap.add_argument("--workspace",default=".")
    ap.add_argument("--task",required=True)
    ap.add_argument("--root")
    ap.add_argument("--key")
    ap.add_argument("--scope")
    ap.add_argument("--repeat-of")
    ap.add_argument("--input",help="JSON file for settle, ack or collect, otherwise UTF-8 stdin")
    a=ap.parse_args()
    try:
        store=state.Store(a.workspace,a.task,a.root)
        if a.action=="read":out=store.read()
        elif a.action=="checklist":out=module("lines").checklist(store.read())
        elif a.action in ("collect","ack","settle"):
            data=state.clean(json.loads(state.read_input(a.input)))
            if a.action=="settle":
                out=note(store,"settle",a.key,scope=a.scope,proof=data,repeat_of=a.repeat_of)
            else:out=(collect if a.action=="collect" else acknowledge)(store,**data)
        else:out=note(store,a.action,a.key,scope=a.scope,repeat_of=a.repeat_of)
    except (ValueError,TypeError,OSError,KeyError,RecursionError) as exc:
        print(json.dumps(dict(proceed=False,error=str(exc))))
        return 2
    print(json.dumps(out,ensure_ascii=False))
    return 0


if __name__=="__main__":sys.exit(main())
