"""
coi_acord: certificate of insurance check and the ACORD 25 draft. Child agent of CSR 1.
Built by phinite/broker_desk/build.py from tools/coi_check.py plus the part below. Edit those, not this file.
Policy in force, limits, endorsements, wording and residential exclusion, in that order; the first failure stops it.
No model, database or network. Nothing is issued.
"""
# base: coi_check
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
