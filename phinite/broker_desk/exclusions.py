"""
exclusions: which exclusions on the policy matter for this work. Child agent of CSR 1.
Built by phinite/broker_desk/build.py from tools/coi_check.py plus the part below; the table is copied from engine/csrdesk/exclusions.py.
Every hit is a review prompt for the AE, never a coverage decision. No model, database or network.
"""
# base: coi_check
KEY = "exclusions"
# (operation, exclusion, words that show it on the dec page, why it matters)
BY_OPERATION = (
    (r"landscap|lawn|tree|snow", "pesticide / herbicide application (pollution)",
     ("CG 21 49", "total pollution", "pesticide", "herbicide"),
     "chemical application is a pollution exposure; a total pollution exclusion removes it"),
    (r"landscap|lawn|snow", "snow and ice removal",
     ("snow", "ice removal"), "many landscaping forms exclude or sublimit snow plowing; slip-and-fall is the frequent claim"),
    (r"tree", "tree trimming / removal height limitation",
     ("height", "tree trimming", "tree removal"), "height and tree-felling limitations are common on landscaper programs"),
    (r"contract|construct|roof|plumb|electric|hvac|carpent|paint|landscap|masonry|concrete",
     "work performed by subcontractors", ("CG 22 94", "CG 22 95", "subcontractor"),
     "removes the subcontractor exception to the your-work exclusion"),
    (r"contract|construct|roof|plumb|electric|hvac|carpent|paint",
     "residential construction / tract housing", ("residential", "tract housing", "habitational"),
     "residential exclusions are carrier-specific and void coverage for home work"),
    (r"contract|construct|roof|masonry|concrete", "action over / injury to employees of contractors",
     ("action over", "injury to employee", "contractor's employee"), "removes coverage for third-party-over actions in NY/NJ"),
    (r"roof", "roofing height / hot work", ("height", "hot work", "torch"), "height limitations and torch-down exclusions"),
    (r"contract|construct|engineer|design|architect", "contractors professional liability",
     ("CG 22 79", "professional"), "design or specification work is excluded; may need a professional policy"),
    (r"contract|construct|landscap|plumb|electric|hvac", "designated operations / classification limitation",
     ("CG 21 44", "designated", "classification limitation"), "coverage only for the listed operations; any other work is uncovered"),
    (r"restaurant|bar|tavern|pub|nightclub|brew|liquor|catering", "assault and battery",
     ("assault", "battery"), "the most common bar/restaurant exclusion; often needs a separate sublimit"),
    (r"restaurant|bar|tavern|pub|nightclub|brew|liquor|catering", "liquor liability",
     ("liquor",), "the GL liquor exclusion applies when the insured is in the business of serving alcohol"),
    (r"daycare|child|school|camp|youth|church|nonprofit", "abuse and molestation",
     ("abuse", "molestation"), "often excluded outright; a separate coverage part is needed"),
    (r".*", "access or disclosure of confidential or personal data", ("CG 21 06", "data", "confidential"),
     "GL generally does not respond to a data breach; cyber is a separate line"),
    (r".*", "communicable disease", ("CG 21 32", "communicable disease"), "common on GL since 2020; matters for food, care and events"),
)


def work(t, today):
    if t.get("type") != "COI":
        return None
    a, r = t.get("account") or {}, t.get("request") or {}
    ops = f"{a.get('description_of_operations') or ''} {r.get('description') or ''} {a.get('insured_name') or ''}".lower()
    pols = [p for p in (_in_force(a.get("prior_policies") or [], l, today) for l in r.get("lines") or []) if p and p.get("dec_page")]
    if not pols:
        return {"status": "halted", "summary": "no dec page to read exclusions from", "needs": [], "flags": [], "halts": ["account.prior_policies is missing, or has no dec page in force"], "drafts": []}
    listed = [re.sub(r"\s+", " ", str(x)).lower() for p in pols for k in ("exclusions", "forms", "endorsements") for x in p["dec_page"].get(k) or []]
    review = [f"the policy has an EXCLUSION for {name}: {why}" for pat, name, evidence, why in BY_OPERATION
              if pat != ".*" and re.search(pat, ops) and any(e.lower() in x for e in evidence for x in listed)]
    known = [str(x) for p in pols for x in p["dec_page"].get("exclusions") or []]
    return {"status": "done", "summary": f"{len(known)} exclusion(s) listed, {len(review)} touch this kind of work", "needs": [], "flags": [], "halts": [], "drafts": [],
            "for_ae_review": review + [f"listed: {x}" for x in known]}
