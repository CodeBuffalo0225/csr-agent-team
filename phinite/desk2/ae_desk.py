"""
Account Executive: the endpoint of every ticket and the human in the loop.
Built by phinite/desk2/build.py from tools/csr_router.py plus the part below. Edit those, not this file.

Reads what the four CSR desks and Underwriting found and gives the AE one packet, most urgent first.
  IF the next step needs a P&C license, is urgent, flagged or unknown  -> the AE
  ELSE                                                                 -> information only (status, documents, scheduling)
On the way back (trigger_type "ae_decision", with the ticket sent again) the desks redo their work and this tool applies
APPROVE, REVISE, REJECT or ESCALATE. The stop-limiter allows 3 send-backs per specialist and 6 per ticket.
It is not a login: license details are only what the caller sent. No model, database or network. Nothing is sent.
"""
# base: csr_router
import hashlib
import uuid

DESK_KEYS = {"CSR 1 Documents": "csr1_result", "CSR 2 Renewals": "csr2_result", "CSR 3 New Business": "csr3_result", "CSR 4 Client Service": "csr4_result"}
AE_ONLY_FACTS = ("ae_choice",)
SYSTEMS = {"hawksoft": "HawkSoft", "applied_epic": "Applied Epic", "ams360": "AMS360"}


def _ae_facts(t):
    risk, facts = t.get("risk") or {}, t.get("csr_facts") or {}
    return [k for k, v in (("ae_choice", t.get("ae_choice")), ("class_confirmed_by_ae", facts.get("class_confirmed_by_ae") or risk.get("class_confirmed_by_ae")),
                           ("exportable_or_exempt_confirmed_by_ae", risk.get("exportable_or_exempt_confirmed_by_ae"))) if v]


def _hash(t, drafts, uw):
    """Ties an approval to this exact ticket, drafts and underwriting result."""
    seen = {k: uw.get(k) for k in ("rule", "status", "risk_level", "suggested_route", "route", "retail_carriers", "missing_forms")}
    body = json.dumps([{k: v for k, v in t.items() if k != "ae"}, drafts, seen], sort_keys=True, default=str)
    return hashlib.sha256(body.encode()).hexdigest()[:16]


def _uw(inputs, t):
    if t.get("type") not in ("QUOTE", "MIXED_USE"):
        return {}
    u = inputs.get("underwriting_result")
    return _obj(u) if u else {}


def packet(inputs, t, today):
    r = route(t, today)
    halts, flags, needs, drafts, review, did, found = [], [], [], [], [], [], {}
    if r["ticket_status"] == "halted":
        halts.append(r["reason"])
    for desk, key in DESK_KEYS.items():
        d = inputs.get(key)
        d = _obj(d) if d else {}
        if d and (d.get("ticket_id") != t.get("ticket_id") or d.get("ticket_type") != t.get("type")):
            halts.append(f"{desk} answered for a different ticket")
            continue
        if desk == r.get("desk") and d.get("status") in (None, "not_mine"):
            halts.append(f"{desk} did not answer")
        if d.get("status") in (None, "not_mine"):
            continue
        found[desk] = {"status": d["status"], "summary": d.get("summary")}
        tag = desk[:5]
        halts += [f"{tag}: {x}" for x in d.get("halts") or []]
        flags += [f"{tag}: {x}" for x in d.get("flags") or []]
        needs += [f"{tag}: {x}" for x in d.get("needs") or []]
        review += [str(x) for x in d.get("for_ae_review") or []]
        drafts += d.get("drafts") or []
        did += d.get("did") or []
    uw = _uw(inputs, t)
    if t.get("type") in ("QUOTE", "MIXED_USE"):
        if uw.get("ticket_id") != t.get("ticket_id"):
            halts.append("Underwriting did not answer for this ticket")
            uw = {}
        elif uw.get("status") == "halted":
            halts.append("Underwriting: " + str(uw.get("reason")))
        else:
            did += ["underwriting"] + (["market"] if uw.get("suggested_route") else [])
            flags += [f"Underwriting: {x}" for x in uw.get("risk_reasons") or []]
            needs += [f"CSR 1: {f}, complete and signed" for f in uw.get("missing_forms") or []]
    gate = _ae_facts(t)
    if gate:
        problem = _license_problem(t.get("ae") or (inputs.get("ae_decision") if isinstance(inputs.get("ae_decision"), dict) else {} or {}).get("ae") or {}, today)
        if problem:
            halts.append(f"{', '.join(gate)} is an AE decision, but {problem}")
    flags = list(dict.fromkeys(flags))
    needs = list(dict.fromkeys(needs))
    if halts:
        drafts, status, handler = [], "halted", "AE"
        why = halts[0]
    elif r["handler"] == "AE" or flags:
        status, handler, why = "awaiting_ae", "AE", r["reason"] if r["handler"] == "AE" else flags[0]
    else:
        status, handler, why = "information_only", r.get("desk"), r["reason"]
    todo = [f"STOPPED: {x}" for x in halts]
    if r.get("urgent") and not halts:
        todo.append("URGENT: " + r["urgent_reason"])
    todo += [f"Review: {x}" for x in flags]
    if uw and not halts:
        todo.append(f"Underwriting ({uw.get('rule')}): {uw.get('reason')}")
    todo += [f"Still needed: {x}" for x in needs] + [f"Approve or send back: {d.get('kind') or d.get('form') or 'draft'}" for d in drafts]
    if status == "awaiting_ae" and not todo:
        todo.append("Licensed step: " + str(r.get("reason")))
    out = {"ticket_id": t.get("ticket_id"), "ticket_type": t.get("type"), "started_at": r.get("desk"), "ticket_status": status, "handler": handler,
           "urgent": bool(r.get("urgent")), "why": why, "rule": r.get("rule"), "license_basis": r.get("basis"), "to_do": todo, "desks": found,
           "drafts_awaiting_approval": drafts, "for_ae_review": review, "still_needed": needs,
           "specialists_done": sorted(set(did)), "specialists_not_run": [s for s in r.get("path") or [] if s not in did and s != RECORDS],
           "records": "not saved: no database is connected", "nothing_sent": True}
    if uw:
        out["underwriting"] = {k: uw.get(k) for k in ("risk_level", "rule", "status", "suggested_route", "route", "retail_carriers", "ruled_out", "wholesalers", "surplus_lines", "missing_forms", "reason")}
    if status == "information_only":
        out["information_reply"] = t.get("reply") or f"We have your request, reference {t.get('ticket_id')}. Your service team will follow up."
    if status != "halted":
        out["approval_code"] = _hash(t, drafts, uw)
    rep = inputs.get("intake_report")
    rep = _obj(rep) if rep and uw else {}
    if rep.get("system") in SYSTEMS:
        text = "\n".join([f"{t.get('type')} {t.get('ticket_id')}: {status.replace('_', ' ')}"] + todo + ["Nothing was sent or submitted."])
        out["agency_system_note"] = {"system": SYSTEMS[rep["system"]], "client_number": rep.get("client_number"), "text": text, "sent": False,
                                     "ref_id": str(uuid.uuid5(uuid.NAMESPACE_URL, f"{rep['system']}|{rep.get('client_number')}|{text}"))}
    return out


