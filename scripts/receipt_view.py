"""Read-only adapter. The caller must authenticate the result source and bind it to this exact task."""
from copy import deepcopy

def for_display(snapshot,lookup):
    """Approved short text from a trusted receipt lookup. Never alters the persisted snapshot."""
    out=deepcopy(snapshot)
    for key,op in out["operations"].items():
        op["evidence_state"]="unavailable"
        if op["status"]!="confirmed":
            continue
        payload=lookup(snapshot["task"],key,op["scope"],op["receipt"])
        if payload is None:continue
        expected=(snapshot["task"],key,op["scope"],op["receipt"])
        if not isinstance(payload,dict) or tuple(payload.get(f) for f in ("task","key","scope","receipt"))!=expected:
            raise ValueError("mismatched evidence")
        lines=payload.get("lines")
        if type(lines) is not list or not 1<=len(lines)<=8 or not all(type(x) is str and x.strip() and len(x)<=512 for x in lines):
            raise ValueError("bad or excessive text result")
        op["verified_lines"]=lines.copy()
        op["evidence_state"]="available"
    return out

def reconcile_status(operation,business):
    """Caller supplies an already authenticated lookup for this operation. No new authority."""
    local=operation["status"]
    result=business.get("status")
    if local=="confirmed":
        same=result=="confirmed" and business.get("receipt")==operation["receipt"]
        return dict(status="confirmed",receipt=operation["receipt"],conflict=not same,may_resubmit=False)
    if local=="unknown":
        return dict(status="unknown",conflict=result=="not_submitted",needs_review=True,may_resubmit=False)
    return dict(status=local,may_resubmit=False)
