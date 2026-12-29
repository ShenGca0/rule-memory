"""Local, no-configuration entry point. All input is data, never executable text."""
from pathlib import Path
import argparse
import hashlib
import importlib.util
import json
import os
import sys
import tempfile
import uuid


def load(name):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(name + ".py"))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


state = load("state")
check = state.check


def view(s):
    return {k: s[k] for k in ("task", "revision", "active", "pending", "open", "local", "operations")
            if k in s}


def task_summary(s):
    rows = s["open"] + s["active"] + s["pending"]
    return dict(task=s["task"], hint=rows[0]["text"][:64] if rows else "",
                rules=len(s["active"]), todo=len(s["open"]), pending=len(s["pending"]),
                attempts=len(s.get("local", {})) + len(s["operations"]))


class Project:
    def __init__(self, workspace=".", root=None, thread=None):
        self.path = Path(workspace).resolve(strict=True)
        self.root = root
        # Never persist the raw value of an arbitrary environment variable.
        thread = thread or os.getenv("CODEX_THREAD_ID") or os.getenv("CODEX_SESSION_ID")
        self.thread = thread if state.key_ok(thread) else None
        self.folder = self.store("index").folder
        name = hashlib.sha256((self.thread or "terminal").encode()).hexdigest()
        self.pin = self.folder / ("session-" + name + ".ref")

    def store(self, key):
        return state.Store(self.path, key, self.root)

    def current(self):
        if self.pin.is_symlink():
            raise ValueError("invalid session reference")
        try:
            with self.pin.open("r", encoding="ascii") as f:
                key = f.read(65)
        except FileNotFoundError:
            if self.thread and self.store(self.thread).file.is_file():
                key = self.thread
            else:
                return None
        st = self.store(key)
        check(st.file.is_file() and not st.file.is_symlink(), "missing bound task; inspect project history")
        return st

    def bind(self, st):
        self.folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        check(st.file.is_file() and not st.file.is_symlink(), "cannot bind a missing task")
        with tempfile.NamedTemporaryFile(dir=self.folder, delete=False, mode="w", encoding="ascii") as f:
            tmp = Path(f.name)
            f.write(st.task)
        try:
            os.replace(tmp, self.pin)
        finally:
            tmp.unlink(missing_ok=True)

    def catalog(self):
        result = []
        for p in sorted(self.folder.glob("task-*.json")):
            check(not p.is_symlink() and p.stat().st_size <= state.LIMIT, "unsafe or oversized task")
            obj = json.loads(p.read_text(encoding="utf8"))
            key = state.clean(obj).get("task")
            st = self.store(key)
            check(st.file == p, "inconsistent task path")
            state.validate_snapshot(obj, st.workspace, st.task)
            result.append(task_summary(obj))
        return result

    def resume(self, key=None):
        if key:
            st = self.store(key)
        else:
            st = self.current()
            if not st:
                titles = self.catalog()
                if len(titles) != 1:
                    return {"status": "choose" if titles else "missing", "candidates": titles}
                st = self.store(titles[0]["task"])
        check(st.file.is_file() and not st.file.is_symlink(), "no such task in this project")
        s = st.read()
        check(s["revision"] > 0, "empty task, do not retry old actions")
        self.bind(st)
        return dict(status="restored", **view(s))

    def use(self, action, payload=None, key=None, results=None):
        if action == "list":
            return dict(candidates=self.catalog())
        if action == "resume":
            return self.resume(key)
        check(key is None, "use resume --task to select a task")
        st = None if action == "new" else self.current()
        if action == "read":
            if not st:
                return {"status": "unbound", "next": "resume for previous work or save for a new task"}
            return dict(status="current", **view(st.read()))
        if action in ("save", "new"):
            # Don't silently switch projects or fork a stale task on a failed revision check.
            if not st:
                fresh = self.thread if action == "save" and self.thread else ("job-" + uuid.uuid4().hex)
                st = self.store(fresh)
                check(not st.file.exists(), "new task already exists, read again")
            s = save(st, payload)
            self.bind(st)
            return dict(status="saved", **view(s))
        check(st is not None, "no bound task; resume or save the initial task first")
        if action == "collect":
            state.clean(payload)
            check(set(payload) == {"source", "items"} and isinstance(payload["items"], list), "use source and items")
            return view(load("local").collect(st, **payload))
        once = load("once")
        if action == "begin":
            return once.begin(st, **state.clean(payload))
        if action == "settle":
            state.clean(payload)
            check(set(payload) == {"key","result"}, "use the attempt key and original business result")
            k = payload["key"]
            check(state.key_ok(k), "invalid attempt")
            note = st.read().get("local", {}).get(k)
            check(note is not None, "unknown attempt")
            result = once.apply(st, k, note["scope"], payload["result"])
            return dict(result=result, remaining=st.read()["open"])
        if action == "sync":
            check(results, "supply a verified result file")
            out = once.read_results(st, results)
            out["state"] = view(out["state"])
            return out
        raise ValueError("unsupported action")


