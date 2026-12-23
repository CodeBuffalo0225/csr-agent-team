"""
client_service: policy change requests and status questions. Child agent of CSR 4.
Built by phinite/broker_desk/build.py from tools/csr4_client_service.py plus the part below. Edit those, not this file.
Coverage questions always go to the AE. No model, database or network. Nothing is changed or sent.
"""
import datetime as dt
import json
import re

DESK, KEY = "CSR 4 Client Service", "csr4_result"
LATE_NOTICE_DAYS = 30
CLAIM_URGENT_USD = 10_000                 # and an unknown amount or unknown injury is urgent too
FNOL_FORM = {"PROPERTY": "ACORD 1 Property Loss Notice", "BOP": "ACORD 1 Property Loss Notice", "INLAND_MARINE": "ACORD 1 Property Loss Notice",
             "AUTO": "ACORD 2 Automobile Loss Notice", "GL": "ACORD 3 Liability Notice of Occurrence / Claim",
             "UMBRELLA": "ACORD 3 Liability Notice of Occurrence / Claim", "WC": "state First Report of Injury"}
CHANGES = ("ADD_DRIVER", "REMOVE_DRIVER", "ADD_VEHICLE", "REMOVE_VEHICLE", "ADD_LOCATION", "LIMIT_CHANGE")
ID_NUMBERS = re.compile(r"\b\d{3}-\d{2}-\d{4}\b|\b\d{2}-\d{7}\b|\b[A-Za-z]\d{7,}\b|\b\d{9,}\b")
STATUS_ONLY = ("ACKNOWLEDGE_RECEIPT", "TICKET_STATUS", "DOCUMENT_REQUEST", "SCHEDULE_AE_CALL", "SEND_BLANK_APPLICATION")


def _today():
    try:
        from zoneinfo import ZoneInfo
        return dt.datetime.now(ZoneInfo("America/New_York")).date()
    except Exception:
        return (dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=5)).date()


def _date(v):
    return dt.date.fromisoformat(str(v)[:10])


def _res(did, summary, needs=(), flags=(), halts=(), drafts=(), **more):
    return {"status": "halted" if halts else "escalate" if flags else "needs_info" if needs else "done", "did": did, "summary": summary,
            "needs": list(needs), "flags": list(flags), "halts": list(halts), "drafts": list(drafts), **more}


def _in_force(t, line, on):
    hits = [p for p in t.get("policies") or [] if p.get("line") == line and _date(p["effective"]) <= on < _date(p["expiration"])]
    return max(hits, key=lambda p: p["effective"]) if hits else None


def vin_ok(vin):
    vin = str(vin or "").strip().upper()
    if not re.fullmatch(r"[A-HJ-NPR-Z0-9]{17}", vin):
        return False
    val = {**{str(i): i for i in range(10)}, **dict(zip("ABCDEFGH", range(1, 9))), **dict(zip("JKLMN", range(1, 6))), "P": 7, "R": 9, **dict(zip("STUVWXYZ", range(2, 10)))}
    r = sum(val[c] * w for c, w in zip(vin, (8, 7, 6, 5, 4, 3, 2, 10, 0, 9, 8, 7, 6, 5, 4, 3, 2))) % 11
    return vin[8] == ("X" if r == 10 else str(r))


