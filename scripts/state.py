"""Local task snapshot. Requires Python 3.10+ and no external packages."""
from __future__ import annotations
import argparse, copy, hashlib, json, os, re, sys, tempfile, time
from pathlib import Path

AREAS=("active","pending","open")
STATES={"pending":{"prepared","asked","deferred","skipped"},"open":{"todo","waiting","unknown"}}
FIELDS={"id","text","source","scope","status","question","answer","conclusion","evidence"}
KEY=re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}")
LIMIT=128*1024
KEEP=8
SHORT=512

def check(ok,msg):
    if not ok: raise ValueError(msg)

def read_input(path=None):
    """Cap file and standard input reads before decoding, even for invalid input."""
    if path:
        with Path(path).open("rb") as stream:
            raw=stream.read(LIMIT+1)
    else:
        raw=sys.stdin.buffer.read(LIMIT+1)
    check(len(raw)<=LIMIT,"input too large")
    return raw.decode("utf-8-sig")

def clean(obj):
    check(type(obj) is dict,"JSON object required")
    return obj

def validate(area,row):
    clean(row)
    check(set(row)<=FIELDS,"unsupported record field")
    check(all(type(v) is str and 0<len(v.strip())<=4000 for v in row.values()),"use nonempty strings up to 4000 characters")
    check(KEY.fullmatch(row.get("id","")),"bad record id")
    check("source" in row and "text" in row,"text and source required")
    if area in STATES:check(row.get("status") in STATES[area],"bad status in "+area)
    else:check("status" not in row,"active records have no status")
    if area=="pending" and row.get("status") in ("prepared","asked"):
        check("question" in row and "scope" in row,"questions require scope and question")
    if "answer" in row:
        check(all(k in row for k in ("question","scope","conclusion")),"preserve question, scope and conclusion with answer")
    if "question" in row and area=="active":check("answer" in row,"unanswered questions belong in pending")

def key_ok(val):
    return type(val) is str and bool(KEY.fullmatch(val))

def valid_text(val):
    return type(val) is str and bool(val.strip()) and len(val)<=512

def validate_ops(ops):
    """Host-owned. Insertion order is the dependency order in this store."""
    clean(ops)
    previous={}
    seen=set()
    retired=set()
    for key,op in ops.items():
        check(key_ok(key) and type(op) is dict,"invalid operation")
        check(set(op)=={"scope","requires","repeat_of","status","receipt","retired"},"bad operation fields")
        stage=op["status"]
        check(stage in ("ready","unknown","confirmed","revoked"),"bad operation state")
        scope=op["scope"]
        check(valid_text(scope) and scope==scope.strip(),"invalid canonical scope")
        prior=previous.get(scope)
        check(op["repeat_of"]==prior,"same scope needs explicit new authorization linked to prior operation")
        if prior:
            check(ops[prior]["status"] in ("confirmed","revoked"),"prior operation unresolved")
        previous[scope]=key
        deps=op["requires"]
        check(type(deps) is list and all(key_ok(d) and d in seen for d in deps) and len(set(deps))==len(deps),"bad dependencies")
        if stage in ("unknown","confirmed"):
            check(all(ops[d]["status"]=="confirmed" for d in deps),"dependency not confirmed")
        binds=op["retired"]
        check(type(binds) is list and all(key_ok(k) and k not in retired for k in binds)
              and len(set(binds))==len(binds),"invalid retirement")
        if stage=="confirmed":check(valid_text(op["receipt"]),"trusted receipt required")
        else:check(op["receipt"] is None and not binds,"unconfirmed receipt")
        retired.update(binds)
        seen.add(key)
    return retired