def save(st, payload):
    """Append in one atomic write. Destructive changes require an observed revision and a quote."""
    state.clean(payload)
    allowed = {"active","pending","open","revision","replace","done","revoke","quote"}
    check(not set(payload) - allowed, "unsupported fields")
    s = st.read()
    old = {r["id"]:(area, r) for area in state.AREAS for r in s[area]}
    changes = {"revision": s["revision"]}
    replace = payload.get("replace", {})
    done = payload.get("done", [])
    revoke = payload.get("revoke", [])
    check(type(replace) is dict and type(done) is list and type(revoke) is list, "expected update map and id arrays")
    touched = list(replace) + done + revoke
    check(all(state.key_ok(k) for k in touched) and len(touched)==len(set(touched)), "invalid or duplicate id")
    quote = payload.get("quote")
    if touched or "revision" in payload:
        check(type(payload.get("revision")) is int and payload["revision"] == s["revision"], "read again before editing")
    if touched:
        check(state.valid_text(quote), "exact user confirmation or correction required")
    for k in touched:
        check(k in old, "unknown id")
        area, prior = old[k]
        check(prior["source"]=="skill-user" and "question" not in prior, "use the original workflow for protected items")
        if k in done:
            check(area == "open" and prior.get("status")=="todo" and prior.get("scope")=="text",
                  "only acknowledged deliverables")
        if k in revoke:
            check(area in ("active","pending"), "use done for an accepted deliverable")
        if k in replace:
            text = replace[k]
            check(state.valid_text(text) and text != prior["text"], "replacement must be short and changed")
            changes.setdefault(area, []).append(dict(prior, text=text, evidence=quote))
    if done or revoke:
        changes.update(remove=done+revoke, reason=quote)
    for area, prefix in (("active","r"),("pending","p"),("open","t")):
        values = payload.get(area, [])
        check(type(values) is list, "expected text arrays")
        known = {replace.get(r["id"], r["text"]) for r in s[area] if r["id"] not in done+revoke}
        for n, value in enumerate(values, 1):
            check(state.valid_text(value), "keep only approved, short excerpts")
            text = value.strip()
            if text in known:
                continue
            known.add(text)
            uid = f"{prefix}{s['revision']+1}_{n}"
            check(uid not in old, "id conflict")
            row = dict(id=uid, source="skill-user", text=text, evidence=text)
            if area=="open":
                row.update(status="todo", scope="text")
            if area=="pending":
                row.update(status="deferred")
            changes.setdefault(area, []).append(row)
    if len(changes)==1:
        check(s["revision"]>0, "no task data provided")
        return s
    if touched:
        # Retain the user's acceptance or correction in the bounded material window.
        # Revision checks and the public patch path protect the existing receipt ledger.
        return st.patch(changes, observed_quote=quote)
    return st.patch(changes)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("action", nargs="?", default="read",
                   choices=["read","resume","list","new","save","begin","settle","sync","collect"])
    p.add_argument("--workspace", default=".")
    p.add_argument("--root")
    p.add_argument("--task")
    p.add_argument("--input", help="UTF-8 JSON file, defaults to stdin for data commands")
    args = p.parse_args()
    try:
        project = Project(args.workspace, args.root)
        payload = None
        if args.action in ("new","save","begin","settle","collect"):
            if args.input:
                with Path(args.input).open("rb") as f:
                    raw = f.read(state.LIMIT+1)
            else:
                raw = sys.stdin.buffer.read(state.LIMIT+1)
            check(len(raw) <= state.LIMIT, "input too large")
            payload = json.loads(raw.decode("utf-8-sig"))
        result = project.use(args.action, payload, args.task, args.input)
        print(json.dumps(result, ensure_ascii=False))
        return 2 if result.get("rejected") else 0
    except (KeyError, TypeError, ValueError, OSError, RecursionError) as ex:
        print(json.dumps(dict(error=str(ex), proceed=False),ensure_ascii=False))
        return 2


if __name__ == "__main__":
    sys.exit(main())
