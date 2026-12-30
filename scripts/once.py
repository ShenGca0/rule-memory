"""Voluntary, task-scoped attempt journal. No network access or business dispatch."""
from pathlib import Path
import argparse, importlib.util, json, sys, time, unicodedata, uuid


def load(name):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


state = load("state")
check = state.check


def identity(kind, target, version="", recipient=""):
    # Do not lower-case filenames, collapse paths, resolve aliases or guess a missing version.
    def canon(text):
        check(type(text) is str, "string required")
        return unicodedata.normalize("NFC", text.strip())
    fields = [canon(x) for x in (kind, target, version, recipient)]
    fields[0] = fields[0].lower()
    check(fields[0] and fields[1], "kind and exact target required")
    value = json.dumps(fields, ensure_ascii=False, separators=(",", ":"))
    check(state.valid_text(value), "scope too long")
    return value


def row(key, scope):
    return dict(id="wait_"+key, source="work-order", text=key+" / "+scope, status="unknown")


def begin(store, *, kind, target, version="", recipient="", repeat_after=None, expected_revision=None):
    """Call only for a verified new grant. A retry of the same grant cannot reopen it."""
    scope = identity(kind, target, version, recipient)
    s = store.read()
    check(expected_revision is None or expected_revision == s["revision"], "stale revision; read again")
    check(not s["operations"], "use the host authority for this task")
    same = [(k, v) for k, v in s.get("local", {}).items() if v["scope"] == scope]
    if same:
        prior, item = same[-1]
        if repeat_after is None or repeat_after != prior:
            return dict(proceed=False, key=prior, **item)
        check(item["status"] == "confirmed", "outcome unknown")
    else:
        check(repeat_after is None, "different prior scope")
    key = "a" + uuid.uuid4().hex
    def record(snapshot):
        snapshot["schema"] = 4
        snapshot.setdefault("local", {})[key] = dict(status="unknown", scope=scope,
            repeat_of=repeat_after, receipt=None, closed=None)
        snapshot["open"].append(row(key, scope))
    store._mutate({"revision": s["revision"]}, host=record)
    return dict(proceed=True, key=key, scope=scope)


def apply(store, key, scope, result):
    """Apply a bound lookup or a returned terminal result. Never trust quoted chat as a receipt."""
    s = store.read()
    check(state.key_ok(key), "bad key")
    note = s.get("local", {}).get(key)
    check(note is not None and note["scope"] == scope, "check local attempt binding")
    check(type(result) is dict and result.get("workspace", store.workspace) == store.workspace and
          result.get("task", store.task) == store.task and result.get("key", key) == key and
          result.get("scope", scope) == scope, "response for another attempt")
    if result.get("status") != "confirmed" or result.get("error") is not None:
        return dict(key=key, changed=False, **note)
    receipt = result.get("receipt")
    check(state.valid_text(receipt), "terminal receipt required")
    if note["repeat_of"]:
        check(all(k == key or row["scope"] != scope or row["receipt"] != receipt
                  for k,row in s["local"].items()), "previous receipt cannot confirm a repeat")
    check(note["receipt"] in (None, receipt), "conflicting receipt")
    if note["status"] == "confirmed":
        return dict(key=key, changed=False, **note)
    matches = [r for r in s["open"] if r["source"] == "work-order" and r["text"] == key+" / "+scope]
    check(len(matches) <= 1, "ambiguous waiting item")
    expected = matches[0] if matches else None
    if key.startswith("a") and len(key) == 33 and scope.startswith("["):
        check(expected == row(key, scope), "changed local waiting item")
    if expected:
        check(set(expected) == {"source","text","id","status"} and expected["status"] in
              ("todo","waiting","unknown"), "changed binding")
    def update(snap):
        entry = snap["local"][key]
        entry.update(status="confirmed", receipt=receipt)
        if expected:
            snap["open"].remove(expected)
            entry["closed"] = expected["id"]
    after = store._mutate({"revision": s["revision"]}, host=update)
    return dict(key=key, changed=True, **after["local"][key])


