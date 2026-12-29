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
    if (type(labels) is not str or not raw or any(not v.strip() for v in raw)
        or len(labels)!=len(raw) or set(labels)-set("RPX")):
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


def _labels(turn, selection):
    """Map unique excerpts back to full original lines before writing anything."""
    if type(selection) is not dict or set(selection)!={"items"}:
        raise ValueError("items required")
    items=selection["items"]
    raw=turn.source.splitlines()
    if not raw or any(not v.strip() for v in raw) or type(items) is not list or len(items)!=len(raw):
        raise ValueError(f"each of the {len(raw)} nonempty lines needs one item")
    labels=[""]*len(raw)
    for pair in items:
        if type(pair) is not dict or set(pair)!={"quote","mark"}:
            raise ValueError("use exactly quote and mark")
        quote=pair["quote"]
        if type(quote) is not str or not quote.strip():
            raise ValueError("use an exact nonempty excerpt")
        hits=[i for i,line in enumerate(raw) if quote in line]
        if len(hits)!=1 or labels[hits[0]]:
            raise ValueError(f"copy one distinct longer literal excerpt per line, check {quote[:40]!r}")
        mark=pair["mark"]
        if mark not in ("明确","待定","跳过"):
            raise ValueError("mark must be 明确, 待定, or 跳过")
        labels[hits[0]]={"明确":"R","待定":"P","跳过":"X"}[mark]
    return {"labels":"".join(labels)}


def identify(turn, selection):
    return classify(turn, _labels(turn, selection))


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
        labels=_labels(turn,selection)
    except ValueError as err:
        if not current:
            turn.save({"pending":[dict(id=key,text=source,scope="capture-review",status="deferred")]})
        raise ValueError(f"unclassified, held for review as {key}: {err}") from err
    return classify(turn, labels, current)
