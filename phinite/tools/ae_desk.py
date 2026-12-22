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
import datetime as dt
import json
import re

DESKS = {
    "CSR 1 Documents": ("coi_acord", "loss_runs", "dec_pages"),
    "CSR 2 Renewals": ("renewals", "policy_check"),
    "CSR 3 New Business": ("intake", "exclusions", "underwriting", "market", "mixed_use"),
    "CSR 4 Client Service": ("client_desk", "claims"),
}
RECORDS = "records"                       # shared by all four desks; the only writer, always last
DESK_OF = {s: d for d, group in DESKS.items() for s in group}
LEAD = {"QUOTE": "intake", "MIXED_USE": "mixed_use", "RENEWAL": "renewals", "POLICY_CHECK": "policy_check",
        "COI": "coi_acord", "SERVICE": "client_desk", "CLAIM": "claims"}

# IF the action is here, THEN only the licensed AE may do it.
LICENSED = {
    "ISSUE_COI": "11:17A-1.4(b)13", "ISSUE_ID_CARD": "11:17A-1.4(b)13", "ISSUE_POLICY": "11:17A-1.4(b)13",
    "BIND": "11:17A-1.4(b)6 and (b)12", "SIGN_ENDORSEMENT": "11:17A-1.4(b)12",
    "COMPLETE_APPLICATION": "11:17A-1.4(b)4", "GIVE_RATE_OR_QUOTE": "11:17A-1.4(b)8",
    "GIVE_COVERAGE_INFO": "11:17A-1.4(b)7", "ANSWER_COVERAGE_QUESTION": "11:17A-1.4(b)14",
    "RECOMMEND_COVERAGE": "11:17A-1.4(b)2 and (b)10", "PRESENT_RENEWAL_TERMS": "11:17A-1.4(b)10",
    "SUGGEST_POLICY_CHANGE": "11:17A-1.4(b)11", "DISCUSS_RISK": "11:17A-1.4(b)1",
    "ASK_ABOUT_EXISTING_COVERAGE": "11:17A-1.4(b)9",
    # Not named in the rule. Sent to the AE as stricter agency policy.
    "PROCESS_CLIENT_CHANGE": "agency policy", "FILE_CLAIM": "agency policy",
    "SUBMIT_TO_MARKET": "agency policy", "REMARKET": "agency policy",
}
# IF the action is here, and nothing below objects, THEN it may go out as information only.
INFO_ONLY = {"ACKNOWLEDGE_RECEIPT", "TICKET_STATUS", "DOCUMENT_REQUEST", "SCHEDULE_AE_CALL", "SEND_BLANK_APPLICATION"}
# IF no action is given, THEN assume the strictest one for that ticket type.
DEFAULT_ACTION = {"QUOTE": "GIVE_RATE_OR_QUOTE", "MIXED_USE": "RECOMMEND_COVERAGE", "RENEWAL": "PRESENT_RENEWAL_TERMS",
                  "POLICY_CHECK": "ISSUE_POLICY", "COI": "ISSUE_COI", "SERVICE": "PROCESS_CLIENT_CHANGE", "CLAIM": "FILE_CLAIM"}

# A client message is safe only if EVERY sentence fully matches one of these templates and none uses a
# coverage word. Anything else goes to the AE, so expect some harmless messages to reach the AE too.
_ITEM = (r"(?:(?:my|the|our|that|this|those|these|a|an) )?(?:certificate|coi|loss runs?|dec(?:laration)?s? pages?|renewal|quote|claim|"
         r"request|application|documents?|email|paperwork|forms?|signed letter)")
SAFE = re.compile(
    r"(?:hi|hello|hey|good morning|good afternoon)(?: [a-z]+)?|(?:ok|okay|thanks|thank you)(?: so much| again)?"
    rf"|(?:what is|what's|whats) the status (?:of|on) {_ITEM}|(?:any|is there an) update on {_ITEM}|status of {_ITEM}"
    rf"|(?:did you (?:get|receive)|have you received) {_ITEM}|(?:attached|here) (?:is|are) {_ITEM}"
    r"|what (?:documents|paperwork|forms) do you need(?: from me)?"
    r"|(?:can|could|may) i (?:call|speak with|talk to|meet with) (?:my|the|an) (?:agent|account executive|ae)", re.I)
COVERAGE_WORDS = re.compile(
    r"cover|exclu|limit|deductib|endors|waiver|additional insured|recommend|advis|advice|should|enough|better|worth|"
    r"protect|premium|rate\b|rates\b|price|cost|how much|cheap|cancel|bind|add\b|remove|drop|lawsuit|sue|\$", re.I)