def run_once(store, perform, **identity_fields):
    """Trusted adapter only. The caller establishes authorization before entering this function."""
    gate = begin(store, **identity_fields)
    if not gate["proceed"]:
        return dict(executed=False, **gate)
    key, scope = gate["key"], gate["scope"]
    binding = dict(key=key, scope=scope, workspace=store.workspace, task=store.task)
    # A crash or transport exception after reservation leaves the attempt unresolved.
    result = perform(dict(binding))
    if result is None:
        result = {"status": "unknown"}
    note = apply(store, key, scope, result)
    return dict(executed=True, **note)


def lookup_once(store, key, lookup):
    """Caller supplies a trusted, read-only query. Never submit a job or poll in a loop."""
    check(state.key_ok(key), "bad key")
    note = store.read().get("local", {}).get(key)
    check(note is not None, "no matching local attempt")
    if note["status"] == "confirmed":
        return dict(key=key, changed=False, **note)
    scope = note["scope"]
    return apply(store, key, scope, lookup(key, scope))


def refresh(store, results):
    """Import task-bound result envelopes from a verified local source. Idempotent per attempt."""
    check(type(results) is list and len(results) <= 128, "expected a small result array")
    updates, rejected = [], []
    for i, event in enumerate(results):
        try:
            check(type(event) is dict and event["workspace"] == store.workspace and
                  event["task"] == store.task, "other task")
            k = event["key"]
            check(state.key_ok(k) and k.startswith("a") and len(k)==33 and
                  isinstance(event["scope"], str) and event["scope"].startswith("["),
                  "use lookup_once for a numbered job")
            updates.append(apply(store, k, event["scope"], event))
        except (KeyError, ValueError, TypeError, AttributeError) as ex:
            rejected.append(dict(index=i, error=str(ex)))
    return dict(updates=updates, rejected=rejected, state=store.read())


def read_results(store, path):
    if not path:
        return refresh(store, [])
    with Path(path).open("rb") as stream:
        data = stream.read(state.LIMIT+1)
    check(len(data)<=state.LIMIT, "result file too large")
    return refresh(store, json.loads(data.decode("utf-8-sig")))


def wait_for(store, path, key, seconds):
    """Watch an explicitly selected local result file for one outstanding attempt."""
    check(state.key_ok(key) and path and type(seconds) in (int,float) and 0 <= seconds <= 300,
          "select input, key and wait up to 300 seconds")
    stop = time.monotonic() + seconds
    initial = store.read().get("local",{}).get(key)
    check(initial is not None, "no such local attempt")
    if initial["status"] == "confirmed":
        return dict(done=True, state=store.read(), updates=[], rejected=[])
    while True:
        try:
            with Path(path).open("rb") as stream:
                raw = stream.read(state.LIMIT+1)
            check(len(raw)<=state.LIMIT, "result file too large")
            events = json.loads(raw.decode("utf-8-sig"))
            check(type(events) is list and len(events)<=128,"expected a small result array")
            result = refresh(store,[e for e in events if type(e) is dict and e.get("key")==key])
        except FileNotFoundError:
            result = refresh(store,[])
        result["done"] = result["state"]["local"][key]["status"]=="confirmed"
        left = stop - time.monotonic()
        if result["done"] or result["rejected"] or left<=0:
            return result
        time.sleep(min(0.25,left))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("action", choices=["begin","apply","read","wait"])
    p.add_argument("--task", required=True)
    p.add_argument("--workspace", default=".")
    p.add_argument("--root")
    p.add_argument("--input", help="verified UTF-8 JSON file")
    p.add_argument("--key")
    p.add_argument("--seconds",type=float,default=15)
    a = p.parse_args()
    try:
        store = state.Store(a.workspace, a.task, a.root)
        if a.action == "wait":
            result = wait_for(store,a.input,a.key,a.seconds)
        elif a.action == "read":
            result = read_results(store, a.input)
        else:
            data = state.clean(json.loads(state.read_input(a.input)))
            if a.action == "begin":
                check(store.file.is_file(), "save the task before reserving an action")
                result = load("memory").reserve(store,"begin",data,None)
            else:
                result = apply(store, **data)
        print(json.dumps(result, ensure_ascii=False))
        return 2 if result.get("rejected") else (3 if result.get("done") is False else 0)
    except (ValueError, TypeError, KeyError, OSError, RecursionError) as ex:
        print(json.dumps(dict(error=str(ex), proceed=False)))
        return 2


if __name__ == "__main__":
    sys.exit(main())
