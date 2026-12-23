"""
mixed_use: the six building facts a mixed-use risk needs. Child agent of CSR 3.
Built by phinite/broker_desk/build.py from tools/csr3_new_business.py plus the part below. Edit those, not this file.
Mixed use always goes to the AE. No model, database or network.
"""
# base: csr3_new_business
KEY, EMPTY = "mixed_use", {}


def work(t, today):
    p = t.get("property") if isinstance(t.get("property"), dict) else {}
    both = bool(p.get("residential_units")) and bool(p.get("commercial_sqft") or p.get("commercial_occupancy"))
    if t.get("type") != "MIXED_USE" and not (t.get("type") == "QUOTE" and both):
        return None
    needs = [f"mixed-use fact: {f.replace('_', ' ')}" for f in MIXED_USE_FACTS if p.get(f) in (None, "")]
    return {"status": "escalate", "summary": f"mixed use, {len(needs)} building fact(s) missing", "needs": needs, "flags": ["mixed-use building: the AE decides how to place it"], "halts": [], "drafts": []}
