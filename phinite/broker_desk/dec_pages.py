"""
dec_pages: what the declarations page shows against what the certificate holder requires. Child agent of CSR 1.
Built by phinite/broker_desk/build.py from tools/coi_check.py plus the part below. Edit those, not this file.
Lists limits and shortfalls. It never says coverage applies. No model, database or network.
"""
# base: coi_check
KEY = "dec_pages"


def work(t, today):
    if t.get("type") != "COI":
        return None
    a, r = t.get("account") or {}, t.get("request") or {}
    pols, lines = a.get("prior_policies") or [], list(dict.fromkeys(r.get("lines") or []))
    if not pols:
        return {"status": "halted", "summary": "no policies on the ticket", "needs": [], "flags": [], "halts": ["account.prior_policies is missing"], "drafts": []}
    active = {l: _in_force(pols, l, today) for l in lines}
    flags = [f"no {l} policy in force on {today}" for l in lines if active[l] is None]
    needs = [f"the {l} declarations page" for l in lines if active[l] and not active[l].get("dec_page")]
    ready = [l for l in lines if active[l] and active[l].get("dec_page")]
    if ready and len(ready) == len(lines):
        flags += _gaps(lines, active, r.get("requirements") or {})
    return {"status": "escalate" if flags else "needs_info" if needs else "done", "summary": f"{len(ready)} of {len(lines)} dec page(s) read, {len(flags)} gap(s)",
            "needs": needs, "flags": flags, "halts": [], "drafts": [], "limits_shown": {l: active[l]["dec_page"]["limits"] for l in ready}}
