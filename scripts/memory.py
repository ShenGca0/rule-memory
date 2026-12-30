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
WRITES = ("save", "new", "begin", "repeat", "settle", "collect", "purge-materials", *EDIT)


def view(s):
    result = {k: s[k] for k in ("task", "revision", "active", "pending", "open", "local", "operations")
              if k in s}
    unresolved = [k for k, v in s.get("local", {}).items() if v["status"] == "unknown"]
    if unresolved:
        result["check_receipts"] = unresolved
        result["next_step"] = "只查询。查到终态后立即用 settle 保存该 key 和真实 result，核实待办已清。"
    # Older snapshots can have the same topic or text on both sides. Never pick a winner.
    active = {k:row["id"] for row in s["active"] for k in identities(row)}
    for row in s["pending"]:
        other = next((active[k] for k in identities(row) if k in active),None)
        if other:
            result["review_conflict"] = [other,row["id"]]
            break
    return result


def identities(row):
    if row.get("scope")=="capture-review":
        return
    yield ("text",unicodedata.normalize("NFC",row["text"].strip()))
    if row.get("scope","").startswith("topic:"):
        yield ("topic",row["scope"])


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
        check(set(data) <= {"kind","target","version","recipient"},
              "use begin for a new scope or repeat with the prior key and new authorization")
    if quote is not None:
        check(state.valid_text(quote) and (user_text is None or quote in user_text),
              "use an exact excerpt from the current user turn")
    scope = once.identity(**{k:v for k,v in data.items() if k != "repeat_after"})
    fields = action_fields(scope)
    if action == "begin" and all(v["scope"] != scope for v in notes.values()):
        check(state.valid_text(quote), "new action requires the user's authorization quote")
        evidence = unicodedata.normalize("NFC", quote)
        for field in ("target","version","recipient"):
            value = fields[field]
            if not value:
                continue
            pattern = re.escape(value)
            if value[0].isascii() and value[0].isalnum():
                pattern = r"(?<![A-Za-z0-9_.-])" + pattern
            if value[-1].isascii() and value[-1].isalnum():
                pattern += r"(?![A-Za-z0-9_-]|\.[A-Za-z0-9])"
            check(re.search(pattern, evidence), f"quote the exact {field}. A continuation cannot authorize a new action")
        if not fields["version"]:
            for v in notes.values():
                if v["scope"].startswith("["):
                    old = action_fields(v["scope"])
                    check(any(old[k] != fields[k] for k in ("kind", "target", "recipient")),
                          "cannot drop the prior version. For another copy use repeat with the original key")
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
        if thread is not None:
            check(state.key_ok(thread), "invalid session identifier")
        self.thread = thread or next((os.getenv(k) for k in
            ("CODEX_THREAD_ID","CODEX_SESSION_ID","RULE_MEMORY_SESSION") if state.key_ok(os.getenv(k))), None)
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

    def inventory(self):
        result = []
        unreadable = 0
        for p in sorted(self.folder.glob("task-*.json")):
            try:
                check(not p.is_symlink(), "invalid snapshot link")
                obj = json.loads(state.read_input(p))
                st = self.store(state.clean(obj).get("task"))
                check(st.file == p, "inconsistent task path")
                state.validate_snapshot(obj, st.workspace, st.task)
                result.append(task_summary(obj))
            except (ValueError, OSError, TypeError, KeyError, RecursionError):
                unreadable += 1
        return dict(candidates=result, unreadable=unreadable)

    def catalog(self):
        return self.inventory()["candidates"]

    def resume(self, key=None, *, results=None, lookup=None):
        check(not (results and lookup is not None), "choose a single trusted result source")
        if key:
            st = self.store(key)
        else:
            st = self.current()
            if not st:
                listing = self.inventory()
                titles = listing["candidates"]
                if listing["unreadable"]:
                    return dict(status="inspect", **listing)
                if len(titles) != 1:
                    return dict(status="choose" if titles else "missing", **listing)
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
            return self.inventory()
        if action == "resume":
            return self.resume(key, results=results, lookup=lookup)
        st = None if action == "new" else self.current()
        check(key is None or (st and key == st.task), "use resume --task to select a task")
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
        if action == "purge-materials":
            check(set(state.clean(payload)) == {"revision"} and type(payload["revision"]) is int,
                  "explicit current revision required")
            return view(st.purge_materials(payload["revision"]))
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