MIXED_USE_FACTS = ("commercial_sqft", "residential_units", "commercial_occupancy", "construction", "year_built", "sprinklered")
URGENT_LOSS_USD = 10_000                  # Travis, Dec 22 2026: $10,000 or more goes to the AE
MAX_REVISIONS_PER_SPECIALIST = 3
MAX_REVISIONS_PER_TICKET = 6


def _today():
    try:
        from zoneinfo import ZoneInfo
        return dt.datetime.now(ZoneInfo("America/New_York")).date()
    except Exception:
        return (dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=5)).date()


def _obj(v):
    v = json.loads(v) if isinstance(v, str) else v
    if not isinstance(v, dict):
        raise ValueError("expected an object")
    return v


def _is_mixed_use(t):
    p = t.get("property") or {}
    return bool(p.get("residential_units")) and bool(p.get("commercial_sqft") or p.get("commercial_occupancy"))


def path_for(t, today):
    """Specialists in order. Every ticket ends with records."""
    kind, prior = t["type"], bool(t.get("prior_policies"))
    if kind in ("QUOTE", "MIXED_USE"):
        p = ["intake"]
        if kind == "MIXED_USE" or _is_mixed_use(t):
            p.append("mixed_use")
        p += ["client_desk", "loss_runs"]
        if prior:
            p.append("dec_pages")
        p += ["exclusions", "underwriting", "coi_acord", "market"]
    elif kind == "RENEWAL":
        days = (dt.date.fromisoformat(str(t["expiration"])[:10]) - today).days
        p = ["renewals"]
        if 0 <= days <= 120:
            p += ["loss_runs", "dec_pages"]
        if 0 <= days <= 90:
            p.append("exclusions")
            if t.get("remarket") is True:
                p += ["underwriting", "market"]
        if 0 <= days <= 45:
            p.append("client_desk")
    elif kind == "COI":
        p = ["dec_pages", "exclusions", "coi_acord"]
    elif kind == "SERVICE":
        p = ["client_desk"] + (["dec_pages", "exclusions"] if t.get("change_type") in ("POLICY_QUESTION", "LIMIT_CHANGE") else [])
    elif kind == "CLAIM":
        p = ["claims", "exclusions", "dec_pages"]
    else:
        p = ["policy_check", "exclusions"]
    return p + [RECORDS]


def _unsafe_message(msg):
    if msg is None or msg == "":
        return False
    if not isinstance(msg, str):
        return True
    parts = [s.strip() for s in re.split(r"(?<=[.?!])\s+|\n+", msg) if s.strip()]
    return any(COVERAGE_WORDS.search(s) or not SAFE.fullmatch(s.replace("\u2019", "'").strip(" ,.!?")) for s in parts)


def license_gate(t):
    """(handler, rule, basis, reason). handler is AE or INFO."""
    action = t.get("action") or DEFAULT_ACTION[t["type"]]
    if t.get("risk_state") != "NJ":
        return "AE", "L-1", "rules here cover NJ only", f"risk state is {t.get('risk_state')!r}, not NJ"
    if action in LICENSED:
        return "AE", "L-2", LICENSED[action], f"{action} is reserved for the licensed AE"
    if action not in INFO_ONLY:
        return "AE", "L-3", "fail closed", f"{action!r} is not a recognized action"
    if _unsafe_message(t.get("client_message")):
        return "AE", "L-4", "11:17A-1.4(b)14", "the client's message asks about coverage, or is not clearly a status or document question"
    if t.get("reply") and COVERAGE_WORDS.search(str(t["reply"])):
        return "AE", "L-5", "11:17A-1.4(b)7", "the drafted reply talks about coverage, price or policy changes"
    if action == "SEND_BLANK_APPLICATION" and t.get("client_requested") is not True:
        return "AE", "L-6", "11:17A-1.4(b)3 and (b)7", "an application may go out only when the client asked for it"
    return "INFO", "L-7", "no licensed activity identified", "status, document or scheduling information only"


