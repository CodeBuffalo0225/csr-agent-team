"""
ae_packet: the endpoint. One packet for the licensed Account Executive on every ticket, and the way back.
Built by phinite/broker_desk/build.py from tools/ae_desk.py plus the parts below. Edit those, not this file.

It trusts the tools, not the agents:
  IF a child agent that had to run left no result, or answered for another ticket -> STOPPED
  IF an agent's note has a number or a word the tools did not produce, or talks about coverage -> the note is thrown out
  IF the next step needs a P&C license, or anything is urgent, flagged or unknown -> the AE
  ELSE -> information only (status, documents, scheduling)
APPROVE counts only for this exact work. 3 send-backs per child agent, 6 per ticket, then it stops.
It is not a login. No model, database or network. Nothing is sent.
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


# ---- the four desks and what each ticket needs (shared by open_ticket and ae_packet) ----
DESKS = {
    "CSR 1 Documents": ("coi_acord", "dec_pages", "exclusions", "loss_runs"),
    "CSR 2 Renewals": ("renewal_review", "policy_check"),
    "CSR 3 New Business": ("quote_intake", "mixed_use", "underwriting"),
    "CSR 4 Client Service": ("client_service", "claims_fnol"),
}
DESK_OF = {s: d for d, group in DESKS.items() for s in group}
LEAD = {"QUOTE": "quote_intake", "MIXED_USE": "quote_intake", "RENEWAL": "renewal_review", "POLICY_CHECK": "policy_check", "COI": "coi_acord",
        "LOSS_RUNS": "loss_runs", "SERVICE": "client_service", "CLAIM": "claims_fnol"}
DEFAULT_ACTION["LOSS_RUNS"] = "REQUEST_LOSS_RUNS"
LICENSED["REQUEST_LOSS_RUNS"] = "agency policy"


# The only fields a ticket may carry and still finish without the AE. One extra field sends it to the AE.
INFO_FIELDS = {"ticket_id", "type", "risk_state", "action", "client_message", "source", "line", "insured_name", "client_requested", "confirmed_by"}


def plan_for(t):
    """The child agents whose tools must run on this ticket. A missing one stops the ticket at the AE."""
    kind = t.get("type")
    if kind in ("QUOTE", "MIXED_USE"):
        return ["quote_intake", "loss_runs"] + (["mixed_use"] if kind == "MIXED_USE" or _is_mixed_use(t) else [])
    return {"COI": ["dec_pages", "exclusions", "coi_acord"], "LOSS_RUNS": ["loss_runs"], "RENEWAL": ["renewal_review", "loss_runs"],
            "POLICY_CHECK": ["policy_check"], "SERVICE": ["client_service"], "CLAIM": ["claims_fnol"]}.get(kind, [])


def path_for(t, today):
    return plan_for(t) + [RECORDS]


_route, _base_unsafe = route, _unsafe_message
SIGN_OFF = re.compile(r"[\s,.!]*\b(?i:thanks|thank you|thx|best|regards|best regards|sincerely)\b[\s,.!]*(?:[A-Z][a-z]+(?: [A-Z][a-z]+)?)?[\s.]*$")


def _unsafe_message(msg):
    if isinstance(msg, str):
        if re.search(r"(?i)\b(attached|here) (is|are)\b|\benclosed\b", msg):      # someone has to open it and see what it is
            return True
        msg = re.sub(r"(?i)^\s*(hi|hello|hey|good (?:morning|afternoon)),\s+", r"\1. ", msg)
        end = SIGN_OFF.search(msg)
        if end and not COVERAGE_WORDS.search(end.group(0)):
            msg = msg[:end.start()]
    return _base_unsafe(msg)


# Fields the tools read as data. Text in any other field, at any depth, is shown to the AE as written.
DATA_FIELDS = set("""ticket_id type risk_state action source line lines insured_name confirmed_by carrier carriers policy_number expiration effective change_type date_of_loss trigger_type
 account request mailing_address street city state zip prior_policies policies dec_page limits deductibles forms endorsements exclusions premium renewal_rate_change_pct nonrenewal_notice status
 holder_name holder_address project_type requirements proposal issued loss_runs claims_5yr largest_loss loss_ratio open_claims valued_as_of acord_forms form complete signed_by_applicant
 csr_facts risk business_class annual_revenue years_in_business nonrenewed_or_cancelled coverage_lapse mixed_use property residential_units commercial_sqft commercial_occupancy construction year_built
 sprinklered vehicle vin driver dl_state dl_number dob mvr_consent ams ae ae_choice estimated_loss injury possible_claim unreadable dropped_facts message_cut renewal_on_file signed_loa kind admitted
 appointed states naics_prefixes am_best observed preferred_rank class_confirmed_by_ae naics remarket client_requested named_insured""".split())


def prose(t):
    """Everything a person wrote on the ticket, by field, at any depth. Unknown fields are shown, never dropped."""
    out = {}

    def walk(v, path, known):
        if isinstance(v, dict):
            for k, x in v.items():
                if str(k) != "ams":                              # the agency system's own record, read by quote_intake
                    walk(x, path + [str(k)], known and k in DATA_FIELDS)
        elif isinstance(v, list):
            for x in v:
                walk(x, path, known)
        elif not known and isinstance(v, str) and v.strip():
            key = "certificate description" if path == ["request", "description"] else " / ".join(path)
            out[key] = f"{out[key]}; {str(v).strip()}" if key in out else str(v).strip()

    walk(t, [], True)
    return out


def _odd_name(name):
    return bool(name) and (not isinstance(name, str) or len(name) > 80 or bool(re.search(r"(?i)[?!:;]|hurt|injur|\b(am|are|is|was|were)\b", name)) or bool(COVERAGE_WORDS.search(name)))


def route(t, today):
    if not re.fullmatch(r"#?[A-Za-z0-9._/-]{1,24}(?: #?[A-Za-z0-9._/-]{1,15})?", str(t.get("ticket_id") or "")):
        return _halt(None, "INVALID_TICKET", "ticket_id is missing or is not a plain reference number")
    if t.get("type") == "RENEWAL":
        try:
            dt.date.fromisoformat(str(t.get("expiration"))[:10])
        except ValueError:                       # the renewal tool reports the missing date; it is not a crash
            return _route({**t, "expiration": today.isoformat()}, today)
    r = _route(t, today)
    extra = sorted(k for k, v in t.items() if k not in INFO_FIELDS and v not in (None, "", [], {}, False))
    if r.get("handler") == "INFO" and (t["type"] != "SERVICE" or extra or _odd_name(t.get("insured_name"))):
        r.update(handler="AE", rule="L-8", basis="fail closed", ticket_status="awaiting_ae",
                 reason="only a plain status or document question can skip the AE" + (f"; this ticket also has {', '.join(extra)}" if extra else ""))
    if t["type"] == "CLAIM" and t.get("source") == "email" and not r.get("urgent"):
        why = "claim from an email; nobody has confirmed the injury or the amount"
        r.update(urgent=True, urgent_reason=why, handler="AE", rule="L-0", basis="agency policy", reason=why, ticket_status="awaiting_ae")
    return r


# ---- broker desk ----
RULES_VERSION = "broker-desk 1.1 (2026-12-22)"
NOTE_GLUE = set("""a an the this that these those it its of on in at to for from by with and or is are was were be been has have had as there their than which who what
 check checks checked tool result results found finds shows showed show showing lists listed list listing reads says states detail details item items
 person account executive ae review reviewed look needs need needed required missing unknown unclear please confirm verify should ticket request requested client certificate
 policy proposal carrier draft drafted ready flag flags flagged issue issues difference differences serious minor match matches compared between while also both one two""".split())
ASSERTS = re.compile(r"(?i)\b(is|are|was|be|not|fully|n't) covered\b|coverage (applies|exists|is in place)|\b(recommend\w*|advise\w*|guarantee\w*|you should|will approve|approved|bound|issued)\b")


def _figures(s):
    return {re.sub(r"[,$]|\.0+$", "", x) for x in re.findall(r"\d[\d,]*(?:\.\d+)?", s)}


def check_note(note, facts):
    """An agent's note reaches the AE only if every number in it came from the ticket or a tool."""
    note = " ".join(str(note or "").split())
    if not note:
        return None, None
    made_up = sorted(_figures(note) - _figures(facts))
    if made_up:
        return None, "it had figures the tools did not produce: " + ", ".join(made_up[:4])
    if ASSERTS.search(note):
        return None, "it made a coverage or approval statement"
    if re.search(r"(?i)\bpolic(y|ies)\b", note) and not re.search(r"(?i)exclu|differ|limit|premium|deductib|effective|expir|form|missing|need", note):
        return None, "it talked about what is on the policy without saying it is an exclusion"
    known = set(re.findall(r"[a-z]+", facts.lower()))
    other = sorted({w for w in re.findall(r"[a-z]+", note.lower()) if len(w) > 1} - known - NOTE_GLUE)
    if other:
        return None, "it used words the tools did not: " + ", ".join(other[:4])
    return note[:400], None


