"""CSR Desk 2.0: the whole graph run in order, with a stand-in for Jev. Four desks, Underwriting, then the AE."""
import copy, datetime as dt, itertools, json, sys
from pathlib import Path
PH = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(PH / "tools"), str(PH / "desk2")]
import ae_desk as AE, build, csr1_documents as C1, csr2_renewals as C2, csr3_new_business as C3, csr4_client_service as C4, underwriting as U
T = dt.date(2026, 12, 22)
for m in (AE, C1, C2, C3, C4, U):
    m._today = lambda: T
n = 0
def ok(c, m=""):
    global n
    n += 1
    assert c, m
def graph(inputs, jev=("matches", .9), order=(0, 1, 2, 3)):
    s = copy.deepcopy(inputs)
    for i in order:
        s.update((C1, C2, C3, C4)[i].main(s, {})["capture_variables"])
    s["ops_check"] = {"choice": jev[0], "confidence": jev[1]} if s.get("described_operations") != "not provided" else {"choice": "unclear", "confidence": .97}
    s.update(U.main(s, {})["capture_variables"])
    s.update(AE.main(s, {})["capture_variables"])
    json.dumps(s)
    return s["ae_packet"]
def S(name): return json.loads((PH / "samples" / f"desk2-{name}.json").read_text(encoding="utf-8"))
def ed(t, **k): t = copy.deepcopy(t); t["ticket"].update(k); return t
coi, quote, renew, pcheck, claim, serv, info = (S(x) for x in ("coi", "quote", "renewal", "policy-check", "claim", "service", "status"))

# every ticket starts at its own desk and ends with the AE, whatever order the desks run in
for t, desk in ((coi, 1), (renew, 2), (pcheck, 2), (quote, 3), (claim, 4), (serv, 4), (info, 4)):
    ps = [graph(t, order=o) for o in itertools.permutations(range(4))]
    ok(all(p == ps[0] for p in ps)); p = ps[0]
    ok(p["started_at"].startswith(f"CSR {desk}"), p); ok(p["ticket_status"] == ("information_only" if t is info else "awaiting_ae"), p); ok(p["nothing_sent"])
# COI
p = graph(coi); ok(p["drafts_awaiting_approval"][0]["form"] == "ACORD 25" and p["license_basis"] == "11:17A-1.4(b)13")
x = copy.deepcopy(coi); x["ticket"]["request"]["requirements"]["limits"] = {"GL.each_occurrence": 9e6}; p = graph(x); ok(not p["drafts_awaiting_approval"] and any("CSR 1" in f for f in p["to_do"]))
x = copy.deepcopy(coi); del x["ticket"]["account"]; ok(graph(x)["ticket_status"] == "halted")
# quote: low risk, Jev, limits, forms, wholesale
p = graph(quote); ok(p["underwriting"]["rule"] == "U-1" and p["underwriting"]["suggested_route"] == "RETAIL" and not p["still_needed"], p)
for j in (("differs", 1.), ("matches", .79), ("unclear", .9)):
    p = graph(quote, j); ok(p["underwriting"]["rule"] == "U-9" and p["underwriting"]["suggested_route"] is None and not p["underwriting"]["retail_carriers"])
ok(graph(quote, ("matches", .8))["underwriting"]["rule"] == "U-1")
def runs(**k): t = copy.deepcopy(quote); t["ticket"]["loss_runs"].update(k); return t
for line, amt, flagged in (("GL", 9999, 0), ("GL", 10000, 1), ("AUTO", 999, 0), ("AUTO", 1000, 1)):
    t = runs(largest_loss=amt); t["ticket"]["line"] = line; t["ticket"]["ams"]["record"]["Claims"] = []; p = graph(t); ok(any("loss runs show" in x for x in p["to_do"]) == bool(flagged)); ok(("Underwriting: a loss of" in str(p["to_do"])) == bool(flagged), (line, amt, p["to_do"]))