def claim(t, today):
    gone = [f for f in ("line", "date_of_loss", "description") if not t.get(f)]
    if gone:
        return _res(["claims"], "claim facts missing", halts=["claim facts missing: " + ", ".join(gone)])
    day = _date(t["date_of_loss"])
    if day > today:
        return _res(["claims"], "bad date", halts=[f"date of loss {day} is in the future"])
    flags, loss, lag = [], t.get("estimated_loss"), (today - day).days
    known = isinstance(loss, (int, float)) and not isinstance(loss, bool) and loss >= 0
    if t.get("injury") is not False:
        flags.append("injury reported" if t.get("injury") is True else "not known whether anyone was hurt")
    if not known:
        flags.append("no dollar estimate on the claim")
    elif loss >= CLAIM_URGENT_USD:
        flags.append(f"estimated loss ${loss:,.0f}; ${CLAIM_URGENT_USD:,} or more goes to the AE")
    if lag > LATE_NOTICE_DAYS:
        flags.append(f"reported {lag} days after the loss: possible late notice")
    pol = _in_force(t, t["line"], day)
    if pol is None:
        return _res(["claims"], "no policy found", flags=[f"no {t['line']} policy on the ticket was in force on {day}; do not tell the client anything about coverage"] + flags)
    form = FNOL_FORM.get(t["line"], "carrier loss notice")
    body = (f"{form}\nInsured: {t.get('insured_name') or 'not given'}\nPolicy: {pol.get('carrier')} {pol.get('policy_number')}\nDate of loss: {day}\n"
            f"Injury: {'yes' if t.get('injury') is True else 'no' if t.get('injury') is False else 'unknown'}\n"
            f"Estimated amount: {f'${loss:,.0f}' if known else 'unknown'}\nDescription: {ID_NUMBERS.sub('[MASKED]', str(t['description']))}")
    excl = pol.get("exclusions")
    return _res(["claims"] + (["dec_pages", "exclusions"] if isinstance(excl, list) else []), "first notice of loss drafted", flags=flags,
                drafts=[{"kind": "first notice of loss", "form": form, "to": pol.get("carrier"), "body": body}], for_ae_review=[f"{t['line']}: {x}" for x in excl or []])


def service(t, today):
    if t.get("action") in STATUS_ONLY:
        return _res(["client_desk"], "status or document request")
    kind = t.get("change_type")
    if kind == "POLICY_QUESTION":
        return _res(["client_desk"], "coverage question", flags=["coverage question: only the AE answers it"])
    if kind == "NAME_CHANGE":
        return _res(["client_desk"], "name change", flags=["name change: the AE confirms whether the legal entity changed, which means a new insured"])
    details = ID_NUMBERS.sub("[MASKED]", str(t.get("details") or "")).strip()
    if kind in ("ADDRESS_CHANGE", "BILLING"):
        return _res(["client_desk"], kind.lower().replace("_", " "), needs=[] if details else ["what the client wants changed"],
                    drafts=[{"kind": "client email", "subject": "We received your request", "body": f"We received your request: {details} We will confirm once the carrier processes it."}] if details else [])
    if kind not in CHANGES:
        return _res(["client_desk"], "unknown request", halts=[f"change type {kind!r} is not recognized"])
    needs = [] if details else ["what the client wants changed"]
    if kind == "ADD_DRIVER":
        d = t.get("driver") or {}
        needs += [label for f, label in (("dl_number", "the driver's license number"), ("dl_state", "the driver's license state"), ("dob", "the driver's date of birth")) if not d.get(f)]
        if d.get("mvr_consent") is not True:
            needs.append("the driver's signed consent for a motor vehicle report")
    if kind == "ADD_VEHICLE" and not vin_ok((t.get("vehicle") or {}).get("vin")):
        needs.append("a valid VIN: the one on the ticket is missing or fails its check digit")
    line = t.get("line") or ("AUTO" if "DRIVER" in kind or "VEHICLE" in kind else None)
    if line is None:
        needs.append("which policy the change applies to")
    if needs:
        return _res(["client_desk"], f"waiting on {len(needs)} item(s)", needs=needs)
    pol = _in_force(t, line, today)
    if pol is None:
        return _res(["client_desk"], "no policy found", flags=[f"no {line} policy on the ticket is in force to change"])
    return _res(["client_desk"], "change request drafted",
                drafts=[{"kind": "change request", "to": pol.get("carrier"), "body": f"Policy {pol.get('policy_number')}: {kind.replace('_', ' ').lower()}. {details}"}])


def work(t, today):
    return claim(t, today) if t.get("type") == "CLAIM" else service(t, today) if t.get("type") == "SERVICE" else None


# ---- broker desk ----
KEY = "client_service"


def work(t, today):
    if t.get("type") != "SERVICE":
        return None
    res = service(t, today)
    res["ask_client"] = list(res["needs"])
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
