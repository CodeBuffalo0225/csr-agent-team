"""
policy_check: the issued policy against the proposal, line by line. Child agent of CSR 2.
Built by phinite/broker_desk/build.py from tools/csr2_renewals.py plus the part below. Edit those, not this file.
Any difference that hurts the client goes to the AE before the policy goes out. No model, database or network.
"""
import datetime as dt
import json
import re

DESK, KEY = "CSR 2 Renewals", "csr2_result"
LADDER = ((120, "order loss runs and pull the expiring dec page"), (90, "review exclusions and decide on remarketing"),
          (60, "submissions out if remarketing"), (45, "client renewal notice"), (30, "AE presents the renewal proposal"),
          (15, "unbound renewal goes to the AE"))
NOTICE_DAYS, ESCALATE_DAYS = 45, 15
REMARKET_RATE_CHANGE_PCT, REMARKET_LOSS_RATIO = 10.0, 0.60


def _today():
    try:
        from zoneinfo import ZoneInfo
        return dt.datetime.now(ZoneInfo("America/New_York")).date()
    except Exception:
        return (dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=5)).date()


def _num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _money(n):
    return f"${n:,.0f}"


def _norm(x):
    return re.sub(r"\s+", " ", str(x).replace("-", " ")).strip().lower()


def _contains(listed, wanted):
    w = _norm(wanted)
    m = re.match(r"^([a-z]{2} \d{2} \d{2})", w)
    return any((m.group(1) if m else w) in _norm(x) for x in listed)


def _halt(why):
    return {"status": "halted", "did": [], "summary": why, "needs": [], "flags": [], "halts": [why], "drafts": []}


def renewal(t, today):
    gone = [f for f in ("policy_number", "line", "carrier", "expiration") if not t.get(f)]
    if gone:
        return _halt("renewal facts missing: " + ", ".join(gone))
    left = (dt.date.fromisoformat(str(t["expiration"])[:10]) - today).days
    flags, needs, drafts, name = [], [], [], f"{t['line']} policy {t['policy_number']}"
    if left < 0:
        flags.append(f"{name} EXPIRED {-left} day(s) ago")
    elif left <= ESCALATE_DAYS and t.get("renewal_on_file") is not True:
        flags.append(f"{name} is not renewed and has {left} day(s) left")
    why = []
    rate, ratio = t.get("renewal_rate_change_pct"), (t.get("loss_runs") or {}).get("loss_ratio")
    if _num(rate) and rate >= REMARKET_RATE_CHANGE_PCT:
        why.append(f"carrier indicated +{rate:g}%")
    if _num(ratio) and ratio >= REMARKET_LOSS_RATIO:
        why.append(f"loss ratio {ratio:.0%}")
    if t.get("nonrenewal_notice") is True:
        why.append("carrier sent a non-renewal notice")
    elif t.get("nonrenewal_notice") is None:
        needs.append("whether the carrier sent a non-renewal notice")
    if why:
        flags.append("reasons to remarket: " + "; ".join(why))
    if 0 <= left <= NOTICE_DAYS:
        drafts.append({"kind": "client email", "subject": "Your upcoming renewal",
                       "body": f"Your {name} with {t['carrier']} expires on {str(t['expiration'])[:10]}. To prepare your renewal, please send any "
                               "changes this year in revenue, payroll, employees, locations, vehicles, drivers or operations, and any claims."})
    due = [task for days, task in LADDER if left <= days]
    return {"status": "escalate" if flags else "needs_info" if needs else "done", "did": ["renewals"],
            "summary": f"{left} days to expiration", "tasks_due": due if left >= 0 else [], "needs": needs, "flags": flags, "halts": [], "drafts": drafts}


def policy_check(t):
    p, i = t.get("proposal"), t.get("issued")
    if not isinstance(p, dict) or not isinstance(i, dict) or not p or not i:
        return _halt("policy check needs both the proposal and the issued policy")
    high, low = [], []
    for f in ("line", "carrier", "effective", "expiration"):
        if not p.get(f) or not i.get(f):
            high.append(f"{f} is missing on the {'proposal' if not p.get(f) else 'issued policy'}")
        elif p[f] != i[f]:
            high.append(f"{f} differs: proposed {p[f]}, issued {i[f]}")
    if not p.get("limits"):
        high.append("the proposal lists no limits to compare")
    for kind, worse_if_higher in (("limits", False), ("deductibles", True)):
        for k, want in (p.get(kind) or {}).items():
            have = (i.get(kind) or {}).get(k)
            if not _num(want) or not _num(have):
                high.append(f"{k} is proposed but not readable on the issued policy")
            elif have != want:
                (high if (have > want) == worse_if_higher else low).append(f"{k} issued at {_money(have)}, proposed {_money(want)}")
    listed = (i.get("forms") or []) + (i.get("endorsements") or [])
    high += [f"proposed {f} is not on the issued policy" for f in (p.get("forms") or []) + (p.get("endorsements") or []) if not _contains(listed, f)]
    if not isinstance(i.get("exclusions"), list):
        high.append("the issued policy's exclusions were not transcribed")
    high += [f"issued policy carries {x}, which the proposal did not show" for x in i.get("exclusions") or [] if not _contains(p.get("exclusions") or [], x)]
    a, b = p.get("premium"), i.get("premium")
    if not _num(a) or not _num(b):
        high.append("premium is missing on one side")
    elif a != b:
        (high if b > a else low).append(f"premium issued at {_money(b)}, proposed {_money(a)}")
    return {"status": "escalate" if high else "done", "did": ["policy_check", "exclusions"], "summary": f"{len(high)} serious and {len(low)} minor difference(s)",
            "needs": [], "flags": high, "minor": low, "halts": [], "drafts": []}


