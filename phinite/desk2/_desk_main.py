

def main(inputs, env_variables):
    t, extra = {}, dict(globals().get("EMPTY") or {})
    try:
        t = inputs.get("ticket")
        t = json.loads(t) if isinstance(t, str) else t
        if not isinstance(t, dict):
            raise ValueError("ticket")
        res = work(t, _today()) or {"status": "not_mine", "did": [], "summary": f"not a {DESK} ticket", "needs": [], "flags": [], "halts": [], "drafts": []}
    except Exception as e:                          # fail closed: the AE sees the problem and no draft goes forward
        why = str(e) if isinstance(e, LookupError) else f"could not read the ticket ({type(e).__name__})"
        t = t if isinstance(t, dict) else {}
        res = {"status": "halted", "did": [], "summary": why, "needs": [], "flags": [], "halts": [why], "drafts": []}
    extra.update(res.pop("_vars", {}))
    res = {"desk": DESK, "ticket_id": t.get("ticket_id"), "ticket_type": t.get("type"), **res}
    cap = {**extra, KEY: res}
    return {"output": res, "capture_variables": cap, "captured_variables": cap}