def validate_local(local,ops):
    # Advisory notes belong to the user of the skill. Never use them as trusted operations.
    clean(local)
    previous={}
    for key,entry in local.items():
        check(key_ok(key) and key not in ops,"ambiguous order")
        check(set(clean(entry))=={"status","scope","receipt","repeat_of","closed"},"bad note")
        status=entry["status"]
        scope=entry["scope"]
        check(valid_text(scope) and scope==scope.strip(),"missing scope")
        check(status in ("confirmed","unknown"),"invalid status")
        if status=="unknown":
            check(entry["receipt"] is None and entry["closed"] is None,"unconfirmed note")
        else:
            check(valid_text(entry["receipt"]),"missing receipt")
            check(entry["closed"] is None or key_ok(entry["closed"]),"bad closure")
        prior=previous.get(scope)
        check(entry["repeat_of"]==prior and (not prior or local[prior]["status"]=="confirmed"),"verify repeat grant")
        previous[scope]=key
    check(not any(o["scope"] in previous for o in ops.values()),"reconcile before switching modes")


def validate_snapshot(s,workspace,task):
    clean(s)
    if s.get("schema")==1 and "materials" not in s:
        s.update(schema=2,materials=[])
    if s.get("schema")==2 and "operations" not in s:
        s.update(schema=3,operations={})
    fields={"operations","schema","workspace","task","revision","materials",*AREAS}
    if s.get("schema")==4:
        fields.add("local")
        validate_local(s.get("local"),s["operations"])
    check(set(s)==fields,"invalid snapshot shape")
    check(s["schema"] in (3,4) and s["workspace"]==workspace and s["task"]==task,"task binding mismatch")
    check(type(s["materials"]) is list and len(s["materials"])<=KEEP,"invalid material count")
    last=0
    for item in s["materials"]:
        check(type(item) is dict and set(item)=={"seq","text"},"invalid material")
        check(type(item["seq"]) is int and last<item["seq"]<=s["revision"],"invalid source sequence")
        check(type(item["text"]) is str and 0<len(item["text"])<=SHORT,"invalid source text")
        last=item["seq"]
    check(type(s["revision"]) is int and s["revision"]>=0,"bad revision")
    ids=validate_ops(s["operations"])
    for a in AREAS:
        check(type(s[a]) is list,"invalid list")
        for row in s[a]:
            validate(a,row)
            check(row["id"] not in ids,"duplicate record id")
            ids.add(row["id"])
    return s

