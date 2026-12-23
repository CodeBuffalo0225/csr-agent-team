

# ---- the four desks and what each ticket needs (shared by open_ticket and ae_packet) ----
DESKS = {
    "CSR 1 Documents": ("coi_acord", "dec_pages", "exclusions", "loss_runs"),
    "CSR 2 Renewals": ("renewal_review", "policy_check"),
    "CSR 3 New Business": ("quote_intake", "mixed_use", "underwriting"),
    "CSR 4 Client Service": ("client_service", "claims_fnol"),
}
DESK_OF = {s: d for d, group in DESKS.items() for s in group}
LEAD = {"QUOTE": "quote_intake", "MIXED_USE": "quote_intake", "RENEWAL": "renewal_review", "POLICY_CHECK": "policy_check", "COI": "coi_acord",
        "LOSS_RUNS": "loss_runs", "SERVICE": "client_service", "CLAIM": "claims_fnol"}
DEFAULT_ACTION["LOSS_RUNS"] = "REQUEST_LOSS_RUNS"
LICENSED["REQUEST_LOSS_RUNS"] = "agency policy"


# The only fields a ticket may carry and still finish without the AE. One extra field sends it to the AE.
INFO_FIELDS = {"ticket_id", "type", "risk_state", "action", "client_message", "source", "line", "insured_name", "client_requested", "confirmed_by"}


def plan_for(t):
    """The child agents whose tools must run on this ticket. A missing one stops the ticket at the AE."""
    kind = t.get("type")
    if kind in ("QUOTE", "MIXED_USE"):
        return ["quote_intake", "loss_runs"] + (["mixed_use"] if kind == "MIXED_USE" or _is_mixed_use(t) else [])
    return {"COI": ["dec_pages", "exclusions", "coi_acord"], "LOSS_RUNS": ["loss_runs"], "RENEWAL": ["renewal_review", "loss_runs"],
            "POLICY_CHECK": ["policy_check"], "SERVICE": ["client_service"], "CLAIM": ["claims_fnol"]}.get(kind, [])


def path_for(t, today):
    return plan_for(t) + [RECORDS]


_route, _base_unsafe = route, _unsafe_message
SIGN_OFF = re.compile(r"[\s,.!]*\b(?i:thanks|thank you|thx|best|regards|best regards|sincerely)\b[\s,.!]*(?:[A-Z][a-z]+(?: [A-Z][a-z]+)?)?[\s.]*$")


def _unsafe_message(msg):
    if isinstance(msg, str):
        if re.search(r"(?i)\b(attached|here) (is|are)\b|\benclosed\b", msg):      # someone has to open it and see what it is
            return True
        msg = re.sub(r"(?i)^\s*(hi|hello|hey|good (?:morning|afternoon)),\s+", r"\1. ", msg)
        end = SIGN_OFF.search(msg)
        if end and not COVERAGE_WORDS.search(end.group(0)):
            msg = msg[:end.start()]
    return _base_unsafe(msg)


# Fields the tools read as data. Text in any other field, at any depth, is shown to the AE as written.
DATA_FIELDS = set("""ticket_id type risk_state action source line lines insured_name confirmed_by carrier carriers policy_number expiration effective change_type date_of_loss trigger_type
 account request mailing_address street city state zip prior_policies policies dec_page limits deductibles forms endorsements exclusions premium renewal_rate_change_pct nonrenewal_notice status
 holder_name holder_address project_type requirements proposal issued loss_runs claims_5yr largest_loss loss_ratio open_claims valued_as_of acord_forms form complete signed_by_applicant
 csr_facts risk business_class annual_revenue years_in_business nonrenewed_or_cancelled coverage_lapse mixed_use property residential_units commercial_sqft commercial_occupancy construction year_built
 sprinklered vehicle vin driver dl_state dl_number dob mvr_consent ams ae ae_choice estimated_loss injury possible_claim unreadable dropped_facts message_cut renewal_on_file signed_loa kind admitted
 appointed states naics_prefixes am_best observed preferred_rank class_confirmed_by_ae naics remarket client_requested named_insured""".split())


def prose(t):
    """Everything a person wrote on the ticket, by field, at any depth. Unknown fields are shown, never dropped."""
    out = {}

    def walk(v, path, known):
        if isinstance(v, dict):
            for k, x in v.items():
                if str(k) != "ams":                              # the agency system's own record, read by quote_intake
                    walk(x, path + [str(k)], known and k in DATA_FIELDS)
        elif isinstance(v, list):
            for x in v:
                walk(x, path, known)
        elif not known and isinstance(v, str) and v.strip():
            key = "certificate description" if path == ["request", "description"] else " / ".join(path)
            out[key] = f"{out[key]}; {str(v).strip()}" if key in out else str(v).strip()

    walk(t, [], True)
    return out


def _odd_name(name):
    return bool(name) and (not isinstance(name, str) or len(name) > 80 or bool(re.search(r"(?i)[?!:;]|hurt|injur|\b(am|are|is|was|were)\b", name)) or bool(COVERAGE_WORDS.search(name)))


def route(t, today):
    if not re.fullmatch(r"#?[A-Za-z0-9._/-]{1,24}(?: #?[A-Za-z0-9._/-]{1,15})?", str(t.get("ticket_id") or "")):
        return _halt(None, "INVALID_TICKET", "ticket_id is missing or is not a plain reference number")
    if t.get("type") == "RENEWAL":
        try:
            dt.date.fromisoformat(str(t.get("expiration"))[:10])
        except ValueError:                       # the renewal tool reports the missing date; it is not a crash
            return _route({**t, "expiration": today.isoformat()}, today)
    r = _route(t, today)
    extra = sorted(k for k, v in t.items() if k not in INFO_FIELDS and v not in (None, "", [], {}, False))
    if r.get("handler") == "INFO" and (t["type"] != "SERVICE" or extra or _odd_name(t.get("insured_name"))):
        r.update(handler="AE", rule="L-8", basis="fail closed", ticket_status="awaiting_ae",
                 reason="only a plain status or document question can skip the AE" + (f"; this ticket also has {', '.join(extra)}" if extra else ""))
    if t["type"] == "CLAIM" and t.get("source") == "email" and not r.get("urgent"):
        why = "claim from an email; nobody has confirmed the injury or the amount"
        r.update(urgent=True, urgent_reason=why, handler="AE", rule="L-0", basis="agency policy", reason=why, ticket_status="awaiting_ae")
    return r
