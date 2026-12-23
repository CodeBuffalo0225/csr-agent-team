"""
quote_intake: collects the quote facts and lists what is missing. Child agent of CSR 3.
Built by phinite/broker_desk/build.py from tools/csr3_new_business.py plus the part below. Edit those, not this file.
Reads a HawkSoft, Applied Epic or AMS360 record, or plain facts. Hands clean facts to Jev and Underwriting.
No model, database or network. Nothing is submitted.
"""
import datetime as dt
import json
import re

SYSTEMS = {"hawksoft": "HawkSoft", "applied_epic": "Applied Epic", "ams360": "AMS360"}
FACTS = ("naics", "state", "business_class", "described_operations", "annual_revenue", "years_in_business",
         "nonrenewed_or_cancelled", "coverage_lapse", "mixed_use")
MAPPABLE = FACTS[:6] + ("client_number", "business_start_date")
NUMBERS = ("annual_revenue", "years_in_business")
YES_NO = ("nonrenewed_or_cancelled", "coverage_lapse", "mixed_use")


def _today():
    try:
        from zoneinfo import ZoneInfo
        return dt.datetime.now(ZoneInfo("America/New_York")).date()
    except Exception:
        return (dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=5)).date()


def _load(v):
    v = json.loads(v) if isinstance(v, str) else v
    if not isinstance(v, dict):
        raise ValueError("expected an object")
    return v


def _get(d, path):
    """Read a.b.c without caring about upper or lower case. A flat export column named 'a.b.c' or 'NAICS Code' works too."""
    if not isinstance(d, dict):
        return None
    low = {str(k).strip().lower(): v for k, v in d.items()}
    if path.strip().lower() in low:
        return low[path.strip().lower()]
    head, _, rest = path.partition(".")
    return _get(low.get(head.strip().lower()), rest) if rest else None


def _find(node, name):
    """Every non-blank value stored under this field name, anywhere in the record."""
    if isinstance(node, list):
        return [x for n in node for x in _find(n, name)]
    if not isinstance(node, dict):
        return []
    out = []
    for k, v in node.items():
        if str(k).lower() == name.lower() and v not in (None, "") and not isinstance(v, (dict, list)):
            out.append(v)
        else:
            out += _find(v, name)
    return out


def _number(v):
    if isinstance(v, bool) or v is None:
        return None
    if isinstance(v, (int, float)):
        return v if v >= 0 else None
    t = re.sub(r"[$,\s]", "", str(v))
    return (float(t) if "." in t else int(t)) if re.fullmatch(r"\d+(\.\d+)?", t) else None


def _bool(v):
    if isinstance(v, bool):
        return v
    return {"yes": True, "y": True, "true": True, "no": False, "n": False, "false": False}.get(str(v).strip().lower())


def _date(v):
    try:
        return dt.date.fromisoformat(str(v)[:10])
    except ValueError:
        return None


def _clean(field, v):
    if v in (None, "") or isinstance(v, (dict, list)):
        return None
    if field in NUMBERS:
        return _number(v)
    if field in YES_NO:
        return _bool(v)
    v = " ".join(str(v).split())
    if field == "naics":
        v = v[:-2] if v.endswith(".0") else v
        return v if re.fullmatch(r"\d{6}", v) else None
    if field == "state":
        return v.upper() if re.fullmatch(r"[A-Za-z]{2}", v) else None
    return re.sub(r"\b\d{2}-\d{7}\b|\b\d{3}-\d{2}-\d{4}\b", "[number removed]", v)[:1500]   # no FEIN or SSN goes to Jev


