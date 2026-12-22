"""
underwriting: one Phinite custom tool with four deciders, all if/else:
  1. RISK        low risk continues; anything higher or unknown goes to the licensed AE. Phinite's Jev block
                 adds a second check. Low risk needs BOTH the limits below and a confident Jev "matches".
                 Jev can send a risk to the AE. It can never clear a risk that the limits stopped.
                 If Jev does not confirm the class, no route or carrier is suggested until the AE corrects or
                 confirms it: risk.class_confirmed_by_ae must equal the current NAICS code.
  2. CARRIER     which retail carriers fit, with the agency's preferred carriers listed first
  3. WHOLESALE   retail first; suggests wholesale if nothing fits or the class is wholesale-only
  4. ACORD       no submission, retail or wholesale, until every required form is complete and signed

It never says a carrier will approve a risk. Only the carrier's underwriter decides that. It compares the
risk with the agency's own appetite file. It never moves a risk to wholesale by itself; the AE chooses.
No model, database, environment variables or network. Nothing is submitted.

inputs: {"risk": {...}, "carriers": [...], "declinations": [...], "acord_forms": [...],
         "ae_choice": {...} or null, "ops_check": <the Jev answer, a session variable>}
"""
import datetime as dt
import json

# Low-risk limits confirmed by Travis Miragliotta, Dec 22 2026.
RULES = {
    "min_years_in_business": 3,
    "max_claims_5yr": 2,
    "largest_loss_usd": 10_000,          # a loss of this much or more is not low risk
    "max_loss_ratio": 0.60,
}
LARGEST_LOSS_USD_BY_LINE = {"AUTO": 1_000}   # commercial auto has a lower limit; other lines use largest_loss_usd
JEV_MIN_CONFIDENCE = 0.8                 # raised from 0.7 on Dec 22 2026; changeable; keep it equal to the Jev block's own setting
WHOLESALE_ONLY_NAICS = ()                # class prefixes that always go to wholesale; the agency fills this in
# Required forms by line, from csr-agent-team intake.py. "SUPPLEMENTAL" is the carrier's own application.
ACORD_BY_LINE = {
    "GL": ("ACORD 125", "ACORD 126"), "AUTO": ("ACORD 125", "ACORD 127", "ACORD 129"), "WC": ("ACORD 125", "ACORD 130"),
    "PROPERTY": ("ACORD 125", "ACORD 140"), "UMBRELLA": ("ACORD 125", "ACORD 131"), "BOP": ("ACORD 125", "SUPPLEMENTAL"),
    "PROFESSIONAL": ("ACORD 125", "SUPPLEMENTAL"), "CYBER": ("ACORD 125", "SUPPLEMENTAL"), "EPLI": ("ACORD 125", "SUPPLEMENTAL"),
    "LIQUOR": ("ACORD 125", "SUPPLEMENTAL"), "INLAND_MARINE": ("ACORD 125", "SUPPLEMENTAL"),
}
AM_BEST = ("A++", "A+", "A", "A-", "B++", "B+", "B", "B-", "C++", "C+", "C", "C-", "D", "E", "F", "S")
AM_BEST_FLOOR = "A-"                     # from thresholds.py
APPETITE_MAX_AGE_DAYS = 365              # from thresholds.py
NJ_DECLINATIONS = 3                      # N.J.A.C. 11:1-33.2, diligent effort


def _today():
    try:
        from zoneinfo import ZoneInfo
        return dt.datetime.now(ZoneInfo("America/New_York")).date()
    except Exception:
        return (dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=5)).date()


def _load(v, kind):
    v = json.loads(v) if isinstance(v, str) else v
    if not isinstance(v, kind):
        raise ValueError(f"expected {kind.__name__}")
    return v


def _num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and v >= 0


def _date(v):
    try:
        return dt.date.fromisoformat(str(v)[:10])
    except ValueError:
        return None


def _key(name):
    return " ".join(str(name or "").lower().split())


