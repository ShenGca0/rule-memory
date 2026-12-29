"""Local, no-configuration entry point. All input is data, never executable text."""
from pathlib import Path
import argparse
import hashlib
import importlib.util
import json
import os
import re
import sys
import tempfile
import unicodedata
import uuid


def load(name):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(name + ".py"))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


state = load("state")
check = state.check
EDIT = ("done", "replace", "revoke")
WRITES = ("save", "new", "begin", "repeat", "settle", "collect", *EDIT)


def view(s):
    result = {k: s[k] for k in ("task", "revision", "active", "pending", "open", "local", "operations")
              if k in s}
    unresolved = [k for k, v in s.get("local", {}).items() if v["status"] == "unknown"]
    if unresolved:
        result["check_receipts"] = unresolved
        result["next_step"] = "只查询。查到终态后立即用 settle 保存该 key 和真实 result，核实待办已清。"
    return result


def action_fields(scope):
    values = json.loads(scope)
    check(type(values) is list and len(values) == 4 and all(type(v) is str for v in values),
          "expected an unnumbered action")
    return dict(zip(("kind", "target", "version", "recipient"), values))


def reserve(st, action, payload, user_text):
    once = load("once")
    data = dict(state.clean(payload))
    quote = data.pop("quote", None)
    snapshot = st.read()
    notes = snapshot.get("local", {})
    if action == "repeat":
        check(set(data) == {"key"} and state.key_ok(data["key"]), "repeat needs key and quote only")
        prior = data["key"]
        check(prior in notes and notes[prior]["status"] == "confirmed", "verify prior result first")
        check(state.valid_text(quote), "quote the new, independent authorization")
        data = dict(action_fields(notes[prior]["scope"]), repeat_after=prior)
    else:
        check(set(data) <= {"kind","target","version","recipient","repeat_after"},
              "use begin for a new scope or repeat with the prior key and new authorization")
        if data.get("repeat_after") is not None:
            check(state.valid_text(quote), "repeat needs a new authorization quote")
    if quote is not None:
        check(state.valid_text(quote) and (user_text is None or quote in user_text),
              "use an exact excerpt from the current user turn")
    scope = once.identity(**{k:v for k,v in data.items() if k != "repeat_after"})
    fields = action_fields(scope)
    if action == "begin" and all(v["scope"] != scope for v in notes.values()):
        for v in notes.values():
            if not v["scope"].startswith("["):
                continue
            old = action_fields(v["scope"])
            if all(old[k] == fields[k] for k in ("kind", "target", "recipient")):
                version = fields["version"]
                pattern = r"(?<![A-Za-z0-9_])" + re.escape(version) + r"(?![A-Za-z0-9_])"
                check(version and quote and re.search(pattern, unicodedata.normalize("NFC", quote)),
                      "quote the exact new version. For another copy use repeat with the original key, never rename it")
                break
    gate = once.begin(st, expected_revision=snapshot["revision"], **data)
    gate["fields"] = fields
    if not gate["proceed"]:
        gate["next_step"] = ("已确认，不再执行。只有新的明确授权才用 repeat，传最新 key 和授权原话 quote，四个字段保持原样。"
                             if gate["status"] == "confirmed" else "状态未知，只查询原尝试，不得改名重提。")
    return gate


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

    def resume(self, key=None, *, results=None, lookup=None):
        check(not (results and lookup is not None), "choose a single trusted result source")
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
        audit = {}
        if results:
            batch = load("once").read_results(st, results)
            s = batch.pop("state")
            audit.update(batch)
        elif lookup is not None:
            # Only application code can supply this read-only callback.
            once = load("once")
            audit = dict(updates=[], rejected=[])
            for attempt, note in s.get("local", {}).items():
                if note["status"] != "unknown" or not note["scope"].startswith("["):
                    continue
                try:
                    audit["updates"].append(once.lookup_once(st, attempt, lookup))
                except (OSError, ValueError, KeyError, TypeError) as exc:
                    audit["rejected"].append({"key":attempt, "error":str(exc)})
            s = st.read()
        return dict(status="restored", **audit, **view(s))

    def use(self, action, payload=None, key=None, results=None, *, user_text=None, lookup=None):
        if user_text is not None:
            check(type(user_text) is str, "expected current user text")
        if lookup is not None:
            check(action == "resume" and callable(lookup), "lookup requires resume")
        if action == "list":
            return dict(candidates=self.catalog())
        if action == "resume":
            return self.resume(key, results=results, lookup=lookup)
        check(key is None, "use resume --task to select a task")
        st = None if action == "new" else self.current()
        if action == "read":
            if not st:
                return {"status": "unbound", "next": "resume for previous work or save for a new task"}
            return dict(status="current", **view(st.read()))
        if action in EDIT:
            check(st is not None and state.clean(payload).get(action), "include the edit field, revision and quote")
            action = "save"
        if action in ("save", "new"):
            # Don't silently switch projects or fork a stale task on a failed revision check.
            if not st:
                fresh = self.thread if action == "save" and self.thread else ("job-" + uuid.uuid4().hex)
                st = self.store(fresh)
                check(not st.file.exists(), "new task already exists, read again")
            s = save(st, payload, user_text=user_text)
            self.bind(st)
            return dict(status="saved", **view(s))
        check(st is not None, "no bound task; resume or save the initial task first")
        if action == "collect":
            state.clean(payload)
            check(set(payload) == {"source", "items"} and isinstance(payload["items"], list), "use source and items")
            return view(load("local").collect(st, **payload))
        if action in ("begin", "repeat"):
            return reserve(st, action, payload, user_text)
        once = load("once")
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


