"""
ams_note: drafts the note and the follow-up task that go back on the client's file in Applied Epic, AMS360 or HawkSoft.
It only drafts. sent is always False: sending needs the agency's own credentials and a switch the agency turns on.
Holds no FEIN, contact details or carrier promise. The same result always gets the same ref_id, so a repeat can be spotted.
"""
import datetime as dt
import json
import uuid

SYSTEMS = {"hawksoft": ("HawkSoft", "log note + task"), "applied_epic": ("Applied Epic", "activity"),
           "ams360": ("AMS360", "activity + suspense")}


def _load(v):
    v = json.loads(v) if isinstance(v, str) else v
    return v if isinstance(v, dict) else {}


def _now():
    return dt.datetime.now(dt.timezone.utc)


def _next_workday(d):
    d += dt.timedelta(days=1)
    while d.weekday() > 4:
        d += dt.timedelta(days=1)
    return d


def build(res, rep, now):
    tid, system = res.get("ticket_id") or "no ticket number", rep.get("system")
    label, kind = SYSTEMS.get(system, ("no agency system", "note"))
    lines = [f"Underwriting {tid}: {str(res.get('status') or 'halted').replace('_', ' ')}", f"Next: {res.get('handler') or 'AE'}",
             f"Why: {res.get('reason') or 'no underwriting result'} ({res.get('rule') or 'none'})"]
    for title, items in (("Risk flags", res.get("risk_reasons")), ("Forms still needed", res.get("missing_forms")),
                         ("Facts still needed", rep.get("still_needed")), ("Sources disagree", rep.get("conflicts")),
                         ("Retail carriers that fit", [c.get("carrier") for c in res.get("retail_carriers") or []])):
        if items:
            lines.append(f"{title}: " + "; ".join(str(x) for x in items))
    if rep.get("error"):
        lines.append("Intake problem: " + str(rep["error"]))
    lines.append("Nothing was submitted to a carrier.")
    text = "\n".join(lines)
    ref = str(uuid.uuid5(uuid.NAMESPACE_URL, f"{system}|{rep.get('client_number')}|{text}"))
    role = "CSR" if str(res.get("handler") or "").startswith("CSR") else "Producer"
    task = {"Title": f"Underwriting {tid}", "Description": lines[2], "DueDate": _next_workday(now.date()).isoformat(), "AssignedToRole": role}
    note = {"system": label, "record_type": kind, "client_number": rep.get("client_number"), "ref_id": ref, "text": text, "task": task, "sent": False}
    if system == "hawksoft":            # field names from HawkSoft's Partner API v3 page; Channel is set at connection time
        note["hawksoft_body"] = {"Note": text, "RefId": ref, "TS": now.isoformat(timespec="seconds"), "Task": task}
    return note


def main(inputs, env_variables):
    try:
        note = build(_load(inputs.get("underwriting_result")), _load(inputs.get("intake_report")), _now())
    except Exception as e:
        note = {"text": f"The note could not be drafted ({type(e).__name__}). Check the underwriting result.", "sent": False}
    cap = {"ams_note": note}
    return {"output": note, "capture_variables": cap, "captured_variables": cap}
