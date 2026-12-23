"""
coi_acord: certificate of insurance check and the ACORD 25 draft. Child agent of CSR 1.
Built by phinite/broker_desk/build.py from tools/coi_check.py plus the part below. Edit those, not this file.
Policy in force, limits, endorsements, wording and residential exclusion, in that order; the first failure stops it.
No model, database or network. Nothing is issued.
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
KEY = "coi_acord"


TOPIC = re.compile(r"(?i)\bcg (?:20|24 04)\b|\bai\b|\babove\b|\bdeleted?\b|\bremoved\b|\bwithdrawn|\bterminated|\bexpired|\bnot attached|\bvoid\b|addition\w* insured|\binsureds?\b.*\bblanket|waiver|subrogation|primary|non-? ?contributory|transfer of rights")
_IF = r"(?: (?:where|when|as|if) required by (?:a )?(?:written )?(?:contract|contract or agreement|agreement))?"
_ED = r"(?: \d\d \d\d)?"
# The only wordings a draft may rely on. Anything else about these topics, even one extra word, is for the AE to read.
KNOWN = re.compile("|".join((
    rf"cg 20 10{_ED} (?:& |and )?cg 20 37{_ED}",
    rf"(?:blanket |automatic )?additional insured(?: endorsement| status)?{_IF}",
    rf"cg 20 (?:10|11|12|15|28|26|33|37|38){_ED}(?: additional insured(?: owners lessees or contractors(?: scheduled person or organization| completed operations| automatic status when required in (?:a written )?construction agreement with you)?| designated person or organization| managers or lessors of premises| vendors| lessor of leased equipment| state or (?:governmental agency or subdivision or political subdivision|political subdivisions)(?: permits(?: or authorizations)?)?| automatic status for other parties when required in (?:a )?written construction agreement)?)?",
    rf"(?:blanket )?waiver of subrogation(?: endorsement)?{_IF}",
    rf"cg 24 04{_ED}(?: waiver of transfer of rights of recovery against others(?: to us)?(?: waiver of subrogation)?)?",
    rf"(?:blanket )?primary (?:and |& )?non ?contributory(?: endorsement| wording)?{_IF}",
    rf"cg 20 01{_ED}(?: primary and non ?contributory(?: other insurance condition)?)?")))
LIVE = ("active", "in force", "inforce", "issued", "bound", "renewed", "current")
REQUIREMENTS = {"limits", "additional_insured", "waiver_of_subrogation", "primary_noncontributory"}


def _day(v):
    try:
        return dt.date.fromisoformat(str(v)[:10])
    except ValueError:
        return None


def doubts(t, today):
    """What a yes/no match cannot be trusted with. Each one stops the draft and goes to the AE. Old policy terms are ignored."""
    req = t.get("request") or {}
    out, lines = [], req.get("lines") or []
    current = [p for p in (t.get("account") or {}).get("prior_policies") or [] if isinstance(p, dict) and p.get("line") in lines
               and (_day(p.get("effective")) or today) <= today < (_day(p.get("expiration")) or dt.date.max)]
    for line in lines:
        if sum(p["line"] == line for p in current) > 1:
            out.append(f"{line}: two policies are in force; the AE picks the right one")
    for p in current:
        if any(v for k, v in p.items() if "cancel" in str(k).lower()) or str(p.get("status") or "active").strip().lower() not in LIVE:
            out.append(f"{p['line']}: the policy shows a cancellation or is not marked active")
        dec = p.get("dec_page") or {}
        who, name = (" ".join(re.findall(r"[a-z0-9]+", str(x or "").lower())) for x in (dec.get("named_insured") or dec.get("insured_name"), (t.get("account") or {}).get("insured_name")))
        if who and who != name:
            out.append(f"{p['line']}: the dec page names {dec.get('named_insured') or dec.get('insured_name')}, not this client")
        if dec.get("policy_number") and dec["policy_number"] != p.get("policy_number"):
            out.append(f"{p['line']}: the dec page is for policy {dec['policy_number']}")
        for k in ("endorsements", "forms", "exclusions"):
            for x in dec.get(k) or []:
                if TOPIC.search(str(x)) and (k == "exclusions" or not KNOWN.fullmatch(" ".join(re.findall(r"[a-z0-9&]+", str(x).lower())))):
                    out.append(f"{p['line']}: the AE has to read this wording: {x}")
    reqs = req.get("requirements") or {}
    out += [f"requirement not understood: {k}" for k in reqs if k not in REQUIREMENTS]
    if re.search(r"(?i)\$|\b\d[\d,.]*\s?(m|mm|k|mil|million|thousand)\b|\b\d{1,3}(,\d{3})+\b|per occurrence|aggregate", str(req.get("description") or "")):
        out.append("the description asks for amounts; check them against the limits")
    return out


def work(t, today):
    if t.get("type") != "COI":
        return None
    p = check(t, today)
    more = [] if p["halts"] else doubts(t, today)
    if more:
        p.update(gate="wording_or_status_needs_ae", escalations=p["escalations"] + more, drafts_awaiting_approval=[])
    return {"status": "halted" if p["halts"] else "escalate" if p["escalations"] else "done", "summary": f"certificate check: {p['gate'].replace('_', ' ')}",
            "needs": [], "flags": p["escalations"], "halts": p["halts"], "drafts": p["drafts_awaiting_approval"],
            "for_ae_review": [f"{l.get('line')} policy wording on file: {'; '.join(map(str, [*((l.get('dec_page') or {}).get('forms') or []), *((l.get('dec_page') or {}).get('endorsements') or [])])) or 'none listed'}"
                              for l in t["account"]["prior_policies"] if isinstance(l, dict) and l.get("line") in t["request"]["lines"]] * bool(p["drafts_awaiting_approval"]) + [f"additional insured was asked for, but {c.get('line') or 'one coverage'} on the draft says N" for d in p["drafts_awaiting_approval"] for c in d.get("coverages") or []
                              if ((t["request"].get("requirements") or {}).get("additional_insured")) and c.get("addl_insd") == "N"]}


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