def save(st, payload, *, user_text=None):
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
    quote = payload.get("quote")
    if type(done) is dict:
        check(state.valid_text(quote) and all(state.valid_text(q) and q in quote for q in done.values()),
              "supply an acceptance excerpt for each id from the same user quote")
        done = list(done)
    check(type(replace) is dict and type(done) is list and type(revoke) is list, "expected update map and id arrays")
    check(type(payload.get("done")) is dict or len(done) <= 1,
          "multiple items need done as {id: acceptance excerpt} for each accepted item")
    touched = list(replace) + done + revoke
    check(all(state.key_ok(k) for k in touched) and len(touched)==len(set(touched)), "invalid or duplicate id")
    if touched or "revision" in payload:
        check(type(payload.get("revision")) is int and payload["revision"] == s["revision"], "read again before editing")
    if touched:
        check(state.valid_text(quote), "exact user confirmation or correction required")
        check(user_text is None or quote in user_text, "quote must come from this user turn")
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
        retained = [r for r in s[area] if r["id"] not in done+revoke]
        known = {replace.get(r["id"], r["text"]) for r in retained}
        topics = {r["scope"]:(r["id"],replace.get(r["id"],r["text"])) for r in retained
                  if r.get("source") == "skill-user" and r.get("scope","").startswith("topic:")}
        for n, value in enumerate(values, 1):
            scope = None
            if type(value) is dict:
                check(area in ("active","pending") and set(value)=={"topic","text"} and
                      state.valid_text(value["topic"]) and len(value["topic"])<=96,
                      "topic and text are supported for active or pending")
                scope = "topic:" + unicodedata.normalize("NFC", value["topic"].strip())
                value = value["text"]
            check(state.valid_text(value), "keep only approved, short excerpts")
            text = value.strip()
            if scope in topics:
                prior, original = topics[scope]
                check(original == text, f"topic already recorded as {prior}. Skip paraphrases, use replace with revision and quote for changes")
                continue
            if scope is None and text in known:
                continue
            check(text not in known, "existing text has another scope. Read the record and reuse its id")
            known.add(text)
            uid = f"{prefix}{s['revision']+1}_{n}"
            check(uid not in old, "id conflict")
            row = dict(id=uid, source="skill-user", text=text, evidence=text)
            if scope:
                row["scope"] = scope
                topics[scope] = uid, text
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
    p.add_argument("action", nargs="?", default="read", choices=["read","resume","list","sync",*WRITES])
    p.add_argument("--workspace", default=".")
    p.add_argument("--root")
    p.add_argument("--task")
    p.add_argument("--input", help="UTF-8 JSON file, defaults to stdin for data commands")
    args = p.parse_args()
    try:
        project = Project(args.workspace, args.root)
        payload = None
        if args.action in WRITES:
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
