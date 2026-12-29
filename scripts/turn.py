"""Attach only to trusted user turns. Pinned version for append, explicit read for overwrites."""
class Turn:
    def __init__(self,store,text,protected=()):
        self.store=store
        self.source=text
        self.protected=frozenset(protected)
        self.event=store.observe(text)
        self.seq=self.event["seq"]
        self.revision=self.seq if self.seq is not None else store.read()["revision"]
        self.seen=None

    def read(self):
        s=self.store.read()
        self.revision=self.seen=s["revision"]
        return s

    def save(self,delta):
        if type(delta) is not dict:raise ValueError("object required")
        removals=delta.get("remove",[])
        if type(removals) is not list or not all(type(i) is str for i in removals):
            raise ValueError("invalid remove")
        touched=set(removals)
        for area in ("active","open","pending"):
            records=delta.get(area,[])
            if type(records) is not list:raise ValueError("invalid rows")
            for row in records:
                if type(row) is not dict or type(row.get("id")) is not str:raise ValueError("id required")
                touched.add(row["id"])
        if touched & self.protected:raise ValueError("reserved for host reconciliation")
        if self.seen!=self.revision:
            current=self.store.read()
            if removals or any(r["id"] in touched for a in ("active","pending","open") for r in current[a]):
                raise ValueError("read_task before changing an existing item")
        data={"revision":self.revision,**delta}
        if data["revision"]!=self.revision:raise ValueError("stale revision, read again")
        state=self.store.save_bound(data,self.seq,source_text=self.source)
        self.revision=state["revision"]
        return state
