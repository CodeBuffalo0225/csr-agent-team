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
# base: csr_router
# parts: _lanes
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