ok(any("fresh loss runs" in x for x in graph(runs(valued_as_of="2026-09-22"))["still_needed"])); ok(not graph(runs(valued_as_of="2026-09-23"))["still_needed"])
p = graph(runs(confirmed_by="")); ok(p["underwriting"]["risk_level"] == "HIGHER")
p = graph(ed(quote, acord_forms=[])); ok(sum("ACORD" in x for x in p["still_needed"]) == 2)
p = graph(ed(quote, carriers=quote["ticket"]["carriers"][1:])); ok(p["underwriting"]["suggested_route"] == "WHOLESALE")
p = graph(ed(quote, type="MIXED_USE")); ok(sum("mixed-use fact" in x for x in p["still_needed"]) == 6 and "mixed_use" in p["specialists_done"])
p = graph(ed(quote, risk_state="PA")); ok(p["rule"] == "L-1" and any("PA" in x for x in p["to_do"]))
LIC = dict(license_state="NJ", lines=["Property", "Casualty"], license_expires="2027-12-31")
pick = dict(route="RETAIL", carrier="Sample Retail A")
ok(graph(ed(quote, ae_choice=pick))["ticket_status"] == "halted"); ok(graph(ed(quote, ae_choice=pick, ae=LIC))["underwriting"]["rule"] == "U-4")
fix = {**quote["ticket"]["csr_facts"], "class_confirmed_by_ae": "561730"}
ok(graph(ed(quote, csr_facts=fix), ("differs", 1.))["ticket_status"] == "halted"); ok(graph(ed(quote, csr_facts=fix, ae=LIC), ("differs", 1.))["underwriting"]["rule"] == "U-2")
for sysname, name in (("applied_epic", "Applied Epic"), ("ams360", "AMS360")):
    t = copy.deepcopy(quote); t["ticket"]["ams"] = dict(system=sysname, map_confirmed_by="s", field_map={"naics": "N", "state": "S", "described_operations": "O", "client_number": "C"}, record=dict(N="561730", S="NJ", O="Lawn mowing", C="9"))
    p = graph(t); ok(p["agency_system_note"]["system"] == name and p["agency_system_note"]["sent"] is False and p["underwriting"]["rule"] == "U-1")
t = copy.deepcopy(quote); del t["ticket"]["ams"]; t["ticket"].update(risk=dict(naics="561730", state="NJ", annual_revenue=1850000, years_in_business=9, nonrenewed_or_cancelled=False, coverage_lapse=False, mixed_use=False), described_operations="Lawn mowing", business_class="Landscaping")
ok(graph(t)["underwriting"]["rule"] == "U-1"); t["ticket"]["loss_runs"] = {}; ok(graph(t)["underwriting"]["risk_level"] == "HIGHER")
# renewal ladder
for days, flag, note in ((-1, 1, 0), (15, 1, 1), (16, 0, 1), (45, 0, 1), (46, 0, 0)):
    p = graph(ed(renew, expiration=(T + dt.timedelta(days=days)).isoformat())); ok(any("EXPIRED" in x or "not renewed" in x for x in p["to_do"]) == bool(flag), (days, p)); ok(bool(p["drafts_awaiting_approval"]) == bool(note), days)
ok(any("remarket" in x for x in graph(ed(renew, renewal_rate_change_pct=10))["to_do"])); ok(not any("remarket" in x for x in graph(ed(renew, renewal_rate_change_pct=9.9))["to_do"]))
# policy check
base = copy.deepcopy(pcheck); base["ticket"]["issued"] = copy.deepcopy(base["ticket"]["proposal"]); ok(not any("CSR 2" in x for x in graph(base)["to_do"]))
for f, v in (("carrier", "Other"), ("premium", 99999), ("exclusions", ["New Exclusion"]), ("forms", []), ("limits", {})):
    x = copy.deepcopy(base); x["ticket"]["issued"][f] = v; ok(any("CSR 2" in y for y in graph(x)["to_do"]), f)
# claims
def cl(**k): return graph(ed(claim, **k))
quiet = dict(injury=False, estimated_loss=9999, date_of_loss="2026-12-20")
ok(not cl(**quiet)["urgent"] and not any("CSR 4" in x for x in cl(**quiet)["to_do"]))
for k in (dict(estimated_loss=10000), dict(estimated_loss=None), dict(injury=None), dict(injury=True)): ok(cl(**{**quiet, **k})["urgent"], k)
ok("late notice" in str(cl(**{**quiet, "date_of_loss": "2026-11-01"})["to_do"])); p = cl(**{**quiet, "date_of_loss": "2020-01-01"}); ok(not p["drafts_awaiting_approval"] and "do not tell the client" in str(p["to_do"])); ok(cl(date_of_loss="2027-01-01")["ticket_status"] == "halted")
# service, and the licence line
ok(C4.vin_ok("1M8GDM9AXKP042788") and not C4.vin_ok("1M8GDM9AXKP042789") and not C4.vin_ok(None))
for k in ("POLICY_QUESTION", "NAME_CHANGE"): ok(any("CSR 4" in x for x in graph(ed(serv, change_type=k))["to_do"]))
ok(len(graph(ed(serv, change_type="ADD_DRIVER", driver={}))["still_needed"]) == 4); ok(graph(ed(serv, change_type="??"))["ticket_status"] == "halted")
ok("information_reply" in graph(info)); ok(graph(ed(info, client_message="Am I covered for snow removal?"))["ticket_status"] == "awaiting_ae"); ok(graph(ed(info, reply="Your limit is $1,000,000"))["ticket_status"] == "awaiting_ae"); p = graph(ed(info, action="BIND")); ok(p["handler"] == "AE" and p["ticket_status"] in ("awaiting_ae", "halted") and not p["drafts_awaiting_approval"])
# the way back
def back(t, dec, j=("matches", .9), **k):
    t = copy.deepcopy(t); t.update(trigger_type="ae_decision", ae_decision=dict(ticket_id=t["ticket"]["ticket_id"], decision=dec, ae=LIC, **k)); return graph(t, j)