def answer(inputs, t, d, today):
    """The way back. The desks have already redone their work on the ticket that came with the decision."""
    p = packet(inputs, t, today)
    if d.get("ticket_id") != t.get("ticket_id"):
        return {**p, **_stop("INVALID_DECISION", "the decision is for a different ticket")}
    v = decide({**d, "draft_hash": p.get("approval_code"), "approved_hash": d.get("approval_code")}, today)
    if v["ticket_status"] == "halted":
        return {**p, **_stop(v["rule"], v["reason"])}
    note = {"decision": v["decision"], "identity_verified": False}
    if v["decision"] == "APPROVE":
        u = p.get("underwriting") or {}
        if p["ticket_status"] == "halted":
            return {**p, **_stop("STILL_STOPPED", p["why"])}
        if u and u.get("status") != "ready_for_ae_signoff":
            return {**p, **_stop("NOT_READY", "pick a route and finish the forms first: " + str(u.get("reason")))}
        if p["still_needed"]:
            return {**p, **_stop("NOT_READY", "items are still needed: " + "; ".join(p["still_needed"]))}
        if not u and not p["drafts_awaiting_approval"]:
            return {**p, **_stop("NOTHING_TO_APPROVE", "there is no draft on this ticket")}
        return {**p, **note, "ticket_status": "approved_pending_identity_check", "handler": "AE", "rule": v["rule"],
                "why": "approval matches this exact work; a person must confirm the AE's identity and license, then release it by hand"}
    if v["decision"] == "REVISE":
        if v["restart_from"] not in p["specialists_done"]:
            return {**p, **_stop("INVALID_DECISION", f"{v['restart_from']} did no work on this ticket")}
        return {**p, **note, "redone_by": v["handler"], "restart_from": v["restart_from"], "revisions": v["revisions"]}
    return {**p, **note, "ticket_status": v["ticket_status"], "handler": "AE", "rule": v["rule"], "drafts_awaiting_approval": []}


def _stop(rule, why):
    return {"ticket_status": "halted", "handler": "AE", "rule": rule, "why": why, "to_do": [f"STOPPED: {why}"], "drafts_awaiting_approval": []}


def main(inputs, env_variables):
    t = {}
    try:
        t = _obj(inputs.get("ticket"))
        trigger = inputs.get("trigger_type") or "ticket"
        if trigger == "ticket":
            out = packet(inputs, t, _today())
        elif trigger == "ae_decision":
            out = answer(inputs, t, _obj(inputs.get("ae_decision")), _today())
        else:
            out = {**_stop("UNKNOWN_TRIGGER", f"trigger_type {trigger!r} is not ticket or ae_decision"), "ticket_id": t.get("ticket_id"), "nothing_sent": True}
    except Exception as e:                          # fail closed: an error always goes to a person
        out = {**_stop("TOOL_ERROR", f"could not build the AE packet ({type(e).__name__})"), "ticket_id": t.get("ticket_id") if isinstance(t, dict) else None, "nothing_sent": True}
    cap = {"ae_packet": out, "ticket_status": out["ticket_status"], "handler": out["handler"]}
    return {"output": out, "capture_variables": cap, "captured_variables": cap}
