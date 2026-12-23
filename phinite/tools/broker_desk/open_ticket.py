"""
open_ticket: the front gate. Runs before any agent sees a ticket, and again after the Email Reader has read an email.
Built by phinite/broker_desk/build.py from tools/csr_router.py plus the parts below. Edit those, not this file.

  1. masks SSN, FEIN, license numbers and birth dates
  2. IF a ticket was sent      -> uses it
     ELSE IF only an email     -> asks for the Email Reader, then keeps ONLY the facts that really appear in the email
  3. fixes spelling like "25%" or "auto", and lists values it cannot read so a person looks
  4. clears every older check result, so each check has to run again
  5. picks the CSR desk and the child agents that must run, with if/else. The agents follow it; ae_packet checks they did.

No model, database or network. Nothing is sent.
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
import hashlib

STATES = {"NJ": "new jersey", "NY": "new york", "PA": "pennsylvania", "CT": "connecticut", "DE": "delaware", "FL": "florida"}
MASKS = ((re.compile(r"\b\d{3}[- ]\d{2}[- ]\d{4}\b|\b\d{2}-\d{7}\b|\b\d{9}\b"), "[MASKED ID]"),
         (re.compile(r"(?i)\b(dob|date of birth|born(?: on)?)\b[:\s]*(?:[\d/.\-]{6,10}|[a-z]{3,9}\.? \d{1,2},? \d{4}|\d{1,2} [a-z]{3,9}\.?,? \d{4})"), r"\1 [MASKED DATE]"),
         (re.compile(r"\b[A-Za-z]\d{4}[ -]?\d{5}[ -]?\d{5}\b"), "[MASKED LICENSE]"))
SECRET_KEYS = re.compile(r"(?i)^(ssn|fein|ein|tax_id|dl_number|license_number|dob|date_of_birth)$")
NO_INJURY = re.compile(r"(?i)\b(no injur\w*|no one (was |is )?(hurt|injured)|nobody (was |is )?(hurt|injured)|not hurt|no one got hurt|nobody got hurt)\b")
INJURY = re.compile(r"(?i)\b(injur\w*|hurt\w*|ambulance|hospital\w*|emergency room|er|paramedics?|bleeding|bled|broke (his|her|their|a|an)\b|broken|fractur\w*|sprain\w*|concussion|"
                    r"unconscious|sore\w*|urgent care|neck|limping|pain|whiplash|stitches|surgery|doctor|died|dead|death|killed|fatal\w*)\b")
MONEY = re.compile(r"(?i)\$\s?(\d[\d,]*(?:\.\d+)?)\s?(k|thousand|grand|m|million)?\b|\b(\d[\d,]*(?:\.\d+)?)\s?(k|thousand|grand|million|dollars)\b")
# On anything that is not a claim ticket. Trade and policy phrases are removed first so "bodily injury limit" is not an accident.
NOT_A_CLAIM = re.compile(r"(?i)bodily injur\w* (?:and|&|/|or) property damage|(?:bodily injury|property damage) (?:limit|liability|coverage|deductible)s?|personal (and|&) advertising injury|advertising injury|damage to (rented )?premises|fire (alarm|sprinkler|protection|suppression|extinguisher|legal)\w*|flood zone")
CLAIMISH = re.compile(r"(?i)\b(accident|crash\w*|collision|collided|sideswiped|hit|struck|pedestrian|rear-? ?ended|injur\w*|hurt|bleeding|burned|surgery|bodily injury|property damage|broke (his|her|their|a|an)\b|ambulance|paramedics?|hospitali[sz]ed|(to|in|at) the (hospital|er|emergency room)|urgent care|"
                      r"lawsuit|sued|suing|summons|subpoena|attorney|lawyer|stolen|theft|robbed|vandali\w*|break-?in|broke into|fire|flood\w*|burst|leak\w*|slipped|tripped|fell|damaged?|died|killed)\b")
LINE_NAMES = {"BAP": "AUTO", "UMB": "UMBRELLA", "EXCESS": "UMBRELLA", "WORK COMP": "WC", "PROP": "PROPERTY", "COMMERCIAL AUTO": "AUTO", "BUSINESS AUTO": "AUTO", "CA": "AUTO", "GENERAL LIABILITY": "GL", "CGL": "GL", "WORKERS COMP": "WC", "WORKERS COMPENSATION": "WC"}
CLEARED = ("coi_acord", "dec_pages", "exclusions", "loss_runs", "renewal_review", "policy_check", "quote_intake", "mixed_use", "client_service", "claims_fnol")
MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")
LINES = ("GL", "AUTO", "WC", "PROPERTY", "UMBRELLA", "BOP", "PROFESSIONAL", "CYBER", "EPLI", "LIQUOR", "INLAND_MARINE")
CHANGE_TYPES = ("ADD_DRIVER", "REMOVE_DRIVER", "ADD_VEHICLE", "REMOVE_VEHICLE", "ADD_LOCATION", "LIMIT_CHANGE", "NAME_CHANGE", "ADDRESS_CHANGE", "BILLING", "POLICY_QUESTION")


CARD = re.compile(r"\b(?:\d{4}[ -]\d{4}[ -]\d{4}[ -]\d{4}|\d{4}[ -]\d{6}[ -]\d{5}|\d{13,16})\b")
KEEP = ("policy_number", "ticket_id", "ClientNumber", "client_number")


def _card(m):
    d = [int(x) for x in re.sub(r"\D", "", m.group(0))][::-1]
    return "[MASKED CARD]" if (sum(d[::2]) + sum(sum(divmod(2 * x, 10)) for x in d[1::2])) % 10 == 0 else m.group(0)


def mask_text(s):
    s = CARD.sub(_card, s)
    for pat, to in MASKS:
        s = pat.sub(to, s)
    return s


def mask(v, key=""):
    if isinstance(v, dict):
        return {k: mask(x, k) for k, x in v.items()}
    if isinstance(v, list):
        return [mask(x, key) for x in v]
    if SECRET_KEYS.match(str(key)) and v not in (None, ""):
        return "[ON FILE]"
    return mask_text(v) if isinstance(v, str) and key not in KEEP else v


def injury_in(text):
    """True, False or None. False only when someone says nobody was hurt and nothing else points to an injury."""
    rest = NO_INJURY.sub(" ", text)
    if INJURY.search(rest):
        return True
    said_no = NO_INJURY.search(text)
    return False if said_no and not re.search(r"(?i)\b(but|except|although|however)\b", rest) else None


def biggest_money(text):
    big = {"k": 1e3, "thousand": 1e3, "grand": 1e3, "m": 1e6, "million": 1e6}
    return max((float((a or b).replace(",", "")) * big.get((u or v or "").lower(), 1) for a, u, b, v in MONEY.findall(text)), default=None)


def claimish(text):
    return bool(CLAIMISH.search(NOT_A_CLAIM.sub(" ", text)))


def line_name(v):
    name = " ".join(str(v).upper().replace("-", " ").split())
    return "AUTO" if re.search(r"\bAUTO(MOBILE)?S?\b", name) else LINE_NAMES.get(name, name)


def tidy(t):
    """Fixes harmless spelling, and lists what it cannot read so a person looks. It never guesses a value."""
    bad = []

    def num(box, key, pct=False, scale=1):
        v = box.get(key)
        if isinstance(v, str) and v.strip():
            m = re.fullmatch(r"\$?\s*([+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?)\s*(%?)", v.strip())
            v = float(m.group(1).replace(",", "")) / (scale if m.group(2) else 1) if m and (pct or not m.group(2)) else v
        if isinstance(v, bool) or not (v in (None, "") or isinstance(v, (int, float)) and v == v and abs(v) != float("inf")):
            bad.append(key)
            v = None
        box[key] = v

    def flag(box, key):
        v = box.get(key)
        v = {"yes": True, "true": True, "no": False, "false": False}.get(v.strip().lower(), v) if isinstance(v, str) else v
        if v is not None and not isinstance(v, bool):
            bad.append(key)
            v = None
        box[key] = v

    if isinstance(t.get("line"), str):
        t["line"] = line_name(t["line"])
        if t["line"] and t["line"].replace(" ", "_") not in LINES:
            bad.append(f"line of business ({t['line'][:30]})")
    boxes = [t.get("proposal"), t.get("issued"), *(t.get("policies") or []), *(t.get("carriers") or []), *((t.get("account") or {}).get("prior_policies") or [])] if isinstance(t.get("account") or {}, dict) else []
    for box in boxes:
        if isinstance(box, dict) and isinstance(box.get("line"), str):
            box["line"] = line_name(box["line"])
    if isinstance(t.get("request"), dict) and isinstance(t["request"].get("lines"), list):
        t["request"]["lines"] = [line_name(x) if isinstance(x, str) else x for x in t["request"]["lines"]]
    if t.get("type") == "RENEWAL":
        for k in ("nonrenewal_notice", "renewal_on_file"):
            if k in t:
                flag(t, k)
        if "renewal_rate_change_pct" in t:
            num(t, "renewal_rate_change_pct", pct=True)
            if 0 < abs(t["renewal_rate_change_pct"] or 0) < 1:      # 0.25 could mean 0.25% or 25%
                bad.append("renewal_rate_change_pct")
    if isinstance(t.get("loss_runs"), dict):
        for k in ("claims_5yr", "largest_loss", "loss_ratio"):
            if k in t["loss_runs"]:
                num(t["loss_runs"], k, pct=k == "loss_ratio", scale=100)
        for k in ("claims_5yr", "largest_loss", "loss_ratio"):
            if (t["loss_runs"].get(k) or 0) < 0:
                bad.append(k)
                t["loss_runs"][k] = None
        if (t["loss_runs"].get("loss_ratio") or 0) > 5:         # 20 could mean 20% or 2000%
            bad.append("loss_ratio")
            t["loss_runs"]["loss_ratio"] = None
    words = " ".join(v for k, v in prose(t).items() if k not in ("described_operations", "certificate description"))
    if t.get("type") == "CLAIM":
        if "estimated_loss" in t:
            num(t, "estimated_loss")
            if t["estimated_loss"] is not None and t["estimated_loss"] <= 0:
                bad.append("estimated_loss")
                t["estimated_loss"] = None
        if t.get("injury") is False and injury_in(words):
            bad.append("injury (marked no, but the description reads like an injury)")
            t["injury"] = None
        top = biggest_money(words)
        if top is not None and top >= URGENT_LOSS_USD and (t.get("estimated_loss") or 0) < top:
            bad.append("estimated_loss (the description has a larger amount)")
            t["estimated_loss"] = None
    elif claimish(words):
        t["possible_claim"] = True
    if bad:
        t["unreadable"] = list(dict.fromkeys(bad))
    return t


def _flat(s):
    return re.sub(r"[^a-z0-9]+", " ", str(s).lower()).strip()


def _date_in(v, text):
    """An ISO date counts only when its day, and its month by name or number, are in the email."""
    try:
        d = dt.date.fromisoformat(str(v)[:10])
    except ValueError:
        return None
    low = text.lower()
    named = re.search(rf"\b{MONTHS[d.month - 1]}[a-z]*\.? {d.day}\b|\b{d.day} {MONTHS[d.month - 1]}", low)
    digits = re.search(rf"\b0?{d.month}[/-]0?{d.day}([/-](\d\d)?{d.year % 100:02d})?\b", low) or d.isoformat() in low
    return d.isoformat() if named or digits else None


def from_email(text, facts, extra):
    """Turns the Email Reader's answer into a ticket. A fact that is not in the email is dropped and listed."""
    flat, dropped, out = f" {_flat(text)} ", [], {}

    def said(k):
        v = facts.get(k)
        if v in (None, "", "unknown", "null", [], {}):
            return None
        if _flat(v) and f" {_flat(v)} " in flat:
            return " ".join(str(v).split())[:300]
        dropped.append(k)
        return None

    def number(k):
        v = facts.get(k)
        n = re.sub(r"[^\d.]", "", str(v)) if v not in (None, "") else ""
        if not n:
            return None
        if n.split(".")[0] in {re.sub(r"\D", "", x) for x in re.findall(r"\d[\d,]*", text)}:
            return float(n) if "." in n and not n.endswith(".0") else int(float(n))
        dropped.append(k)
        return None

    def date(k):
        v = facts.get(k)
        d = _date_in(v, text) if v else None
        if v and v != "unknown" and not d:
            dropped.append(k)
        return d

    kind = str(facts.get("type") or "").upper()
    line = str(facts.get("line") or "").upper()
    line = line if line in LINES else None
    state = str(extra.get("risk_state") or "").upper() or None
    if not state:
        s = str(facts.get("risk_state") or "").upper()
        state = s if s in STATES and (re.search(rf"\b{s}\b", text) or STATES[s] in text.lower()) else None
    out = {"ticket_id": extra.get("ticket_id") or "EM-" + hashlib.sha256(text.encode()).hexdigest()[:8].upper(),
           "type": kind if kind in LEAD else "SERVICE", "source": "email", "risk_state": state, "line": line,
           "insured_name": said("insured_name"), "client_message": text[:6000]}
    if len(text) > 1500:
        out["message_cut"] = True                               # nobody has checked the rest, so it cannot skip the AE
    if out["type"] != "CLAIM" and claimish(text):
        out["possible_claim"] = True
    if out["type"] == "COI":
        out.update(account={"insured_name": out["insured_name"], "prior_policies": []},
                   request={"holder_name": said("holder_name"), "holder_address": said("holder_address"), "lines": [line] if line else [],
                            "description": "", "requirements": {"additional_insured": bool(re.search(r"(?i)additional(ly)? insured", text))}})
    elif out["type"] == "CLAIM":
        out.update(date_of_loss=date("date_of_loss"), description=text[:800], estimated_loss=number("estimated_loss"),
                   injury=injury_in(text), policies=[])
        top = biggest_money(text)
        if out["estimated_loss"] is not None and top is not None and top > out["estimated_loss"]:
            out["estimated_loss"] = None                        # the email has a bigger amount; a person decides which one is the loss
            dropped.append("estimated_loss")
    elif out["type"] in ("RENEWAL", "POLICY_CHECK", "LOSS_RUNS"):
        out.update(policy_number=said("policy_number"), carrier=said("carrier"), expiration=date("expiration"))
    elif out["type"] in ("QUOTE", "MIXED_USE"):
        out.update(described_operations=said("operations"), risk={"state": state, "years_in_business": number("years_in_business"), "annual_revenue": number("annual_revenue")})
    else:
        change = str(facts.get("change_type") or "").upper()
        if str(facts.get("action") or "").upper() == "TICKET_STATUS" and kind == "SERVICE":
            out["action"] = "TICKET_STATUS"
        else:
            out.update(change_type=change if change in CHANGE_TYPES else None, details=text[:800], policies=[])
            if facts.get("vin"):
                out["vehicle"] = {"vin": said("vin")}
    out["dropped_facts"] = dropped
    return out


