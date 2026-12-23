"""
exclusions: which exclusions on the policy matter for this work. Child agent of CSR 1.
Built by phinite/broker_desk/build.py from tools/coi_check.py plus the part below; the table is copied from engine/csrdesk/exclusions.py.
Every hit is a review prompt for the AE, never a coverage decision. No model, database or network.
"""
import datetime as dt
import json
import re

LINES = {"GL", "AUTO", "WC", "PROPERTY", "UMBRELLA", "BOP", "PROFESSIONAL", "CYBER", "INLAND_MARINE"}
PROPERTY_LINES = {"PROPERTY", "INLAND_MARINE"}
CHECKABLE = {"GL", "AUTO", "WC", "BOP"}
FLAGS = ("additional_insured", "waiver_of_subrogation", "primary_noncontributory")

# Blanket wording covers any holder the insured's written contract requires.
BLANKET = {
    "additional_insured": ("CG 20 33", "CG 20 38", "blanket additional insured",
                           "additional insured where required by written contract",
                           "additional insured - automatic status"),
    "waiver_of_subrogation": ("blanket waiver", "waiver of subrogation where required by written contract",
                              "waiver of transfer of rights of recovery where required by written contract"),
    "primary_noncontributory": ("primary and noncontributory", "primary and non-contributory", "CG 20 01"),
}
# Scheduled forms cover only holders named on the schedule, so the AE must confirm.
SCHEDULED = {
    "additional_insured": ("CG 20 10", "CG 20 26", "CG 20 37", "CA 20 48"),
    "waiver_of_subrogation": ("CG 24 04", "CA 04 44", "WC 00 03 13"),
    "primary_noncontributory": (),
}
RESIDENTIAL = ("residential", "tract housing", "habitational")
COVERAGE_WORDS = re.compile(
    r"insured|waiver|subrogat|primary|non-?contributory|umbrella|excess|limit|covered|coverage|"
    r"indemn|hold harmless|\$|\d{1,3}(,\d{3})+", re.I)
ID_NUMBERS = re.compile(r"\b\d{3}-\d{2}-\d{4}\b|\b\d{2}-\d{7}\b|\b[A-Za-z]\d{7,}\b|\b\d{9,}\b")


def _norm(s):
    return re.sub(r"\s+", " ", str(s).replace("-", " ")).strip().lower()


def _money(n):
    return f"${n:,.0f}"


def _date(s):
    return dt.date.fromisoformat(str(s)[:10])


def _today():
    try:
        from zoneinfo import ZoneInfo
        return dt.datetime.now(ZoneInfo("America/New_York")).date()
    except Exception:
        return (dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=5)).date()


