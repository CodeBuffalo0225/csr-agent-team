

PLAIN = (("insured_name", "the business name on the policy"), ("holder_name", "the name of the company asking for the certificate"),
         ("holder_address", "the mailing address of the company asking for the certificate"), ("request.lines", "which coverages the certificate should show"),
         ("line", "which policy this is about"), ("date_of_loss", "the date it happened"), ("expiration", "the policy expiration date"),
         ("policy_number", "the policy number"), ("carrier", "the insurance company on the policy"), ("change type", "exactly what you would like changed"))
OFFICE = "the client's policies and dec pages from your agency system"


def _soften(res, t):
    """An email never has everything. For email tickets a missing fact is a question to ask, not a dead stop."""
    ask, office = list(res.get("ask_client") or []), []
    for h in res["halts"]:
        hits = [text for key, text in PLAIN if key in h and not (key == "line" and "request.lines" in h)]
        ask += hits
        if not hits or "prior_policies" in h or "policy check needs" in h:
            office.append(OFFICE if "prior_policies" in h or "dec" in h else h)
    if not t.get("policies") and any("in force" in f or "no policy" in f for f in res["flags"]):
        res["flags"] = [f for f in res["flags"] if "was in force on" not in f and "is in force to change" not in f]
        office.append(OFFICE)
    ask = list(dict.fromkeys(ask))
    res.update(halts=[], ask_client=ask, needs=list(dict.fromkeys(res["needs"] + ask + office)))
    res["status"] = "escalate" if res["flags"] else "needs_info" if res["needs"] else "done"
    return res


def main(inputs, env_variables):
    t, extra = {}, dict(globals().get("EMPTY") or {})
    try:
        t = inputs.get("ticket")
        t = json.loads(t) if isinstance(t, str) else t
        if not isinstance(t, dict):
            raise ValueError("ticket")
        res = work(t, _today()) or {"status": "not_mine", "summary": "not needed on this ticket", "needs": [], "flags": [], "halts": [], "drafts": []}
    except Exception as e:                          # fail closed: the AE sees the problem and no draft goes forward
        why = str(e) if isinstance(e, LookupError) else f"could not read the ticket ({type(e).__name__})"
        t = t if isinstance(t, dict) else {}
        res = {"status": "halted", "summary": why, "needs": [], "flags": [], "halts": [why], "drafts": []}
    extra.update(res.pop("_vars", {}))
    if t.get("source") == "email" and res["status"] != "not_mine":
        res = _soften(res, t)
    res.pop("did", None)
    res = {"child": KEY, "ticket_id": t.get("ticket_id"), "ticket_type": t.get("type"), **res}
    cap = {**extra, f"{KEY}_result": res}
    return {"output": res, "capture_variables": cap, "captured_variables": cap}