def risk_level(r):
    """LOW only when every fact is known and inside the limits. Returns (level, reasons)."""
    why, cap = [], LARGEST_LOSS_USD_BY_LINE.get(r.get("line"), RULES["largest_loss_usd"])
    checks = (("years_in_business", lambda v: v >= RULES["min_years_in_business"], f"under {RULES['min_years_in_business']} years in business"),
              ("claims_5yr", lambda v: v <= RULES["max_claims_5yr"], f"more than {RULES['max_claims_5yr']} claims in 5 years"),
              ("largest_loss", lambda v: v < cap, f"a loss of ${cap:,} or more"),
              ("loss_ratio", lambda v: v < RULES["max_loss_ratio"], f"loss ratio at or above {RULES['max_loss_ratio']:.0%}"))
    for field, good, msg in checks:
        if not _num(r.get(field)):
            why.append(f"{field} is unknown")
        elif not good(r[field]):
            why.append(msg)
    for field, msg in (("open_claims", "an open claim"), ("nonrenewed_or_cancelled", "a prior non-renewal or cancellation"),
                       ("coverage_lapse", "a lapse in coverage"), ("mixed_use", "mixed-use property")):
        if r.get(field) is not False:
            why.append(msg if r.get(field) is True else f"{field} is unknown")
    return ("HIGHER" if why else "LOW"), why


def jev_check(j):
    """None when Jev confidently says the operations match the class. Otherwise the reason it goes to the AE."""
    if not isinstance(j, dict) or not j:
        return "Jev did not return an answer"
    c = j.get("confidence")
    if not _num(c) or c > 1:
        return "Jev gave no usable confidence score"
    if c < JEV_MIN_CONFIDENCE or j.get("needs_review") not in (None, False, "false", "False"):
        return f"Jev is not confident enough ({c:.2f}, needs {JEV_MIN_CONFIDENCE:.2f})"
    if j.get("choice") != "matches":
        return f"Jev's answer on whether the work matches the class: {j.get('choice') or 'none'}"
    return None


def acord_missing(line, forms):
    """Required forms that are not complete AND signed by the applicant."""
    if line not in ACORD_BY_LINE:
        return [f"no form list for {line}"]
    done = {str(f.get("form") or "").strip().upper() for f in forms if f.get("complete") is True and f.get("signed_by_applicant") is True}
    return [f for f in ACORD_BY_LINE[line] if f not in done]


def _misfit(c, r, today):
    """Why this carrier does not fit, or None. Unknown facts are a misfit, never a guess."""
    states, naics = c.get("states") or [], c.get("naics_prefixes") or []
    lo, hi, rev = c.get("min_revenue"), c.get("max_revenue"), r.get("annual_revenue")
    seen = _date(c.get("observed"))
    if not str(c.get("confirmed_by") or "").strip():
        return "appetite not confirmed by anyone at the agency"
    if c.get("appointed") is not True:
        return "agency is not appointed with this carrier"
    if "*" not in states and r["state"] not in states:
        return f"does not write in {r['state']}"
    if not naics or ("*" not in naics and not any(p and str(r["naics"]).startswith(str(p)) for p in naics)):
        return "class of business is outside its appetite"
    if (lo is not None or hi is not None) and not _num(rev):
        return "revenue is unknown and this carrier has a revenue range"
    if lo is not None and rev < lo:
        return "revenue is below its range"
    if hi is not None and rev > hi:
        return "revenue is above its range"
    if c.get("am_best") not in AM_BEST or AM_BEST.index(c["am_best"]) > AM_BEST.index(AM_BEST_FLOOR):
        return f"AM Best rating is missing or below {AM_BEST_FLOOR}"
    if seen is None or seen > today or (today - seen).days > APPETITE_MAX_AGE_DAYS:
        return "appetite has not been verified in the last year"
    return None