def _is_number(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _find_ticket(inputs):
    if not isinstance(inputs, dict):
        raise ValueError("inputs must be an object")
    t = inputs.get("ticket", inputs)
    if isinstance(t, str):
        t = json.loads(t)
    if not isinstance(t, dict):
        raise ValueError("ticket must be an object")
    return t


def _problems(t):
    """Everything missing or malformed. Any entry halts the ticket."""
    out = []
    if t.get("type") != "COI":
        out.append(f"ticket.type must be COI, got {t.get('type')!r}")
    if not t.get("ticket_id"):
        out.append("ticket_id is missing")
    a, r = t.get("account"), t.get("request")
    if not isinstance(a, dict):
        out.append("account is missing")
        a = {}
    if not isinstance(r, dict):
        out.append("request is missing")
        r = {}
    if not a.get("insured_name"):
        out.append("account.insured_name is missing")
    if not r.get("holder_name"):
        out.append("request.holder_name is missing")
    if not r.get("holder_address"):
        out.append("request.holder_address is missing")
    lines = r.get("lines")
    if not isinstance(lines, list) or not lines:
        out.append("request.lines is missing")
    elif any(l not in LINES for l in lines):
        out.append(f"request.lines has an unknown line: {lines}")
    if r.get("project_type") not in (None, "residential", "commercial"):
        out.append("request.project_type must be residential, commercial or null")
    req = r.get("requirements")
    if not isinstance(req, dict):
        out.append("request.requirements is missing")
        req = {}
    for f in FLAGS:
        if f in req and not isinstance(req[f], bool):
            out.append(f"request.requirements.{f} must be true or false")
    limits = req.get("limits") or {}
    if not isinstance(limits, dict):
        out.append("request.requirements.limits must be an object")
    else:
        for k, v in limits.items():
            if "." not in k or k.split(".")[0] not in LINES or not _is_number(v):
                out.append(f"bad required limit {k}: {v!r}")
    pols = a.get("prior_policies")
    if not isinstance(pols, list) or not pols:
        out.append("account.prior_policies is missing: the ticket was cut down before it reached this tool")
        pols = []
    for i, p in enumerate(pols):
        if not isinstance(p, dict):
            out.append(f"policy {i} is not an object")
            continue
        for k in ("line", "carrier", "policy_number", "effective", "expiration"):
            if not p.get(k):
                out.append(f"policy {i}: {k} is missing")
        if re.search(r"MASK|\[POLICY|\u2022", str(p.get("policy_number") or ""), re.I):
            out.append(f"policy {i}: policy_number is masked; a certificate needs the real one")
        for k in ("effective", "expiration"):
            try:
                _date(p.get(k))
            except ValueError:
                out.append(f"policy {i}: {k} is not a date")
        dec = p.get("dec_page")
        if dec is not None:
            if not isinstance(dec, dict) or not isinstance(dec.get("limits"), dict):
                out.append(f"policy {i}: dec_page.limits is missing")
            else:
                if any(not _is_number(v) for v in dec["limits"].values()):
                    out.append(f"policy {i}: a dec_page limit is not a number")
                for k in ("forms", "endorsements", "exclusions"):
                    if not isinstance(dec.get(k), list):
                        out.append(f"policy {i}: dec_page.{k} is missing")
    return out


def _in_force(policies, line, on):
    hits = [p for p in policies if p["line"] == line and _date(p["effective"]) <= on < _date(p["expiration"])]
    return max(hits, key=lambda p: p["effective"]) if hits else None


def _endorsement(dec, flag):
    listed = [_norm(x) for x in dec["forms"] + dec["endorsements"]]
    for status, needles in (("listed", BLANKET[flag]), ("scheduled", SCHEDULED[flag])):
        if any(_norm(n) in x for n in needles for x in listed):
            return status
    return "not_listed"


def _gaps(lines, active, req):
    gaps = []
    for key, need in (req.get("limits") or {}).items():
        line, name = key.split(".", 1)
        if line not in lines:
            gaps.append(f"{key} required at {_money(need)}, but {line} is not on this request")
            continue
        have = active[line]["dec_page"]["limits"].get(name)
        if have is None:
            gaps.append(f"{line} {name} required at {_money(need)}; not shown on the dec page")
        elif have < need:
            gaps.append(f"{line} {name} is {_money(have)}; the holder requires {_money(need)}")
    for flag in FLAGS:
        if not req.get(flag):
            continue
        label = flag.replace("_", " ")
        if not any(l in CHECKABLE for l in lines):
            gaps.append(f"{label} required, but none of the requested lines can be checked for it")
        for line in lines:
            if line not in CHECKABLE or (line == "WC" and flag != "waiver_of_subrogation"):
                continue
            status = _endorsement(active[line]["dec_page"], flag)
            if status == "not_listed":
                gaps.append(f"{line}: {label} required; no supporting endorsement on the dec page")
            elif status == "scheduled":
                gaps.append(f"{line}: {label} rests on a scheduled form; confirm the holder is named on it")
    return gaps


def _draft(t, lines, active):
    a, r = t["account"], t["request"]
    req = r["requirements"]
    letters, coverages = {}, []
    for line in lines:
        p, dec = active[line], active[line]["dec_page"]
        letters.setdefault(p["carrier"], chr(65 + len(letters)))
        yn = {f: "Y" if req.get(f) and line in CHECKABLE and _endorsement(dec, f) == "listed" else "N" for f in FLAGS}
        coverages.append({
            "insurer": letters[p["carrier"]], "line": line, "policy_number": p["policy_number"],
            "effective": p["effective"], "expiration": p["expiration"], "limits": dec["limits"],
            "claims_made": any(n in _norm(f) for f in dec["forms"] for n in ("cg 00 02", "claims made")),
            "addl_insd": yn["additional_insured"], "subr_wvd": yn["waiver_of_subrogation"],
            "primary_noncontributory": yn["primary_noncontributory"]})
    desc = ID_NUMBERS.sub("[MASKED]", r.get("description") or "").strip()
    if desc and not desc.endswith("."):
        desc += "."
    ai = [c["line"] for c in coverages if c["addl_insd"] == "Y"]
    if ai:
        desc += (f" Certificate holder is included as additional insured on {', '.join(ai)} where required by"
                 " written contract, per the policy's endorsement.")
    if any(c["subr_wvd"] == "Y" for c in coverages):
        desc += " Waiver of subrogation applies where required by written contract, per the policy's endorsement."
    if any(c["primary_noncontributory"] == "Y" for c in coverages):
        desc += " Coverage is primary and noncontributory where required by written contract, per the policy's endorsement."
    return {
        "draft_id": f"{t['ticket_id']}/0", "form": "ACORD 25", "approval_scope": f"issue_coi:{t['ticket_id']}/0",
        "status": "AWAITING_AE_APPROVAL", "insured": a["insured_name"], "insured_address": a.get("mailing_address"),
        "insurers": {v: k for k, v in letters.items()}, "coverages": coverages,
        "description_of_operations": desc.strip(),
        "certificate_holder": {"name": r["holder_name"], "address": r["holder_address"]}}


def check(t, today):
    base = {"ticket_id": t.get("ticket_id"), "ticket_type": t.get("type"), "checked_on": today.isoformat(),
            "ticket_status": "", "gate": "", "escalations": [], "halts": [], "drafts_awaiting_approval": [],
            "nothing_sent": True}

    def stop(kind, gate, reasons):
        base["ticket_status"] = "halted" if kind == "halts" else "escalated"
        base["gate"], base[kind] = gate, reasons
        return base

    bad = _problems(t)
    if bad:
        return stop("halts", "invalid_ticket", bad)
    a, r = t["account"], t["request"]
    lines = list(dict.fromkeys(r["lines"]))
    prop = [l for l in lines if l in PROPERTY_LINES]
    if prop:
        return stop("escalations", "property_needs_evidence_form",
                    [f"{', '.join(prop)} belongs on ACORD 24/27/28, not ACORD 25"])
    if COVERAGE_WORDS.search(r.get("description") or ""):
        return stop("escalations", "description_asserts_coverage",
                    ["the requested description makes a coverage statement; the AE must word it"])
    active = {l: _in_force(a["prior_policies"], l, today) for l in lines}
    lapsed = [l for l in lines if active[l] is None]
    if lapsed:
        return stop("escalations", "no_policy_in_force", [f"no {l} policy in force on {today}" for l in lapsed])
    no_dec = [l for l in lines if not active[l].get("dec_page")]
    if no_dec:
        return stop("halts", "dec_page_missing", [f"{l}: declarations page is missing" for l in no_dec])
    gaps = _gaps(lines, active, r["requirements"])
    if gaps:
        return stop("escalations", "requirement_not_supported", gaps)
    if r.get("project_type") == "residential":
        listed = [_norm(x) for l in lines for k in ("exclusions", "forms", "endorsements") for x in active[l]["dec_page"][k]]
        if any(n in x for n in RESIDENTIAL for x in listed):
            return stop("escalations", "critical_exclusion",
                        ["residential project, and the policy lists a residential exclusion"])
    base["ticket_status"], base["gate"] = "awaiting_ae", "passed"
    base["drafts_awaiting_approval"] = [_draft(t, lines, active)]
    base["exclusions_for_ae"] = [f"{l}: {x}" for l in lines for x in active[l]["dec_page"]["exclusions"]]
    return base


# ---- broker desk ----
KEY = "exclusions"
# (operation, exclusion, words that show it on the dec page, why it matters)
BY_OPERATION = (
    (r"landscap|lawn|tree|snow", "pesticide / herbicide application (pollution)",
     ("CG 21 49", "total pollution", "pesticide", "herbicide"),
     "chemical application is a pollution exposure; a total pollution exclusion removes it"),
    (r"landscap|lawn|snow", "snow and ice removal",
     ("snow", "ice removal"), "many landscaping forms exclude or sublimit snow plowing; slip-and-fall is the frequent claim"),
    (r"tree", "tree trimming / removal height limitation",
     ("height", "tree trimming", "tree removal"), "height and tree-felling limitations are common on landscaper programs"),
    (r"contract|construct|roof|plumb|electric|hvac|carpent|paint|landscap|masonry|concrete",
     "work performed by subcontractors", ("CG 22 94", "CG 22 95", "subcontractor"),
     "removes the subcontractor exception to the your-work exclusion"),
    (r"contract|construct|roof|plumb|electric|hvac|carpent|paint",
     "residential construction / tract housing", ("residential", "tract housing", "habitational"),
     "residential exclusions are carrier-specific and void coverage for home work"),
    (r"contract|construct|roof|masonry|concrete", "action over / injury to employees of contractors",
     ("action over", "injury to employee", "contractor's employee"), "removes coverage for third-party-over actions in NY/NJ"),
    (r"roof", "roofing height / hot work", ("height", "hot work", "torch"), "height limitations and torch-down exclusions"),
    (r"contract|construct|engineer|design|architect", "contractors professional liability",
     ("CG 22 79", "professional"), "design or specification work is excluded; may need a professional policy"),
    (r"contract|construct|landscap|plumb|electric|hvac", "designated operations / classification limitation",
     ("CG 21 44", "designated", "classification limitation"), "coverage only for the listed operations; any other work is uncovered"),
    (r"restaurant|bar|tavern|pub|nightclub|brew|liquor|catering", "assault and battery",
     ("assault", "battery"), "the most common bar/restaurant exclusion; often needs a separate sublimit"),
    (r"restaurant|bar|tavern|pub|nightclub|brew|liquor|catering", "liquor liability",
     ("liquor",), "the GL liquor exclusion applies when the insured is in the business of serving alcohol"),
    (r"daycare|child|school|camp|youth|church|nonprofit", "abuse and molestation",
     ("abuse", "molestation"), "often excluded outright; a separate coverage part is needed"),
    (r".*", "access or disclosure of confidential or personal data", ("CG 21 06", "data", "confidential"),
     "GL generally does not respond to a data breach; cyber is a separate line"),
    (r".*", "communicable disease", ("CG 21 32", "communicable disease"), "common on GL since 2020; matters for food, care and events"),
)


def work(t, today):
    if t.get("type") != "COI":
        return None
    a, r = t.get("account") or {}, t.get("request") or {}
    ops = f"{a.get('description_of_operations') or ''} {r.get('description') or ''} {a.get('insured_name') or ''}".lower()
    pols = [p for p in (_in_force(a.get("prior_policies") or [], l, today) for l in r.get("lines") or []) if p and p.get("dec_page")]
    if not pols:
        return {"status": "halted", "summary": "no dec page to read exclusions from", "needs": [], "flags": [], "halts": ["account.prior_policies is missing, or has no dec page in force"], "drafts": []}
    listed = [re.sub(r"\s+", " ", str(x)).lower() for p in pols for k in ("exclusions", "forms", "endorsements") for x in p["dec_page"].get(k) or []]
    review = [f"the policy has an EXCLUSION for {name}: {why}" for pat, name, evidence, why in BY_OPERATION
              if pat != ".*" and re.search(pat, ops) and any(e.lower() in x for e in evidence for x in listed)]
    known = [str(x) for p in pols for x in p["dec_page"].get("exclusions") or []]
    return {"status": "done", "summary": f"{len(known)} exclusion(s) listed, {len(review)} touch this kind of work", "needs": [], "flags": [], "halts": [], "drafts": [],
            "for_ae_review": review + [f"listed: {x}" for x in known]}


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
