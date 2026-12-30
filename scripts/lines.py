"""Append-only multi-clause capture. No labels or linguistic heuristics. Use Turn for updates."""
import hashlib


def capture(turn,selection,retire=None):
    areas=("active","pending","open")
    if type(selection) is not dict or set(selection)-set(areas):raise ValueError("invalid selection")
    if turn.seq is None:raise ValueError("use short input batches or explicit excerpts")
    lines=turn.source.splitlines()
    state=turn.read()
    old={z["id"]:(a,z["text"]) for a in areas for z in state[a]}
    assigned=set()
    changes={a:[] for a in areas}
    for area in areas:
        nums=selection.get(area,[])
        if type(nums) is not list:raise ValueError("list required")
        for n in nums:
            if type(n) is not int or not 1<=n<=len(lines) or not lines[n-1].strip():raise ValueError("invalid line")
            if n in assigned:raise ValueError("same line classified twice")
            assigned.add(n)
            key=f"m{turn.seq}r{n}"
            txt=lines[n-1]
            if key in old:
                if old[key]!=(area,txt):raise ValueError("existing line, use a reviewed revision")
                continue
            changes[area].append(dict(id=key,line=n,text=txt))
    if retire:
        if retire not in state["pending"]:
            raise ValueError("review row changed")
        changes.update(remove=[retire["id"]],reason="Reclassified the same complete source batch")
    return turn.save(changes)

def classify(turn, selection, retire=None):
    """Account for every line. No labels in the source, no dictionary or inferred permissions."""
    if not isinstance(selection, dict) or set(selection)!={"labels"}:
        raise ValueError("labels required")
    labels=selection["labels"]
    raw=turn.source.splitlines()
    if (type(labels) is not str or not raw
        or len(labels)!=len(raw) or set(labels)-set("RPX")
        or any(not v.strip() and labels[i]!="X" for i,v in enumerate(raw))):
        raise ValueError(f"exactly {len(raw)} letters R/P/X required for nonempty lines")
    areas={"R":"active","P":"pending"}
    data={area:[i for i,k in enumerate(labels,1) if k==mark] for mark,area in areas.items()}
    # An idempotent retry may not silently reassign an existing line to X.
    old=turn.read()
    ids={row["id"] for area in ("active","pending","open") for row in old[area]}
    if any(k=="X" and f"m{turn.seq}r{i}" in ids for i,k in enumerate(labels,1)):
        raise ValueError("existing line requires explicit revision")
    return capture(turn,data,retire)


def checklist(snapshot):
    """Exact text for display. No language-model paraphrase or semantic deduplication."""
    return {area:[row["text"] for row in snapshot[area]] for area in ("active","pending")}


def _labels(source, selection):
    """Index nonempty lines without renumbering. Ambiguous excerpts need a physical line number."""
    if type(selection) is not dict or set(selection)!={"items"}:
        raise ValueError("items required")
    items=selection["items"]
    raw=source.splitlines()
    n=sum(bool(v.strip()) for v in raw)
    if not n or type(items) is not list or len(items)!=n:
        raise ValueError(f"each of the {n} nonempty lines needs one item")
    labels=["" if v.strip() else "X" for v in raw]
    seen={}
    for pair in items:
        if type(pair) is not dict or set(pair) not in ({"quote","mark"},{"quote","mark","line"}):
            raise ValueError("use quote, mark and optionally line")
        quote=pair["quote"]
        if type(quote) is not str or not quote.strip():
            raise ValueError("use an exact nonempty excerpt")
        if "line" in pair:
            line=pair["line"]
            if type(line) is not int or not 1<=line<=len(raw) or quote not in raw[line-1]:
                raise ValueError("line does not match the original excerpt")
            hits=[line-1]
        else:
            hits=[i for i,line in enumerate(raw) if quote in line]
        if len(hits)!=1 or labels[hits[0]]:
            raise ValueError(f"copy one distinct longer literal excerpt per line, check {quote[:40]!r}")
        mark=pair["mark"]
        if mark not in ("明确","待定","跳过"):
            raise ValueError("mark must be 明确, 待定, or 跳过")
        idx=hits[0]
        text=raw[idx].strip()
        if text in seen:
            if seen[text]!=mark:raise ValueError("duplicate lines with different labels need review")
            labels[idx]="X"
        else:
            seen[text]=mark
            labels[idx]={"明确":"R","待定":"P","跳过":"X"}[mark]
    return {"labels":"".join(labels)}


def identify(turn, selection):
    return classify(turn, _labels(turn.source, selection))


def collect_checked(turn, selection):
    """CLI fallback. A classification format error must not silently discard an approved batch."""
    if turn.seq is None:
        raise ValueError("split the source into batches of at most 512 characters")
    source=turn.source
    key="review_"+hashlib.sha256(source.encode("utf8")).hexdigest()[:40]
    snapshot=turn.read()
    current=next((r for area in ("active","pending","open") for r in snapshot[area] if r["id"]==key),None)
    if current and not (current in snapshot["pending"] and current.get("scope")=="capture-review"
                        and current.get("text")==current.get("evidence")==source
                        and current.get("status")=="deferred" and "question" not in current
                        and "answer" not in current and "conclusion" not in current):
        raise ValueError("review row changed, inspect before revising")
    try:
        labels=_labels(source,selection)
    except ValueError as err:
        if not current:
            turn.save({"pending":[dict(id=key,text=source,scope="capture-review",status="deferred")]})
        raise ValueError(f"unclassified, held for review as {key}: {err}") from err
    return classify(turn, labels, current)


def collect_batch(store, source, items):
    """Standalone CLI path. Commit the quote and classified records in one revision."""
    if type(source) is not str or not source.strip() or len(source)>512:
        raise ValueError("use a non-empty batch of up to 512 characters")
    snap=store.read()
    rev=snap["revision"]
    delta={"revision":rev}
    key="review_"+hashlib.sha256(source.encode("utf8")).hexdigest()[:40]
    previous=next((row for row in snap["pending"] if row["id"]==key),None)
    if previous and not (previous.get("scope")=="capture-review" and previous.get("status")=="deferred"
                         and previous["text"]==previous.get("evidence")==source
                         and previous["source"].startswith("model@turn/")
                         and not {"question","answer","conclusion"}.intersection(previous)):
        raise ValueError("review row changed, inspect before revising")
    try:
        labels=_labels(source,{"items":items})["labels"]
    except ValueError as exc:
        if not previous:
            delta["pending"]=[dict(id=key,text=source,scope="capture-review",status="deferred",
                                   evidence=source,source=f"model@turn/{rev+1}")]
            store.patch(delta, source_text=source, observed_quote=source)
        raise ValueError(f"unclassified, held for review as {key}: {exc}") from exc
    if previous:
        delta.update(remove=[key],reason="Reviewed the original source and classified all lines")
    for i,(mark,text) in enumerate(zip(labels,source.splitlines()),1):
        if mark=="X":continue
        area="active" if mark=="R" else "pending"
        other="pending" if mark=="R" else "active"
        if any(r["id"]!=key and r.get("scope")!="capture-review" and r["text"].strip()==text.strip()
               for r in snap[other]):
            raise ValueError(f"line {i} already in {other}. Resolve the original entry first")
        if any(row["id"]!=key and row["text"].strip()==text.strip() for row in snap[area]):
            continue
        row=dict(id=f"m{rev+1}r{i}",text=text,source=f"model@turn/{rev+1}/{i}",evidence=text)
        if area=="pending":row["status"]="deferred"
        delta.setdefault(area,[]).append(row)
    if len(delta)==1:return snap
    return store.patch(delta,source_text=source,observed_quote=source)