def carrier_fit(r, carriers, declined, today):
    """(retail that fit, preferred first; wholesalers; ruled out with reasons)."""
    fit, wholesalers, out = [], [], []
    for c in carriers:
        if c.get("line") != r["line"]:
            continue
        pref = c.get("preferred_rank") if _num(c.get("preferred_rank")) else None
        why = _misfit(c, r, today)
        if why is None and _key(c.get("carrier")) in declined:
            why = "already declined this risk"
        if why:
            out.append({"carrier": c.get("carrier"), "preferred": pref is not None, "why": why})
        elif c.get("kind") == "wholesaler":
            wholesalers.append(c["carrier"])
        elif c.get("admitted") is not True:
            out.append({"carrier": c.get("carrier"), "preferred": pref is not None, "why": "not an admitted carrier; wholesale route only"})
        else:
            fit.append({"carrier": c["carrier"], "preferred": pref is not None, "rank": pref, "am_best": c["am_best"]})
    fit.sort(key=lambda x: (x["rank"] is None, x["rank"] or 0, AM_BEST.index(x["am_best"]), x["carrier"]))
    return [{k: v for k, v in x.items() if k != "rank"} for x in fit], sorted(wholesalers), out


def _declinations(r, items, today):
    """Different NJ-authorized insurers that actually declined this line, in writing. No reply is not a declination."""
    ok, ignored = {}, []
    for d in items:
        when = _date(d.get("date"))
        if (d.get("authorized_in_state") is True and d.get("line") == r["line"] and d.get("outcome") == "declined"
                and d.get("in_writing") is True and _key(d.get("carrier")) and when and when <= today):
            ok[_key(d["carrier"])] = d["carrier"]
        else:
            ignored.append(d.get("carrier"))
    return ok, ignored


def decide(risk, carriers, declinations, ae_choice, today, acord_forms=(), jev=None):
    missing = [f for f in ("ticket_id", "state", "line", "naics") if not risk.get(f)]
    if missing:
        return _halt(risk.get("ticket_id"), "risk facts missing: " + ", ".join(missing))
    if risk["state"] != "NJ":
        return _halt(risk["ticket_id"], "these rules cover NJ only")
    level, why = risk_level(risk)
    concern = jev_check(jev)
    if concern:                                   # one direction only: Jev raises the level, never lowers it
        level, why = "HIGHER", why + [concern]
    wholesale_only = any(p and str(risk["naics"]).startswith(str(p)) for p in WHOLESALE_ONLY_NAICS)
    forms = acord_missing(risk["line"], acord_forms)
    declined, ignored = _declinations(risk, declinations, today)
    fit, wholesalers, out = carrier_fit(risk, carriers, declined, today)
    left = max(0, NJ_DECLINATIONS - len(declined))
    unverified = bool(concern) and str(risk.get("class_confirmed_by_ae") or "") != str(risk["naics"])
    exempt = risk.get("exportable_or_exempt_confirmed_by_ae") is True
    surplus = {"declinations": sorted(declined.values()), "not_counted": ignored, "still_needed": 0 if exempt else left,
               "exempt_confirmed_by_ae": exempt, "clear": exempt or left == 0, "basis": "N.J.A.C. 11:1-33.2"}
    res = {"ticket_id": risk["ticket_id"], "risk_level": level, "risk_reasons": why, "retail_carriers": fit,
           "ruled_out": out, "wholesalers": wholesalers, "surplus_lines": surplus,
           "suggested_route": "RETAIL" if fit and not wholesale_only else "WHOLESALE", "missing_forms": forms, "carrier_approval": "not known; only the carrier's underwriter decides",
           "nothing_submitted": True}
    if unverified:                                # every suggestion below depends on the class, so give none
        return {**res, "retail_carriers": [], "ruled_out": [], "wholesalers": [], "suggested_route": None,
                "status": "awaiting_ae", "handler": "AE", "rule": "U-9",
                "reason": f"the class of business is not verified; no route or carrier is suggested until the AE corrects or confirms NAICS {risk['naics']}"}
    if ae_choice:
        return {**res, **_forms_gate(_apply_choice(ae_choice, fit, wholesalers, surplus), forms)}
    if wholesale_only:
        return {**res, "status": "awaiting_ae", "handler": "AE", "rule": "U-8", "reason": "this class is on the wholesale-only list; the AE confirms"}
    if level == "LOW" and fit:
        return {**res, **_forms_gate({"status": "ready_for_ae_signoff", "handler": "AE", "rule": "U-1",
                "reason": "low risk, a retail carrier fits and the forms are complete; the AE signs off on the submission"}, forms)}
    if fit:
        return {**res, "status": "awaiting_ae", "handler": "AE", "rule": "U-2", "reason": "higher or unknown risk; the AE picks retail or wholesale"}
    return {**res, "status": "awaiting_ae", "handler": "AE", "rule": "U-3", "reason": "no retail carrier fits; the AE decides on wholesale"}