def open_ticket(inputs, today):
    raw = inputs.get("ticket")
    t = _obj(raw) if raw else {}
    email = mask_text(str(inputs.get("email_text") or "")).strip() or str(inputs.get("masked_email") or "")
    if t and str(inputs.get("email_text") or "").strip():
        if not str(t.get("source") or "").startswith("email") or t.get("client_message") != email[:6000]:
            return t, email, _halt(t.get("ticket_id"), "BOTH_SENT", "a ticket and a different email arrived together; send one at a time")
    if not t:
        if not email:
            return {}, "", _halt(None, "EMPTY", "neither a ticket nor an email was sent")
        facts = inputs.get("email_facts")
        if not facts:
            return {}, email, {"ticket_status": "reading_email", "desk": None}
        if isinstance(facts, str):
            m = re.search(r"\{.*\}", facts, re.S)
            try:
                facts = json.loads(m.group(0)) if m else {}
            except ValueError:                                  # the reader's answer was unusable; the AE still gets the email
                facts = {}
        t = from_email(email, facts if isinstance(facts, dict) else {}, inputs)
    elif t.get("source") == "email" and str(t.get("confirmed_by") or "").strip():
        t = {**t, "source": "email, checked by a person"}       # the CSR checked the facts and sent the ticket again
    t = tidy(mask(t))
    return t, email, route(t, today)


