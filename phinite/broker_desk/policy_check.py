"""
policy_check: the issued policy against the proposal, line by line. Child agent of CSR 2.
Built by phinite/broker_desk/build.py from tools/csr2_renewals.py plus the part below. Edit those, not this file.
Any difference that hurts the client goes to the AE before the policy goes out. No model, database or network.
"""
# base: csr2_renewals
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