def _forms_gate(step, forms):
    if step["status"] == "halted" or not forms:
        return step
    return {"status": "needs_acord_forms", "handler": "CSR 1 Documents", "rule": "U-7", "next_rule": step["rule"],
            "reason": "complete and get signed before submission: " + ", ".join(forms)}


def _apply_choice(ch, fit, wholesalers, surplus):
    def no(why):
        return {"status": "halted", "handler": "AE", "rule": "U-6", "reason": why}
    if ch.get("route") == "RETAIL":
        if ch.get("carrier") not in {c["carrier"] for c in fit}:
            return no("the chosen carrier is not on the list of retail carriers that fit")
        return {"status": "ready_for_ae_signoff", "route": "RETAIL", "handler": "AE", "rule": "U-4", "reason": f"AE chose {ch['carrier']}"}
    if ch.get("route") == "WHOLESALE":
        if ch.get("wholesaler") not in wholesalers:
            return no("the chosen wholesaler is not on the agency's confirmed list for this risk")
        if ch.get("paper") not in ("admitted", "surplus"):
            return no("say whether the wholesale paper is admitted or surplus")
        if ch["paper"] == "surplus" and not surplus["clear"]:
            return no(f"surplus lines needs {surplus['still_needed']} more written declination(s) from authorized insurers")
        return {"status": "ready_for_ae_signoff", "route": "WHOLESALE", "handler": "AE", "rule": "U-5", "reason": f"AE chose {ch['wholesaler']} ({ch['paper']})"}
    return no("route must be RETAIL or WHOLESALE")


def _halt(tid, why):
    return {"ticket_id": tid, "status": "halted", "handler": "AE", "rule": "U-0", "reason": why, "nothing_submitted": True}


def _jev_answer(inputs):
    """Phinite stores the answer as ops_check with fields; accept an object, JSON text or flattened names."""
    j = inputs.get("ops_check")
    if isinstance(j, str):
        j = json.loads(j)
    if j is None:
        j = {k: inputs.get(f"ops_check.{k}") for k in ("choice", "confidence", "needs_review") if f"ops_check.{k}" in inputs}
    if isinstance(j, dict) and "needs_review" not in j and inputs.get("needs_review") is not None:
        j = {**j, "needs_review": inputs["needs_review"]}
    return j


def main(inputs, env_variables):
    try:
        result = decide(_load(inputs.get("risk"), dict), _load(inputs.get("carriers") or [], list),
                        _load(inputs.get("declinations") or [], list), _load(inputs.get("ae_choice") or {}, dict), _today(),
                        _load(inputs.get("acord_forms") or [], list), _jev_answer(inputs))
    except Exception as e:                        # fail closed: an error always goes to a person
        result = _halt(None, f"could not process the request ({type(e).__name__})")
    captured = {"underwriting_result": result, "ticket_status": result["status"], "handler": result["handler"]}
    return {"output": result, "capture_variables": captured, "captured_variables": captured}