def main(inputs, env_variables):
    t, email = {}, ""
    try:
        if (inputs.get("trigger_type") or "ticket") not in ("ticket", "ae_decision"):
            raise ValueError("trigger_type")
        t, email, r = open_ticket(inputs, _today())
    except Exception as e:                        # fail closed: a person sees it
        email = mask_text(str(inputs.get("email_text") or "")).strip() or str(inputs.get("masked_email") or "")
        try:                                      # keep what was sent, so the AE can read it
            t = mask(_obj(inputs.get("ticket") or {}))
        except Exception:
            t = {}
        r = _halt(None, "TOOL_ERROR", f"could not open the ticket ({type(e).__name__})")
    reading = r["ticket_status"] == "reading_email"
    desk = "EMAIL" if reading else r.get("desk") or "CSR 4 Client Service"      # a broken ticket still reaches the AE through CSR 4
    out = {"next": "call Email Reader, then call open_ticket again" if reading else f"finish with: This ticket belongs to {desk}",
           "assigned_desk": desk, "child_agents_to_run": [] if reading or r["ticket_status"] == "halted" else plan_for(t), "ticket_id": t.get("ticket_id"), "ticket_type": t.get("type"),
           "problem": r.get("reason") if r["ticket_status"] == "halted" else None}
    # Old results never count for this run: every check has to run again.
    cap = {**{f"{c}_result": {} for c in CLEARED}, **{f"{c}_note": "" for c in CLEARED}, "ops_check": {}, "underwriting_result": {}}
    cap.update({"ticket": t, "masked_email": email, "assigned_desk": desk, "child_agents_to_run": ", ".join(out["child_agents_to_run"]) or "none", "front_gate": r})
    return {"output": out, "capture_variables": cap, "captured_variables": cap}
