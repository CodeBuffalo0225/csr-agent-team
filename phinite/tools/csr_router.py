"""
csr_router: one Phinite custom tool that decides, with if/else only:
  1. which of the four CSR desks owns a ticket, and which specialists run in what order
  2. whether the next action needs the licensed AE, or may go out as information only
  3. whether work the AE sends back may run again, or the stop-limiter halts it

No model, database, environment variables or network. Nothing is sent. It fails closed: anything
unknown, unclear or missing goes to the AE. Risks outside New Jersey always go to the AE.

License basis: N.J.A.C. 11:17A-1.4(b), Certificates of Insurance Act (N.J.S.A. 17:29A-54 et seq.).
These are the builder's reading of the rules and need compliance or counsel sign-off before real use.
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


def main(inputs, env_variables):
    try:
        trigger = inputs.get("trigger_type")
        if trigger == "ticket":
            result = route(_obj(inputs.get("ticket")), _today())
        elif trigger == "ae_decision":
            result = decide(_obj(inputs.get("ae_decision")), _today())
        else:
            result = _halt(None, "UNKNOWN_TRIGGER", f"trigger_type {trigger!r} is not ticket or ae_decision")
    except Exception as e:                        # fail closed: an error always goes to a person
        result = _halt(None, "TOOL_ERROR", f"could not process the request ({type(e).__name__})")
    captured = {"router_result": result, "ticket_status": result["ticket_status"], "handler": result["handler"]}
    return {"output": result, "capture_variables": captured, "captured_variables": captured}