code = graph(quote)["approval_code"]; p = back(quote, "APPROVE", approval_code=code); ok(p["ticket_status"] == "approved_pending_identity_check" and p["identity_verified"] is False, p)
ok(back(quote, "APPROVE", ("matches", .85), approval_code=code)["ticket_status"].startswith("approved"), "a small change in Jev's score must not void it")
ok(back(quote, "APPROVE", approval_code="x")["rule"] == "APPROVAL_VOID"); ok(back(quote, "APPROVE")["rule"] == "APPROVAL_VOID"); ok(back(runs(largest_loss=2101), "APPROVE", approval_code=code)["rule"] == "APPROVAL_VOID")
ok(back(quote, "APPROVE", ("differs", 1.), approval_code=code)["ticket_status"] == "halted")
q2 = ed(quote, acord_forms=[]); ok(back(q2, "APPROVE", approval_code=graph(q2)["approval_code"])["rule"] == "NOT_READY")
ok(back(coi, "APPROVE", approval_code=graph(coi)["approval_code"])["ticket_status"].startswith("approved"))
p = back(coi, "REVISE", target="coi_acord", revisions={}); ok(p["revisions"] == {"coi_acord": 1} and p["redone_by"] == "CSR 1 Documents" and p["ticket_status"] == "awaiting_ae")
ok(back(coi, "REVISE", target="coi_acord", revisions={"coi_acord": 2})["ticket_status"] == "awaiting_ae"); ok(back(coi, "REVISE", target="coi_acord", revisions={"coi_acord": 3})["rule"] == "STOP_LIMITER"); ok(back(coi, "REVISE", target="coi_acord", revisions={"a": 3, "b": 3})["rule"] == "STOP_LIMITER"); ok(back(coi, "REVISE", target="coi_acord")["rule"] == "STOP_LIMITER")
ok(back(coi, "REVISE", target="claims", revisions={})["rule"] == "INVALID_DECISION"); ok(back(coi, "REJECT")["ticket_status"] == "closed_rejected"); ok(back(coi, "ESCALATE")["ticket_status"] == "escalated_to_principal")
t = copy.deepcopy(coi); t.update(trigger_type="ae_decision", ae_decision=dict(ticket_id="other", decision="REJECT", ae=LIC)); ok(graph(t)["ticket_status"] == "halted")
for bad in (dict(license_state="NY"), dict(license_expires="2026-01-01"), dict(lines=["Casualty"])):
    t = copy.deepcopy(coi); t.update(trigger_type="ae_decision", ae_decision=dict(ticket_id=coi["ticket"]["ticket_id"], decision="REJECT", ae={**LIC, **bad})); ok(graph(t)["rule"] == "NOT_LICENSED")
# fail closed
for bad in ({}, {"ticket": None}, {"ticket": "{"}, {"ticket": []}, {"ticket": {}}, {"ticket": {"type": "COI"}}, {"ticket": {"type": "??", "ticket_id": "1"}}, {**coi, "trigger_type": "x"}, {**coi, "trigger_type": "ae_decision"}):
    p = graph(bad); ok(p["ticket_status"] == "halted" and not p.get("drafts_awaiting_approval"), bad)
s = copy.deepcopy(coi); ok(AE.main(s, {})["output"]["ticket_status"] == "halted", "no desk answered"); s["csr1_result"] = {"status": "done", "ticket_id": "other", "ticket_type": "COI"}; ok(AE.main(s, {})["output"]["ticket_status"] == "halted")
s = copy.deepcopy(quote); s.update(C3.main(s, {})["capture_variables"]); ok("Underwriting did not answer" in str(AE.main(s, {})["output"]))
ok(graph({"ticket": json.dumps(coi["ticket"])}) == graph(coi))
for name in build.PARTS: ok((PH / "tools" / f"{name}.py").read_text(encoding="utf-8") == build.bundle(name), f"{name} is out of date: run phinite/desk2/build.py")
print("desk 2.0 checks", n)