def from_hawksoft(rec, today):
    ops = list(dict.fromkeys(str(x).strip() for x in _find(rec.get("Policies") or rec.get("policies"), "DescOfOperations")))
    facts = {"client_number": _get(rec, "ClientNumber"), "naics": _get(rec, "Details.NAICS"),
             "state": _get(rec, "Details.PhysicalAddress.State"), "described_operations": "; ".join(ops) or None}
    known = {"claims_5yr": 0, "largest_loss": 0, "open_claims": False}
    for c in _get(rec, "Claims") or []:
        if _get(c, "Deleted") is True:
            continue
        when = _date(_get(c, "LossDate"))
        if when is None or (today - when).days <= 5 * 365 + 2:      # an undated claim counts
            known["claims_5yr"] += 1
            paid = (_number(_get(c, "AmountPaid")) or 0) + (_number(_get(c, "ReserveAmount")) or 0)
            known["largest_loss"] = max(known["largest_loss"], _number(_get(c, "LossAmount")) or 0, paid)
        if "open" in str(_get(c, "ClaimStatus") or "").lower():
            known["open_claims"] = True
    return facts, known


def from_map(system, ams, rec):
    fmap = ams.get("field_map") or {}
    if not fmap or not str(ams.get("map_confirmed_by") or "").strip():
        raise LookupError(f"{SYSTEMS[system]} needs a field_map and map_confirmed_by. Fields to map: " + ", ".join(MAPPABLE))
    unknown = sorted(set(fmap) - set(MAPPABLE))
    if unknown:
        raise LookupError("field_map has names this tool does not use: " + ", ".join(unknown))
    return {k: _get(rec, str(p)) for k, p in fmap.items()}, None


def _years(start, today):
    d = _date(start)
    if d and d <= today:
        return today.year - d.year - ((today.month, today.day) < (d.month, d.day))
    if re.fullmatch(r"(19|20)\d\d", str(start or "").strip()):
        return max(0, today.year - int(start) - 1)                  # year only: count the lower number
    return None


def build(inputs, today):
    ams, csr, runs = (_load(inputs.get(k) or {}) for k in ("ams", "csr_facts", "loss_runs"))
    system, rec = ams.get("system"), _load(ams.get("record") or {})
    if system not in SYSTEMS:
        raise LookupError("system must be one of " + ", ".join(SYSTEMS))
    if not rec:
        raise LookupError("the client record is empty")
    got, known = from_hawksoft(rec, today) if system == "hawksoft" else from_map(system, ams, rec)
    if got.get("years_in_business") in (None, "") and got.get("business_start_date"):
        got["years_in_business"] = _years(got["business_start_date"], today)
    fixed = _clean("naics", csr.get("class_confirmed_by_ae"))
    risk, conflicts = {"ticket_id": inputs.get("ticket_id"), "line": inputs.get("line")}, []
    for f in FACTS:
        a, b = _clean(f, got.get(f)), _clean(f, csr.get(f))
        same = a == b or (isinstance(a, str) and isinstance(b, str) and a.lower() == b.lower())
        if f == "naics" and fixed:                                  # the AE's correction wins over the old record
            risk[f] = fixed
        elif f in ("described_operations", "business_class"):       # the CSR's current wording wins
            risk[f] = b or a
        elif a is not None and b is not None and not same:
            risk[f] = None
            conflicts.append(f"{f}: {SYSTEMS[system]} says {a}, the CSR says {b}")
        else:
            risk[f] = a if a is not None else b
    signed = bool(str(runs.get("confirmed_by") or "").strip())
    for f in ("claims_5yr", "largest_loss", "loss_ratio"):
        risk[f] = _number(runs.get(f)) if signed else None
    risk["open_claims"] = _bool(runs.get("open_claims")) if signed else None
    if known and signed:
        for f in ("claims_5yr", "largest_loss"):
            if risk[f] is not None and known[f] > risk[f]:
                conflicts.append(f"{f}: loss runs say {risk[f]}, HawkSoft shows {known[f]}; the higher number is used")
                risk[f] = known[f]
        if known["open_claims"] and risk["open_claims"] is not True:
            conflicts.append("open_claims: HawkSoft shows an open claim")
            risk["open_claims"] = True
    ops, name = risk.pop("described_operations"), risk.pop("business_class")
    if fixed:
        risk["class_confirmed_by_ae"] = fixed
        name = _clean("business_class", csr.get("business_class"))  # never pair a corrected code with the old class name
    code = f"NAICS {risk['naics']}" if risk["naics"] else None
    klass = f"{name} ({code})" if name and code and code not in name else name or code
    blank = [k for k, v in risk.items() if v is None or v == ""] + ([] if ops else ["described_operations"]) + ([] if klass else ["business_class"])
    report = {"system": system, "client_number": got.get("client_number"), "still_needed": blank, "conflicts": conflicts,
              "loss_runs_confirmed": signed}
    return risk, ops or "not provided", klass or "not provided", report