_base_license = _license_problem


def _license_problem(ae, today):
    if not isinstance(ae, dict):
        return "AE license details are missing"
    if _base_license(ae, today):
        return _base_license(ae, today)
    if not str(ae.get("name") or "").strip() or not str(ae.get("license_number") or "").strip():
        return "AE name or license number is missing"
    if str(ae.get("license_status") or "").strip().lower() not in ("active", "a"):
        return "AE license is not shown as active"
    return None


def packet(inputs, t, today):
    r = route(t, today)
    halts, flags, needs, ask, drafts, review, did, found, notes, withheld = [], [], [], [], [], [], [], {}, {}, {}
    if r["ticket_status"] == "halted":
        halts.append(r["reason"])
    if inputs.get("trigger_type") not in (None, "", "ticket", "ae_decision"):
        halts.append("unknown trigger")
    for child in plan_for(t):
        d = inputs.get(f"{child}_result")
        d = _obj(d) if d else {}
        if not d or d.get("status") in (None, "not_mine"):
            halts.append(f"a required check did not run: {child.replace('_', ' ')}")
            continue
        if d.get("ticket_id") != t.get("ticket_id") or d.get("ticket_type") != t.get("type"):
            halts.append(f"the {child.replace('_', ' ')} result belongs to a different ticket")
            continue
        did.append(child)
        found[child] = {"status": d["status"], "summary": d.get("summary")}
        halts += d.get("halts") or []
        flags += d.get("flags") or []
        needs += d.get("needs") or []
        ask += d.get("ask_client") or []
        review += [str(x) for x in d.get("for_ae_review") or []]
        drafts += d.get("drafts") or []
        good, bad = check_note(inputs.get(f"{child}_note"), json.dumps(d, default=str))
        if good:
            notes[child] = good
        if bad:
            withheld[child] = bad
    uw = _uw(inputs, t)
    if t.get("type") in ("QUOTE", "MIXED_USE"):
        if uw.get("ticket_id") != t.get("ticket_id"):
            halts.append("the underwriting check did not run")
            uw = {}
        elif uw.get("status") == "halted":
            halts.append("Underwriting: " + str(uw.get("reason")))
        else:
            did.append("underwriting")
            flags += uw.get("risk_reasons") or []
            needs += [f"{f}, complete and signed" for f in uw.get("missing_forms") or []]
    gate = _ae_facts(t)
    if gate:
        d = inputs.get("ae_decision")
        problem = _license_problem(t.get("ae") or (d if isinstance(d, dict) else {}).get("ae") or {}, today)
        if problem:
            halts.append(f"{', '.join(gate)} is an AE decision, but {problem}")
    if t.get("possible_claim"):
        flags.insert(0, "the email mentions an accident, injury or damage: this may be a claim")
    past = t.get("loss_runs") if t.get("type") == "RENEWAL" and isinstance(t.get("loss_runs"), dict) else {}
    if past.get("open_claims"):
        flags.append("the loss runs show an open claim")
    if (past.get("claims_5yr") or 0) > 2:
        flags.append(f"{past['claims_5yr']:g} claims in 5 years")
    if t.get("unreadable"):
        flags.append("could not read, please check: " + ", ".join(str(x).replace("_", " ") for x in t["unreadable"]))
    status_only = r["handler"] == "INFO" and not (flags or halts or needs or ask or drafts)
    if t.get("source") == "email" and not status_only:
        needs.append("a person to check the facts read from the email, then send the ticket again")
        if t.get("dropped_facts"):
            flags.append("left out because they were not in the email: " + ", ".join(x.replace("_", " ") for x in t["dropped_facts"]))
    halts, flags, needs, ask = (list(dict.fromkeys(map(str, x))) for x in (halts, flags, needs, ask))
    if halts:
        drafts, status, handler, why = [], "halted", "AE", halts[0]
    elif not status_only:
        status, handler, why = "awaiting_ae", "AE", r["reason"] if r["handler"] == "AE" else flags[0]
    else:
        status, handler, why = "information_only", r.get("desk"), r["reason"]
    urgent = bool(r.get("urgent") or t.get("possible_claim"))
    todo = [f"STOPPED: {x}" for x in halts]
    if urgent and not halts:
        todo.append("URGENT: " + str(r.get("urgent_reason") or "possible claim"))
    todo += [f"Review: {x}" for x in flags]
    if uw and not halts:
        todo.append(f"Underwriting ({uw.get('rule')}): {uw.get('reason')}")
    todo += [f"Still needed: {x}" for x in needs] + [f"Approve or send back: {d.get('kind') or d.get('form') or 'draft'}" for d in drafts]
    if status == "awaiting_ae" and not todo:
        todo.append("Licensed step: " + str(r.get("reason")))
    out = {"ticket_id": t.get("ticket_id"), "ticket_type": t.get("type"), "desk": r.get("desk"), "ticket_status": status, "handler": handler, "urgent": urgent, "why": why,
           "rule": r.get("rule"), "license_basis": r.get("basis"), "to_do": todo, "checks": found, "agent_notes": notes, "notes_thrown_out": withheld,
           "drafts_awaiting_approval": drafts, "for_ae_review": review, "still_needed": needs, "specialists_done": did,
           "records": "not saved: no database is connected", "nothing_sent": True}
    if uw:
        out["underwriting"] = {k: uw.get(k) for k in ("risk_level", "rule", "status", "suggested_route", "route", "retail_carriers", "ruled_out", "wholesalers", "surplus_lines", "missing_forms", "reason")}
    if status == "information_only":
        out["information_reply"] = f"We have your request, reference {t.get('ticket_id')}. Your service team will follow up."
    if status != "information_only":                        # whatever a word list misses, the AE still reads
        words = prose(t)
        email = str(inputs.get("masked_email") or "")
        if t.get("source") == "email" and email:
            words = {"the client's email": email}
        if words:
            out["in_their_own_words"] = {k.replace("_", " "): v[:4000] + (" [cut: open the original]" if len(v) > 4000 else "") for k, v in words.items()}
    if ask and status != "halted":
        out["client_request_draft"] = {"subject": f"What we need for your request {t.get('ticket_id')}", "sent": False,
                                       "body": "Thank you for writing. To move your request forward, please send us:\n" + "\n".join(f"- {x}" for x in ask)}
    if t.get("source") == "email":
        out["ticket_read_from_email"] = {k: v for k, v in t.items() if k != "client_message"}
    if status != "halted":
        out["approval_code"] = _hash(t, drafts, uw)
    rep = inputs.get("intake_report")
    rep = _obj(rep) if rep and uw else {}
    if rep.get("system") in SYSTEMS:
        text = "\n".join([f"{t.get('type')} {t.get('ticket_id')}: {status.replace('_', ' ')}"] + todo + ["Nothing was sent or submitted."])
        out["agency_system_note"] = {"system": SYSTEMS[rep["system"]], "client_number": rep.get("client_number"), "text": text, "sent": False,
                                     "ref_id": str(uuid.uuid5(uuid.NAMESPACE_URL, f"{rep['system']}|{rep.get('client_number')}|{text}"))}
    return out


