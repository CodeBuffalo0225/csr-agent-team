"""
CSR 1 Documents: certificates (ACORD 25), loss runs and dec pages.
Built by phinite/desk2/build.py from tools/coi_check.py plus the part below. Edit those, not this file.
Works on COI tickets, and checks the loss runs on quotes and renewals. Any other ticket: "not_mine".
No model, database or network. Nothing is issued or sent.
"""
# base: coi_check
DESK, KEY = "CSR 1 Documents", "csr1_result"
LOSS_RUN_MAX_AGE_DAYS = 90
LARGE_LOSS_USD, LARGE_LOSS_USD_BY_LINE = 10_000, {"AUTO": 1_000}


def _loss_runs(t, today):
    r, needs, flags = t.get("loss_runs"), [], []
    if not isinstance(r, dict) or not r:
        return ["currently valued loss runs"], [], "no loss runs on the ticket"
    if not str(r.get("confirmed_by") or "").strip():
        needs.append("the name of the CSR who read the loss runs")
    try:
        age = (today - _date(r.get("valued_as_of"))).days
        if age > LOSS_RUN_MAX_AGE_DAYS or age < 0:
            needs.append(f"fresh loss runs: these were valued {age} days ago" if age >= 0 else "loss runs with a valid valuation date")
    except ValueError:
        needs.append("the valuation date of the loss runs")
    big, limit = r.get("largest_loss"), LARGE_LOSS_USD_BY_LINE.get(t.get("line"), LARGE_LOSS_USD)
    if not _is_number(big):
        needs.append("the largest loss on the loss runs")
    elif big >= limit:
        flags.append(f"loss runs show a loss of {_money(big)}; {t.get('line')} losses of {_money(limit)} or more go to the AE")
    return needs, flags, "loss runs read"


def work(t, today):
    if t.get("type") == "COI":
        p = check(t, today)
        done = ["coi_acord"] + (["dec_pages", "exclusions"] if p["gate"] not in ("invalid_ticket", "dec_page_missing", "no_policy_in_force") else [])
        return {"status": "halted" if p["halts"] else "escalate" if p["escalations"] else "done", "did": done,
                "summary": f"certificate check: {p['gate'].replace('_', ' ')}", "needs": [], "flags": p["escalations"],
                "halts": p["halts"], "drafts": p["drafts_awaiting_approval"], "for_ae_review": p.get("exclusions_for_ae", [])}
    if t.get("type") in ("QUOTE", "MIXED_USE", "RENEWAL"):
        needs, flags, text = _loss_runs(t, today)
        return {"status": "escalate" if flags else "needs_info" if needs else "done", "did": ["loss_runs"], "summary": text,
                "needs": needs, "flags": flags, "halts": [], "drafts": []}
    return None