def route(t, today):
    if t.get("type") not in LEAD:
        return _halt(t.get("ticket_id"), "UNKNOWN_TYPE", f"ticket type {t.get('type')!r} is not one of {sorted(LEAD)}")
    if not t.get("ticket_id"):
        return _halt(None, "INVALID_TICKET", "ticket_id is missing")
    lead, path = LEAD[t["type"]], path_for(t, today)
    out = {"ticket_id": t["ticket_id"], "ticket_type": t["type"], "desk": DESK_OF[lead], "lead": lead, "path": path,
           "desks_involved": sorted({DESK_OF[s] for s in path if s != RECORDS}), "urgent": False, "missing_facts": [],
           "nothing_sent": True}
    if t["type"] == "RENEWAL" and dt.date.fromisoformat(str(t["expiration"])[:10]) < today:
        out.update(urgent=True, urgent_reason="policy has already expired")
    if t["type"] == "CLAIM":
        loss = t.get("estimated_loss")
        if t.get("injury") is not False or not isinstance(loss, (int, float)) or isinstance(loss, bool) or loss >= URGENT_LOSS_USD:
            out.update(urgent=True, urgent_reason="injury, large loss, or either one unknown")
    if "mixed_use" in path:
        p = t.get("property") or {}
        out["missing_facts"] = [f for f in MIXED_USE_FACTS if p.get(f) in (None, "")]
    who, rule, basis, why = license_gate(t)
    if out["urgent"]:
        who, rule, basis, why = "AE", "L-0", "agency policy", out["urgent_reason"]
    out.update(handler=who, rule=rule, basis=basis, reason=why,
               ticket_status="awaiting_ae" if who == "AE" else "information_only")
    return out


def _halt(ticket_id, code, why):
    return {"ticket_id": ticket_id, "ticket_status": "halted", "handler": "AE", "rule": code, "reason": why, "nothing_sent": True}


def _license_problem(ae, today):
    lines = {str(x).strip().lower() for x in ae.get("lines") or []}
    if ae.get("license_state") != "NJ":
        return "AE license is not a New Jersey license"
    if not {"property", "casualty"} <= lines:
        return "AE license does not show both property and casualty"
    try:
        if dt.date.fromisoformat(str(ae.get("license_expires"))[:10]) < today:
            return "AE license has expired"
    except ValueError:
        return "AE license expiration is missing or not a date"
    return None


def decide(d, today):
    """The way back from the AE. APPROVE | REVISE | REJECT | ESCALATE."""
    tid, kind = d.get("ticket_id"), d.get("decision")
    if not tid:
        return _halt(None, "INVALID_DECISION", "ticket_id is missing")
    problem = _license_problem(d.get("ae") or {}, today)
    if problem:
        return _halt(tid, "NOT_LICENSED", problem)
    # identity_verified stays false until the AE signs in; these license details are only what the caller sent.
    base = {"ticket_id": tid, "decision": kind, "identity_verified": False, "demo_only": True, "nothing_sent": True}
    if kind == "APPROVE":
        if not d.get("draft_hash") or d["draft_hash"] != d.get("approved_hash"):
            return _halt(tid, "APPROVAL_VOID", "the draft is missing or changed after the AE reviewed it")
        return {**base, "ticket_status": "approved_for_human_release", "handler": "AE", "rule": "D-1"}
    if kind == "REVISE":
        target = d.get("target")
        if target not in DESK_OF:
            return _halt(tid, "INVALID_DECISION", f"{target!r} is not a specialist that can redo work")
        counts = d.get("revisions")
        if not isinstance(counts, dict) or any(not isinstance(v, int) or isinstance(v, bool) or v < 0 for v in counts.values()):
            return _halt(tid, "STOP_LIMITER", "revision history is missing or unreadable")
        if counts.get(target, 0) >= MAX_REVISIONS_PER_SPECIALIST:
            return _halt(tid, "STOP_LIMITER", f"{target} already redid this {counts[target]} times (limit {MAX_REVISIONS_PER_SPECIALIST})")
        if sum(counts.values()) >= MAX_REVISIONS_PER_TICKET:
            return _halt(tid, "STOP_LIMITER", f"{sum(counts.values())} revisions on this ticket (limit {MAX_REVISIONS_PER_TICKET})")
        return {**base, "ticket_status": "sent_back", "handler": DESK_OF[target], "restart_from": target, "rule": "D-2",
                "revisions": {**counts, target: counts.get(target, 0) + 1}}
    if kind in ("REJECT", "ESCALATE"):
        return {**base, "ticket_status": "closed_rejected" if kind == "REJECT" else "escalated_to_principal", "handler": "AE", "rule": "D-3"}
    return _halt(tid, "INVALID_DECISION", f"{kind!r} is not a valid decision")


# ---- added for CSR Desk 2.0 ----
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