def finish(out, inputs, today):
    """The plain-English brief and the audit record. Added last, so neither can change a decision."""
    email = str(inputs.get("masked_email") or "")
    if email and out.get("ticket_status") == "halted":           # nobody has read this email, so treat it as urgent
        out.update(urgent=True)
        out.setdefault("in_their_own_words", {"the client's email": email[:4000]})
    gate = inputs.get("front_gate")
    unopened = out.get("rule") == "TOOL_ERROR" or isinstance(gate, dict) and gate.get("ticket_status") == "halted"
    if unopened and "in_their_own_words" not in out:
        try:
            words = prose(_obj(inputs.get("ticket") or {}))
        except Exception:
            words = {"ticket as sent": str(inputs.get("ticket"))[:4000]}
        if words:                                               # the desk could not work on it, so a person reads it now
            out.update(urgent=True, in_their_own_words={k.replace("_", " "): v[:4000] for k, v in words.items()})
    jev = inputs.get("ops_check")
    jev = jev if isinstance(jev, dict) else {}
    status = str(out.get("ticket_status")).replace("_", " ").upper()
    lines = [f"{'URGENT - ' if out.get('urgent') else ''}{status} - {out.get('ticket_type') or 'ticket'} {out.get('ticket_id') or ''}".strip(), f"Why: {out.get('why')}"]
    lines += [f"{n}. {x}" for n, x in enumerate(out.get("to_do") or [], 1)] + [f'{k}: "{v[:600]}{"... (more in the packet)" if len(v) > 600 else ""}"' for k, v in (out.get("in_their_own_words") or {}).items()] + ["Nothing has been sent, issued or bound."]
    out["ae_brief"] = "\n".join(lines)
    d = inputs.get("ae_decision")
    record = {"rules_version": RULES_VERSION, "checked_on": today.isoformat(), "ticket_id": out.get("ticket_id"), "trigger": inputs.get("trigger_type") or "ticket",
              "desk": out.get("desk"), "rule": out.get("rule"), "license_basis": out.get("license_basis"), "status": out.get("ticket_status"),
              "checks_run": out.get("specialists_done") or [], "notes_thrown_out": out.get("notes_thrown_out") or {},
              "ai_class_check": {k: jev.get(k) for k in ("choice", "confidence")} if jev and "underwriting" in (out.get("specialists_done") or []) else None,
              "ai_used_for": "routing, short notes, reading emails, class check", "decided_by": "code rules, then a licensed person",
              "ae_decision": d.get("decision") if isinstance(d, dict) else None,
              "ae_name": (d.get("ae") or {}).get("name") if isinstance(d, dict) and isinstance(d.get("ae"), dict) else None, "approval_code": out.get("approval_code")}
    record["record_hash"] = hashlib.sha256(json.dumps(record, sort_keys=True, default=str).encode()).hexdigest()
    out["audit_record"] = record
    return out


