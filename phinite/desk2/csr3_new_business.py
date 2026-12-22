"""
CSR 3 New Business: intake and mixed-use facts. Prepares the facts for Jev and the Underwriting tool that follow it.
Built by phinite/desk2/build.py from tools/ams_intake.py plus the part below. Edit those, not this file.
Works on QUOTE and MIXED_USE tickets. Any other ticket: "not_mine", and Jev is given nothing to judge.
No model, database or network. Nothing is submitted.
"""
# base: ams_intake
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
