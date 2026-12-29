"""Host-only evidence adapter. A receipt authorizes neither a new attempt nor content disclosure."""
import copy, hashlib, json, os, tempfile
from pathlib import Path

def canonical(value):
    return json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(",",":"),allow_nan=False).encode("utf-8")

def checksum(value):
    return hashlib.sha256(canonical(value)).hexdigest()

def valid(lines):
    return (type(lines) is list and 1<=len(lines)<=12 and
            all(type(t) is str and len(t)<=1024 and "\n" not in t and "\r" not in t for t in lines)
            and any(t.strip() for t in lines))

class Archive:
    """Immutable short, display-approved text on a trusted local filesystem. No credentials."""
    def __init__(self,store):
        self.store=store
        self.root=store.folder/("results-"+checksum(store.task))
    def binding(self,key,op):
        if op["status"]!="confirmed" or not op["receipt"]:raise ValueError("no terminal confirmation")
        return dict(workspace=self.store.workspace,task=self.store.task,key=key,scope=op["scope"],receipt=op["receipt"])
    def path(self,binding):
        return self.root/(checksum(binding)+".json")
    def publish(self,key,scope,receipt,lines):
        op=self.store.read()["operations"][key]
        b=self.binding(key,op)
        if (scope,receipt)!=(b["scope"],b["receipt"]):raise ValueError("different operation")
        if not valid(lines):raise ValueError("use an approved reference for unsupported content")
        record=dict(binding=b,lines=list(lines))
        data=canonical(dict(record=record,digest=checksum(record)))
        target=self.path(b)
        if len(data)>65536:raise ValueError("oversize evidence")
        self.root.mkdir(mode=0o700,parents=True,exist_ok=True)
        if not target.exists():
            tmp=None
            try:
                with tempfile.NamedTemporaryFile(dir=self.root,prefix=".unpublished-",delete=False) as f:
                    tmp=Path(f.name)
                    f.write(data)
                    f.flush()
                    os.fsync(f.fileno())
                try:os.link(tmp,target)
                except FileExistsError:pass
            finally:
                if tmp is not None:tmp.unlink(missing_ok=True)
        if self.retrieve(key,op)!=lines:raise ValueError("immutable result differs")
        return checksum(record)
    def retrieve(self,key,op):
        binding=self.binding(key,op)
        path=self.path(binding)
        if path.is_symlink():raise ValueError("unexpected evidence link")
        try:
            with path.open("rb") as f:raw=f.read(65537)
        except FileNotFoundError:return None
        if len(raw)>65536:raise ValueError("oversize evidence")
        obj=json.loads(raw.decode("utf8"))
        row=obj["record"]
        if row["binding"]!=binding or checksum(row)!=obj["digest"] or not valid(row["lines"]):
            raise ValueError("unverified result")
        return row["lines"]

def reconcile(op,remote):
    """A negative read replica cannot disprove a prior attempt. Never authorizes a retry."""
    local=op["status"]
    observed=remote.get("status")
    base={"status":local,"may_resubmit":False}
    if local=="confirmed":
        base.update(receipt=op["receipt"],conflict=observed!="confirmed" or remote.get("receipt")!=op["receipt"])
    elif local=="unknown":
        base.update(conflict=observed not in ("pending","unknown","accepted"),notice="结果未知，不得重提或断言未执行")
    elif local=="revoked":base.update(conflict=observed=="confirmed")
    else:base.update(conflict=observed!="not_submitted")
    return base

class Bridge:
    """Instantiate for each turn. The host must authenticate the lookup and the order mapping."""
    def __init__(self,store,lookup,retire=lambda key:(),allow_text=lambda key:False):
        self.store=store
        self.lookup=lookup
        self.retire=retire
        self.allow_text=allow_text
        self.archive=Archive(store)
        self.cache={}
    def check(self,key):
        op=self.store.read()["operations"][key]
        binding=(key,op["scope"],op["status"],op["receipt"])
        if binding not in self.cache:
            try:result=self.lookup(key,op["scope"])
            except (OSError,TimeoutError):result={"status":"unknown"}
            if not isinstance(result,dict):result={"status":"unknown"}
            if (op["status"]=="unknown" and result.get("status")=="confirmed" and
                type(result.get("receipt")) is str and result["receipt"].strip()):
                self.store.confirm(key,op["scope"],result["receipt"],retire=self.retire(key))
                op=self.store.read()["operations"][key]
                binding=(key,op["scope"],op["status"],op["receipt"])
            decision=reconcile(op,result)
            if op["status"]=="ready":
                snap=self.store.read()["operations"]
                if snap.get(key)!=op:raise ValueError("changed order, reload")
                waiting=[dep for dep in op["requires"] if snap[dep]["status"]!="confirmed"]
                first=not waiting and not decision["conflict"]
                decision.pop("may_resubmit")
                decision.update(first_submission_allowed=first,waiting=waiting,
                    notice="尚未执行，有效授权下执行首次提交一次" if first else "核实依赖或查询冲突，暂不提交")
            self.cache[binding]=decision
        return copy.deepcopy(self.cache[binding])
    def read(self,turn=None):
        s=self.store.read()
        # Only unresolved operations require a live look-up on resume.
        checked={k:self.check(k) for k,op in s["operations"].items() if op["status"]=="unknown"}
        s=turn.read() if turn is not None else self.store.read()
        for key,op in s["operations"].items():
            if op["status"]=="ready":op["notice"]="尚未执行，核对授权与依赖后首次提交一次"
            observed=checked.get(key)
            if observed and observed["status"]==op["status"] and observed.get("receipt")==op["receipt"]:
                op.update(observed)
            if op["status"]=="confirmed" and self.allow_text(key):
                try:
                    lines=self.archive.retrieve(key,op)
                except (ValueError,OSError,KeyError,TypeError,RecursionError):
                    op["evidence_state"]="unverified"
                else:
                    op["evidence_state"]="missing" if lines is None else "verified"
                    if lines is not None:op["verified_lines"]=lines
        return s