def main(inputs, env_variables):
    t, today = {}, _today()
    try:
        t = _obj(inputs.get("ticket") or {})
        gate = inputs.get("front_gate")
        gate = gate if isinstance(gate, dict) else {}
        if gate.get("ticket_status") == "halted":
            out = {**_stop(gate.get("rule") or "HALTED", str(gate.get("reason") or "the ticket could not be opened")), "ticket_id": t.get("ticket_id"), "ticket_type": t.get("type"), "nothing_sent": True}
        elif not t:
            why = (inputs.get("front_gate") or {}).get("reason") if isinstance(inputs.get("front_gate"), dict) else None
            out = {**_stop("NO_TICKET", why or "the email was not read into a ticket; a person needs to read it"), "nothing_sent": True}
        elif (inputs.get("trigger_type") or "ticket") == "ticket":
            out = packet(inputs, t, today)
        elif inputs.get("trigger_type") == "ae_decision":
            out = answer(inputs, t, _obj(inputs.get("ae_decision")), today)
        else:
            out = {**_stop("UNKNOWN_TRIGGER", "trigger_type is not ticket or ae_decision"), "ticket_id": t.get("ticket_id"), "nothing_sent": True}
    except Exception as e:                          # fail closed: an error always goes to a person
        out = {**_stop("TOOL_ERROR", f"could not build the AE packet ({type(e).__name__})"), "ticket_id": t.get("ticket_id") if isinstance(t, dict) else None, "nothing_sent": True}
    out = finish(out, inputs, today)
    cap = {"ae_packet": out, "ae_brief": out["ae_brief"], "ticket_status": out["ticket_status"], "handler": out["handler"]}
    return {"output": out, "capture_variables": cap, "captured_variables": cap}