def editable_capture(row):
    """Only ordinary line captures or a verified review row, never a host job or a question."""
    src = row.get("source","")
    if re.fullmatch(r"model@turn/\d+/\d+", src):
        return bool(re.fullmatch(r"m\d+r\d+", row["id"])) and row.get("scope") is None
    if row.get("scope") == "capture-review" and re.fullmatch(r"model@turn/\d+", src):
        key = "review_" + hashlib.sha256(row["text"].encode("utf8")).hexdigest()[:40]
        return row["id"]==key and row["text"]==row.get("evidence")
    return False


def save(st, payload, *, user_text=None):
    """Append in one atomic write. Destructive changes require an observed revision and a quote."""
    state.clean(payload)
    allowed = {"active","pending","open","revision","replace","done","revoke","quote","draft"}
    check(not set(payload) - allowed, "unsupported fields")
    s = st.read()
    old = {r["id"]:(area, r) for area in state.AREAS for r in s[area]}
    changes = {"revision": s["revision"]}
    replace = payload.get("replace", {})
    drafts = state.clean(payload.get("draft", {}))
    done = payload.get("done", [])
    revoke = payload.get("revoke", [])
    quote = payload.get("quote")
    if type(done) is dict:
        if done:
            check(state.valid_text(quote) and all(state.valid_text(q) and q in quote and
                  any(c.isalnum() for c in q) for q in done.values()),
                  "supply an acceptance excerpt for each id from the same user quote")
            check(len({q.strip() for q in done.values()})==len(done),
                  "use distinct acceptance excerpts or acknowledge individual deliveries separately")
        done = list(done)
    check(type(replace) is dict and type(done) is list and type(revoke) is list, "expected update map and id arrays")
    check(type(payload.get("done")) is dict or len(done) <= 1,
          "multiple items need done as {id: acceptance excerpt} for each accepted item")
    touched = list(replace) + done + revoke
    check(all(state.key_ok(k) for k in touched) and len(touched)==len(set(touched)), "invalid or duplicate id")
    if touched or drafts or "revision" in payload:
        check(type(payload.get("revision")) is int and payload["revision"] == s["revision"], "read again before editing")
    # A local draft is not evidence of delivery, approval or external execution.
    for k, note in drafts.items():
        check(k in old and k not in touched and state.valid_text(note), "one short draft per existing text item")
        area, prior = old[k]
        check(area=="open" and prior["source"]=="skill-user" and prior.get("scope")=="text" and
              prior["status"] in ("todo","waiting") and "question" not in prior, "only local text deliverables")
        row = dict(prior, status="waiting", conclusion=note)
        if prior!=row:
            changes.setdefault("open", []).append(row)
    if touched:
        check(state.valid_text(quote), "exact user confirmation or correction required")
        check(user_text is None or quote in user_text, "quote must come from this user turn")
    for k in touched:
        check(k in old, "unknown id")
        area, prior = old[k]
        capture = area in ("active","pending") and editable_capture(prior)
        check((prior["source"]=="skill-user" or capture) and "question" not in prior,
              "use the original workflow for protected items")
        if prior.get("scope")=="capture-review":
            check(k in revoke, "correct the original batch or explicitly revoke the review")
        if k in done:
            check(area == "open" and prior.get("status") in ("todo","waiting") and prior.get("scope")=="text",
                  "only acknowledged deliverables")
        if k in revoke:
            check(area in ("active","pending"), "use done for an accepted deliverable")
        if k in replace:
            check(state.valid_text(replace[k]), "replacement must be short")
            text = replace[k].strip()
            check(text != prior["text"].strip(), "replacement must change text")
            row = dict(prior, text=text, evidence=quote, source="skill-user")
            if area=="open" and row.get("scope")=="text" and row["status"]=="waiting":
                row["status"]="todo"  # The retained draft predates this correction.
            changes.setdefault(area, []).append(row)
    if done or revoke:
        changes.update(remove=done+revoke, reason=quote)
    reserved = {r["scope"]:r["id"] for a in ("active","pending") for r in s[a]
                if r["id"] not in revoke and r.get("scope","").startswith("topic:")}
    for area, prefix in (("active","r"),("pending","p"),("open","t")):
        values = payload.get(area, [])
        check(type(values) is list, "expected text arrays")
        retained = [r for r in s[area] if r["id"] not in done+revoke]
        updated = {r["id"]:r["text"] for r in changes.get(area,[])}
        known = {r["text"].strip() for r in retained if r["id"] not in updated}
        for text in updated.values():
            check(text not in known,"replacement duplicates another record")
            known.add(text)
        topics = {r["scope"]:(r["id"],updated.get(r["id"],r["text"])) for r in retained
                  if r.get("source") == "skill-user" and r.get("scope","").startswith("topic:")}
        for n, value in enumerate(values, 1):
            label = f"{area}[{n}] "
            scope = None
            if type(value) is dict:
                check(area in ("active","pending") and set(value)=={"topic","text"} and
                      state.valid_text(value["topic"]) and len(value["topic"])<=96,
                      label+"topic and text are supported for active or pending")
                scope = "topic:" + unicodedata.normalize("NFC", value["topic"].strip())
                value = value["text"]
            check(state.valid_text(value), label+"keep only approved, short excerpts")
            text = value.strip()
            if scope in topics:
                prior, original = topics[scope]
                check(original == text, label+f"topic already recorded as {prior}. Skip paraphrases, use replace with revision and quote for changes")
                continue
            if scope in reserved:
                raise ValueError(label+f"topic still in another section as {reserved[scope]}. Explicitly resolve the old record")
            if scope:
                # Do not guess whether a path with the object prefix dropped means the same rule.
                suffix = "/" + scope.removeprefix("topic:")
                match = next((uid for full,uid in reserved.items() if full.endswith(suffix)),None)
                if match:
                    raise ValueError(label+f"possibly shortened topic of {match}. Reuse that id for a change or qualify a distinct object")
            if scope is None and text in known:
                continue
            check(text not in known, label+"existing text has another scope. Read the record and reuse its id")
            known.add(text)
            uid = f"{prefix}{s['revision']+1}_{n}"
            check(uid not in old, "id conflict")
            row = dict(id=uid, source="skill-user", text=text, evidence=text)
            if scope:
                row["scope"] = scope
                topics[scope] = uid, text
                reserved[scope] = uid
            if area=="open":
                row.update(status="todo", scope="text")
            if area=="pending":
                row.update(status="deferred")
            changes.setdefault(area, []).append(row)
    if len(changes)==1:
        check(s["revision"]>0, "no task data provided")
        return s
    for area,other in (("active","pending"),("pending","active")):
        if not changes.get(area):
            continue
        other_rows = {row["id"]:row for row in s[other] if row["id"] not in revoke}
        other_rows.update((row["id"],row) for row in changes.get(other,[]))
        occupied = {k:row["id"] for row in other_rows.values() for k in identities(row)}
        for row in changes[area]:
            for key in identities(row):
                if key in occupied:
                    raise ValueError(f"review {occupied[key]} in {other} before changing its classification")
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
    p.add_argument("--session", help="stable identifier for an independent conversation")
    display = p.add_mutually_exclusive_group()
    display.add_argument("--full", action="store_true", help="unpaged JSON for controlled consumers")
    display.add_argument("--cursor", help="next token from this task revision, with read only")
    p.add_argument("--input", help="UTF-8 JSON file, defaults to stdin for data commands")
    args = p.parse_args()
    try:
        project = Project(args.workspace, args.root, args.session)
        check(args.cursor is None or args.action=="read", "use read --cursor to continue")
        payload = None
        if args.action in WRITES:
            payload = json.loads(state.read_input(args.input))
        result = project.use(args.action, payload, args.task, args.input)
        failed = bool(result.get("rejected"))
        if "task" in result and "active" in result:
            st = project.store(result["task"])
            used = st.file.stat().st_size
            if used >= state.LIMIT*.8:
                result["capacity"] = dict(bytes=used,limit=state.LIMIT,
                    warning="接近容量上限。核实后清理过期条款或旧材料，保留在途记录。")
        if not args.full:
            result = load("pages").pages(result, project.store("index").workspace, args.cursor)
        print(json.dumps(result, ensure_ascii=False, separators=(",",":")))
        return 2 if failed else 0
    except (KeyError, TypeError, ValueError, OSError, RecursionError) as ex:
        print(json.dumps(dict(error=str(ex), proceed=False),ensure_ascii=False))
        return 2


if __name__ == "__main__":
    sys.exit(main())