def work(t, today):
    return renewal(t, today) if t.get("type") == "RENEWAL" else policy_check(t) if t.get("type") == "POLICY_CHECK" else None


# ---- broker desk ----
KEY = "policy_check"


import copy
FORM = re.compile(r"\b([A-Z]{2} (?:\d{2}|DS) \d{2})\b")
ROUTINE = {"IL 00 17", "IL 00 21", "IL 02 08", "IL 00 03", "CG DS 01"}       # common policy forms: listed for the AE, not counted as serious
COMPARED = {"line", "carrier", "effective", "expiration", "limits", "deductibles", "forms", "endorsements", "exclusions", "premium", "named_insured", "insured_name", "policy_number"}


def _plain(v):
    return " ".join(re.findall(r"[a-z0-9]+", str(v or "").lower()))


def _iso(v):
    m = re.fullmatch(r"(\d{1,2})/(\d{1,2})/(\d{4})", str(v or "").strip())
    return f"{m.group(3)}-{int(m.group(1)):02d}-{int(m.group(2)):02d}" if m else v


def _texts(x, *kinds):
    return [str(v) for k in kinds for v in x.get(k) or []]


def other_way(p, i):
    """What the base check cannot see: extra items on the policy, the same form with other wording, and any other field that differs."""
    high, low = [], []
    a, b = (x.get("named_insured") or x.get("insured_name") for x in (p, i))
    if _plain(a) != _plain(b):
        high.append(f"named insured differs: proposed {a or 'not shown'}, on the policy {b or 'not shown'}")
    for kind, label in (("limits", "limit"), ("deductibles", "deductible")):
        high += [f"issued policy has a {label} the proposal did not show: {k.replace('_', ' ')} {_money(v) if _num(v) else v}" for k, v in (i.get(kind) or {}).items() if k not in (p.get(kind) or {})]
    shown, have = _texts(p, "forms", "endorsements", "exclusions"), _texts(i, "forms", "endorsements", "exclusions")
    want, got, seen = {_plain(x) for x in shown}, {_plain(x) for x in have}, set()
    by_form = {}
    for x in shown:
        if FORM.search(x):
            by_form.setdefault(FORM.search(x).group(1), []).append(x)
    for x in dict.fromkeys(have):
        f = FORM.search(x)
        f = f.group(1) if f else None
        if _plain(x) in want:
            continue
        if f in by_form:
            seen.add(f)
            (low if all(_plain(y) == _plain(f) for y in by_form[f]) else high).append(f"wording or edition differs: proposed {'; '.join(by_form[f])}, on the policy {x}")
        else:
            (low if f in ROUTINE else high).append(f"issued policy carries {x}, which the proposal did not show")
    for x in dict.fromkeys(_texts(p, "forms", "endorsements")):
        f = FORM.search(x)
        if _plain(x) not in got and not (f and f.group(1) in seen):
            high.append(f"proposed {x} is not on the issued policy")
    low += [f"proposed exclusion not on the policy: {x}" for x in _texts(p, "exclusions") if _plain(x) not in got]
    for k in sorted((set(p) | set(i)) - COMPARED):
        if p.get(k) != i.get(k):
            high.append(f"{k.replace('_', ' ')} differs: proposed {p.get(k, 'not shown')}, on the policy {i.get(k, 'not shown')}")
    return high, low


def work(t, today):
    if t.get("type") != "POLICY_CHECK":
        return None
    t = copy.deepcopy(t)
    p, i = t.get("proposal"), t.get("issued")
    if isinstance(p, dict) and isinstance(i, dict):
        for x in (p, i):
            x.update({k: _iso(x[k]) for k in ("effective", "expiration") if k in x})
        if p.get("carrier") and _plain(p["carrier"]) == _plain(i.get("carrier")):
            i["carrier"] = p["carrier"]
    r = policy_check(t)
    if r.get("status") == "halted" or r.get("halts"):
        return r
    high, low = other_way(p, i)
    r["flags"] = list(dict.fromkeys(r["flags"] + high))
    r["for_ae_review"] = [f"Also different: {x}" for x in (r.get("minor") or []) + low]
    r.update(status="escalate" if r["flags"] else "done", summary=f"{len(r['flags'])} serious and {len(r['for_ae_review'])} minor difference(s)")
    return r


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
