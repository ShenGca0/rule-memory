"""Bound the normal CLI view. Keep the full in-process snapshot and never split one record."""
import hashlib
import json

BUDGET = 6400
AREAS = ("pending", "open", "active")
LEDGERS = ("local", "operations")


def size(value):
    return len(json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf8"))


def pages(data, workspace, cursor=None):
    if "task" not in data or "active" not in data:
        if cursor is not None:
            raise ValueError("restore the original task before reading another page")
        return data
    if not cursor and size(data) <= BUDGET:
        return data
    header = {k:v for k,v in data.items() if k not in (*AREAS,*LEDGERS,"check_receipts","updates","rejected")}
    for k in ("updates","rejected"):
        if k in data:
            header[k+"_count"] = len(data[k])
            if data[k]:
                header[k+"_first"] = data[k][0]
    # The offset excludes reconciliation notes; future pages read the saved snapshot only.
    rows = []
    tail = []
    for area in LEDGERS:
        for key,note in data.get(area,{}).items():
            dest = rows if note["status"] in ("unknown","ready") else tail
            dest.append((area,key,note))
    for area in AREAS:
        for row in data[area]:
            rows.append((area,None,row))
    rows.extend(tail)
    seed = f"{workspace}/{data['task']}/{data['revision']}"
    tag = hashlib.sha256(seed.encode()).hexdigest()[:24]
    index = 0
    if cursor is not None:
        prefix,_,value = cursor.partition(".")
        if prefix != tag or not value.isdecimal() or len(value)>7 or not 0<int(value)<len(rows):
            raise ValueError("invalid or stale page. Restart with resume")
        index = int(value)
    counts = {k:len(data[k]) for k in (*AREAS,*LEDGERS) if k in data}
    header["page"] = dict(start=index,total=len(rows),counts=counts,next=None,
        instruction="next 非空就用 read --cursor 读取下一页。核对全部页面后再行动。")
    out = dict(header,**{k:[] for k in AREAS},**{k:{} for k in LEDGERS if k in data})
    used = size(out) + 120
    for i in range(index,len(rows)):
        area,key,item = rows[i]
        cost = size(item) + 6 + 2*len(key or "")
        if i>index and used+cost>BUDGET:
            out["page"]["next"] = tag+"."+str(i)
            break
        if key is None:
            out[area].append(item)
        else:
            out[area][key] = item
            if area=="local" and item["status"]=="unknown":
                out.setdefault("check_receipts",[]).append(key)
        used += cost
    return out