# ---- added for CSR Desk 2.0 ----
DESK, KEY = "CSR 3 New Business", "csr3_result"
MIXED_USE_FACTS = ("commercial_sqft", "residential_units", "commercial_occupancy", "construction", "year_built", "sprinklered")
EMPTY = {"risk": {}, "described_operations": "not provided", "business_class": "not provided", "intake_report": {},
         "carriers": [], "declinations": [], "acord_forms": [], "ae_choice": {}}


def work(t, today):
    if t.get("type") not in ("QUOTE", "MIXED_USE"):
        return None
    if t.get("ams"):
        risk, ops, klass, report = build(t, today)
    else:
        risk = {**(t.get("risk") or {}), "ticket_id": t.get("ticket_id"), "line": t.get("line")}
        runs = t.get("loss_runs") or {}                                    # one source for loss facts; unsigned means unknown
        signed = bool(str(runs.get("confirmed_by") or "").strip())
        risk.update({f: runs.get(f) if signed else None for f in ("claims_5yr", "largest_loss", "loss_ratio", "open_claims")})
        ops, klass = _clean("described_operations", t.get("described_operations")), _clean("business_class", t.get("business_class"))
        code = f"NAICS {risk['naics']}" if risk.get("naics") else None      # Jev always sees the code the carriers are matched on
        klass = f"{klass} ({code})" if klass and code and code not in klass else klass or code
        gone = [k for k in ("naics", "state", "annual_revenue") if risk.get(k) in (None, "")]
        gone += [k for k, v in (("described_operations", ops), ("business_class", klass)) if not v]
        ops, klass, report = ops or "not provided", klass or "not provided", {"system": None, "client_number": None, "still_needed": gone, "conflicts": []}
    prop = t.get("property") if isinstance(t.get("property"), dict) else {}
    mixed = t["type"] == "MIXED_USE" or (bool(prop.get("residential_units")) and bool(prop.get("commercial_sqft") or prop.get("commercial_occupancy")))
    needs, flags = [x.replace("_", " ") for x in report["still_needed"]], ["sources disagree on " + c for c in report["conflicts"]]
    if mixed:
        risk["mixed_use"] = True
        needs += [f"mixed-use fact: {f.replace('_', ' ')}" for f in MIXED_USE_FACTS if prop.get(f) in (None, "")]
    if risk.get("state") and t.get("risk_state") and risk["state"] != t["risk_state"]:
        flags.append(f"the ticket says {t['risk_state']} but the client record says {risk['state']}")
    res = {"status": "escalate" if flags else "needs_info" if needs else "done", "did": ["intake"] + (["mixed_use"] if mixed else []),
           "summary": "intake complete" if not needs else f"{len(needs)} item(s) still needed", "needs": needs, "flags": flags, "halts": [], "drafts": []}
    res["_vars"] = {"risk": risk, "described_operations": ops, "business_class": klass, "intake_report": report,
                    **{k: t.get(k) or EMPTY[k] for k in ("carriers", "declinations", "acord_forms", "ae_choice")}}
    return res


# ---- broker desk ----
KEY = "quote_intake"
_work = work


def work(t, today):
    res = _work(t, today)
    if res:
        res["needs"] = [n for n in res["needs"] if not n.startswith("mixed-use fact")]      # the Mixed Use agent asks for these
        res["status"] = "escalate" if res["flags"] else "needs_info" if res["needs"] else "done"
        res["summary"] = "intake complete" if not res["needs"] else f"{len(res['needs'])} item(s) still needed"
        res["ask_client"] = [n for n in res["needs"] if n in ("described operations", "annual revenue", "years in business")] if t.get("source") == "email" else []
    return res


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