class Store:
    def __init__(self,workspace,task,root=None):
        check(type(task) is str and KEY.fullmatch(task),"use a stable task slug, e.g. project-42")
        path=Path(workspace).resolve(strict=True)
        check(path.is_dir(),"workspace must exist")
        self.workspace=hashlib.sha256(os.path.normcase(str(path)).encode()).hexdigest()
        self.task=task
        base=Path(root) if root else Path(os.getenv("LOCALAPPDATA") or Path.home()/".local"/"share")/"rule-memory"
        self.folder=base.resolve()/self.workspace
        self.file=self.folder/("task-"+hashlib.sha256(task.encode()).hexdigest()+".json")
    def read(self):
        check(not self.file.is_symlink(),"invalid snapshot link")
        try:
            with self.file.open("rb") as fp:raw=fp.read(LIMIT+1)
        except FileNotFoundError:
            if self.file.is_symlink():raise ValueError("invalid snapshot link")
            return dict(schema=3,operations={},workspace=self.workspace,task=self.task,revision=0,active=[],pending=[],open=[],materials=[])
        check(len(raw)<=LIMIT,"snapshot too large")
        return validate_snapshot(json.loads(raw.decode("utf-8")),self.workspace,self.task)
    def observe(self,text):
        """Only a bound host may supply a user message. Keep short inputs as data, never as grants."""
        check(type(text) is str and text.strip(),"missing source text")
        if len(text)>SHORT:
            return {"stored":False,"seq":None,"reason":"input too long; preserve needed excerpts explicitly"}
        state=self._mutate({"revision":self.read()["revision"]},observed=text)
        return {"stored":True,"seq":state["revision"]}

    def purge_materials(self,revision):
        return self._mutate({"revision":revision},purge=True)

    def save_bound(self,delta,seq,source_text=None):
        """Bind to a turn, without asserting that the model correctly interpreted it."""
        delta=copy.deepcopy(clean(delta))
        state=self.read()
        check(delta.get("revision")==state["revision"],"stale revision; read again")
        message=next((m for m in state["materials"] if m["seq"]==seq),None)
        check(set(delta)<=set(AREAS)|{"revision","remove","reason"},"unknown patch field")
        if not any(delta.get(a) for a in AREAS) and not delta.get("remove"):
            check(all(type(delta.get(a,[])) is list for a in AREAS),"invalid list")
            check(type(delta.get("remove",[])) is list,"invalid remove")
            return state
        long_source=seq is None and type(source_text) is str and len(source_text)>SHORT
        if long_source:
            check(not delta.get("remove"),"unbound deletion rejected; verify separately")
            message={"text":source_text}
        else:
            check(message is not None and type(seq) is int,"missing input; skip background or supply the original long message and a line")
            check(seq==state["materials"][-1]["seq"],"stale input binding")
        old={v["id"]:(a,v) for a in AREAS for v in state[a]}
        changes=0
        for a in AREAS:
            entries=delta.get(a,[])
            check(type(entries) is list,"records must be lists")
            keep=[]
            for item in entries:
                clean(item)
                check("source" not in item and "evidence" not in item,"source is host-bound")
                row=item.pop("line",None)
                quote=message["text"]
                if long_source:check(row is not None,"long source needs an explicit line number; skip unrelated background")
                if row is not None:
                    parts=quote.splitlines()
                    check(type(row) is int and 1<=row<=len(parts) and parts[row-1].strip(),"invalid line; omit line to use entire message")
                    quote=parts[row-1]
                check(len(quote)<=SHORT,"line too large; use a reviewed short excerpt")
                tag="long-r"+str(state["revision"]) if long_source else str(seq)
                item.update(source="model@turn/"+tag+("/"+str(row) if row else ""),evidence=quote)
                if a=="pending":item.setdefault("status","deferred")
                if a=="open":item.setdefault("status","todo")
                validate(a,item)
                prior=old.get(item["id"])
                if prior and prior[0]==a and all(prior[1].get(k)==item.get(k) for k in FIELDS-{"source","evidence"}):
                    continue
                keep.append(item)
                changes+=1
            delta[a]=keep
        if not changes and not delta.get("remove"):
            check(set(delta)<=set(AREAS)|{"revision","remove","reason"},"unknown patch field")
            return state
        return self.patch(delta)

    def patch(self,delta,source_text=None,*,observed_quote=None):
        clean(delta)
        check(set(delta)<=set(AREAS)|{"revision","remove","reason"},"unknown patch field")
        check(type(delta.get("revision")) is int,"revision required")
        if source_text is not None:
            check(type(source_text) is str and source_text.strip(),"missing current message")
            for area in AREAS:
                check(type(delta.get(area,[])) is list,"records must be lists")
                for row in delta.get(area,[]):
                    quote=clean(row).get("evidence","")
                    check(type(quote) is str and quote.strip() and quote in source_text,
                          "evidence must be an exact quote from THIS user message. Drop repeated rows and check all new clauses.")
        if observed_quote is not None:
            check(valid_text(observed_quote), "invalid receipt or correction text")
        return self._mutate(delta,observed_quote=observed_quote)

    # Privileged host API. Never expose these transitions to an untrusted tool caller.
    def authorize(self,key,scope,*,requires=(),repeat_of=None):
        """Host is responsible for checking current user authority and canonical scope."""
        check(key_ok(key) and type(requires) in (tuple,list),"invalid authorization")
        spec=dict(scope=scope,requires=list(requires),repeat_of=repeat_of)
        s=self.read()
        old=s["operations"].get(key)
        if old is not None:
            check(all(old[f]==v for f,v in spec.items()),"operation key already bound")
            return s
        def add(snapshot):
            snapshot["operations"][key]=dict(**spec,status="ready",receipt=None,retired=[])
        return self._mutate({"revision":s["revision"]},host=add)

    def _bound(self,key,scope):
        check(key_ok(key),"bad key")
        s=self.read()
        op=s["operations"].get(key)
        check(op is not None and op["scope"]==scope,"unbound or wrong operation")
        return s,op

    def revoke(self,key,scope):
        s,op=self._bound(key,scope)
        check(op["status"]=="ready","already claimed or revoked")
        return self._mutate({"revision":s["revision"]},host=lambda x:x["operations"][key].update(status="revoked"))

    def claim(self,key,scope):
        """Write uncertainty BEFORE touching the receiver. Only the winning writer continues."""
        s,op=self._bound(key,scope)
        if op["status"]!="ready":
            return {"dispatch":False,"status":op["status"],"receipt":op["receipt"]}
        missing=[d for d in op["requires"] if s["operations"][d]["status"]!="confirmed"]
        if missing:return {"dispatch":False,"status":"blocked","missing":missing}
        self._mutate({"revision":s["revision"]},host=lambda x:x["operations"][key].update(status="unknown"))
        token=hashlib.sha256(json.dumps([s["workspace"],self.task,key,scope],ensure_ascii=False,separators=(",",":")).encode()).hexdigest()
        return {"dispatch":True,"status":"unknown","idempotency_key":token}

    def confirm(self,key,scope,receipt,*,retire=()):
        """Trusted terminal success only. Close only exact open rows, never conditions or questions."""
        s,op=self._bound(key,scope)
        check(valid_text(receipt) and op["status"] in ("unknown","confirmed"),"verification required")
        check(op["receipt"] in (None,receipt),"receipt changed")
        check(type(retire) in (tuple,list),"invalid bindings")
        selected=set()
        lookup={r["id"]:r for r in s["open"]}
        for expected in retire:
            k=clean(expected).get("id")
            check(key_ok(k),"invalid open id")
            if k in op["retired"]:continue
            check(lookup.get(k)==expected and "question" not in expected,"changed or unresolved open row")
            selected.add(k)
        if op["status"]=="confirmed" and not selected:return s
        def close(state):
            current=state["operations"][key]
            current.update(status="confirmed",receipt=receipt)
            current["retired"].extend(sorted(selected))
            state["open"]=[o for o in state["open"] if o["id"] not in selected]
        return self._mutate({"revision":s["revision"]},host=close)

    def dispatch(self,key,scope,send,*,retire=()):
        """send(token) returns a verified terminal receipt ID or None. Exceptions leave 'unknown'."""
        gate=self.claim(key,scope)
        if not gate["dispatch"]:return gate
        proof=send(gate["idempotency_key"])
        if proof is not None:
            self.confirm(key,scope,proof,retire=retire)
            gate.update(status="confirmed",receipt=proof)
        return gate

    def _mutate(self,delta,observed=None,purge=False,host=None,observed_quote=None):
        check(type(delta.get("revision")) is int,"revision required")
        self.folder.mkdir(mode=0o700,parents=True,exist_ok=True)
        lock=self.file.with_suffix(".lock")
        try: fd=os.open(lock,os.O_EXCL|os.O_CREAT|os.O_WRONLY,0o600)
        except FileExistsError:
            try:age=str(max(0,int(time.time()-lock.lstat().st_mtime)))+"s"
            except OSError:age="unknown"
            raise ValueError(f"snapshot locked at {lock} (age={age}). Inspect the writer before retry") from None
        try:
            os.close(fd)
            s=self.read()
            check(delta["revision"]==s["revision"],"stale revision; read again")
            if host is not None:
                host(s)
            elif observed is not None:
                s["materials"]=(s["materials"]+[dict(seq=s["revision"]+1,text=observed)])[-KEEP:]
            elif purge:
                s["materials"]=[]
            else:
                entries={e["id"]:(a,e) for a in AREAS for e in s[a]}
                removes=delta.get("remove",[])
                check(type(removes) is list and all(isinstance(k,str) for k in removes),"bad remove")
                if removes:
                    check(type(delta.get("reason")) is str and delta["reason"].strip(),"removal requires reason")
                touched=set()
                before=dict(entries)
                for k in removes:
                    check(k in entries,"unknown removal")
                    del entries[k]
                    touched.add(k)
                for a in AREAS:
                    rows=delta.get(a,[])
                    check(type(rows) is list,"use array for "+a)
                    for row in rows:
                        validate(a,row)
                        k=row["id"]
                        check(k not in touched,"duplicate change")
                        if k in entries:
                            oldarea,old=entries[k]
                            if "question" in old:
                                check(old["question"]==row.get("question") and old.get("scope")==row.get("scope"),"question or scope changed; use new id")
                                if oldarea=="pending" and a!="pending":
                                    check("answer" in row,"resolution requires an answer")
                        entries[k]=(a,row)
                        touched.add(k)
                for key,note in s.get("local",{}).items():
                    if note["status"]=="unknown":
                        for old in s["open"]:
                            if old["source"]=="work-order" and old["text"]==key+" / "+note["scope"]:
                                check(old["id"] not in touched,"reconcile the original receipt first")
                check(touched,"empty change")
                for a in AREAS:s[a]=[r for kind,r in entries.values() if kind==a]
                check(entries!=before,"no change; do not resend previous records. Check the latest message for new clauses.")
            if observed_quote is not None:
                s["materials"]=(s["materials"]+[dict(seq=s["revision"]+1,text=observed_quote)])[-KEEP:]
            s["revision"]+=1
            validate_snapshot(s,self.workspace,self.task)
            data=(json.dumps(s,ensure_ascii=False,indent=2)+"\n").encode("utf-8")
            if len(data)>LIMIT:
                # First recover whitespace. Only a retirement can roll out older material early.
                def compact():
                    return (json.dumps(s,ensure_ascii=False,separators=(",",":"))+"\n").encode("utf8")
                data=compact()
                if observed_quote is not None and delta.get("remove"):
                    while len(data)>LIMIT and len(s["materials"])>1:
                        s["materials"].pop(0)
                        data=compact()
            check(len(data)<=LIMIT,"snapshot too large; no truncation")
            with tempfile.NamedTemporaryFile(dir=self.folder,prefix=".snapshot-",delete=False) as tmp:
                try:
                    tmp.write(data)
                    tmp.flush()
                    os.fsync(tmp.fileno())
                except BaseException:
                    tmp.close()
                    Path(tmp.name).unlink(missing_ok=True)
                    raise
            try:os.replace(tmp.name,self.file)
            finally:Path(tmp.name).unlink(missing_ok=True)
            return s
        finally:lock.unlink(missing_ok=True)

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation",choices=["read","patch","observe","save","purge-materials"])
    parser.add_argument("--task",required=True)
    parser.add_argument("--workspace",default=".")
    parser.add_argument("--root",help="override the local state directory")
    parser.add_argument("--input",help="UTF-8 change file, defaults to stdin")
    parser.add_argument("--source-file",help="check every upsert's evidence against this UTF-8 user message")
    parser.add_argument("--seq",type=int,help="source sequence from observe, for save")
    parser.add_argument("--revision",type=int,help="required for purge-materials")
    args=parser.parse_args()
    try:
        store=Store(args.workspace,args.task,args.root)
        if args.operation=="read":state=store.read()
        elif args.operation=="purge-materials":state=store.purge_materials(args.revision)
        else:
            raw=read_input(args.input)
            source=read_input(args.source_file) if args.source_file else None
            if args.operation=="observe":state=store.observe(raw)
            elif args.operation=="save":state=store.save_bound(json.loads(raw),args.seq,source)
            else:state=store.patch(json.loads(raw),source)
        print(json.dumps(state,ensure_ascii=False))
    except (OSError,ValueError,TypeError,RecursionError) as e:
        print(json.dumps({"error":str(e)},ensure_ascii=False),file=sys.stderr)
        raise SystemExit(2)

if __name__=="__main__":main()
