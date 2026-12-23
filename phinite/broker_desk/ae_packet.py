"""
ae_packet: the endpoint. One packet for the licensed Account Executive on every ticket, and the way back.
Built by phinite/broker_desk/build.py from tools/ae_desk.py plus the parts below. Edit those, not this file.

It trusts the tools, not the agents:
  IF a child agent that had to run left no result, or answered for another ticket -> STOPPED
  IF an agent's note has a number or a word the tools did not produce, or talks about coverage -> the note is thrown out
  IF the next step needs a P&C license, or anything is urgent, flagged or unknown -> the AE
  ELSE -> information only (status, documents, scheduling)
APPROVE counts only for this exact work. 3 send-backs per child agent, 6 per ticket, then it stops.
It is not a login. No model, database or network. Nothing is sent.
"""
# base: ae_desk
# parts: _lanes
RULES_VERSION = "broker-desk 1.1 (2026-12-22)"
NOTE_GLUE = set("""a an the this that these those it its of on in at to for from by with and or is are was were be been has have had as there their than which who what
 check checks checked tool result results found finds shows showed show showing lists listed list listing reads says states detail details item items
 person account executive ae review reviewed look needs need needed required missing unknown unclear please confirm verify should ticket request requested client certificate
 policy proposal carrier draft drafted ready flag flags flagged issue issues difference differences serious minor match matches compared between while also both one two""".split())
ASSERTS = re.compile(r"(?i)\b(is|are|was|be|not|fully|n't) covered\b|coverage (applies|exists|is in place)|\b(recommend\w*|advise\w*|guarantee\w*|you should|will approve|approved|bound|issued)\b")


def _figures(s):
    return {re.sub(r"[,$]|\.0+$", "", x) for x in re.findall(r"\d[\d,]*(?:\.\d+)?", s)}


def check_note(note, facts):
    """An agent's note reaches the AE only if every number in it came from the ticket or a tool."""
    note = " ".join(str(note or "").split())
    if not note:
        return None, None
    made_up = sorted(_figures(note) - _figures(facts))
    if made_up:
        return None, "it had figures the tools did not produce: " + ", ".join(made_up[:4])
    if ASSERTS.search(note):
        return None, "it made a coverage or approval statement"
    if re.search(r"(?i)\bpolic(y|ies)\b", note) and not re.search(r"(?i)exclu|differ|limit|premium|deductib|effective|expir|form|missing|need", note):
        return None, "it talked about what is on the policy without saying it is an exclusion"
    known = set(re.findall(r"[a-z]+", facts.lower()))
    other = sorted({w for w in re.findall(r"[a-z]+", note.lower()) if len(w) > 1} - known - NOTE_GLUE)
    if other:
        return None, "it used words the tools did not: " + ", ".join(other[:4])
    return note[:400], None


_base_license = _license_problem


def _license_problem(ae, today):
    if not isinstance(ae, dict):
        return "AE license details are missing"
    if _base_license(ae, today):
        return _base_license(ae, today)
    if not str(ae.get("name") or "").strip() or not str(ae.get("license_number") or "").strip():
        return "AE name or license number is missing"
    if str(ae.get("license_status") or "").strip().lower() not in ("active", "a"):
        return "AE license is not shown as active"
    return None


def packet(inputs, t, today):
    r = route(t, today)
    halts, flags, needs, ask, drafts, review, did, found, notes, withheld = [], [], [], [], [], [], [], {}, {}, {}
    if r["ticket_status"] == "halted":
        halts.append(r["reason"])
    if inputs.get("trigger_type") not in (None, "", "ticket", "ae_decision"):
        halts.append("unknown trigger")
    for child in plan_for(t):
        d = inputs.get(f"{child}_result")
        d = _obj(d) if d else {}
        if not d or d.get("status") in (None, "not_mine"):
            halts.append(f"a required check did not run: {child.replace('_', ' ')}")
            continue
        if d.get("ticket_id") != t.get("ticket_id") or d.get("ticket_type") != t.get("type"):
            halts.append(f"the {child.replace('_', ' ')} result belongs to a different ticket")
            continue
        did.append(child)
        found[child] = {"status": d["status"], "summary": d.get("summary")}
        halts += d.get("halts") or []
        flags += d.get("flags") or []
        needs += d.get("needs") or []
        ask += d.get("ask_client") or []
        review += [str(x) for x in d.get("for_ae_review") or []]
        drafts += d.get("drafts") or []
        good, bad = check_note(inputs.get(f"{child}_note"), json.dumps(d, default=str))
        if good:
            notes[child] = good
        if bad:
            withheld[child] = bad
    uw = _uw(inputs, t)
    if t.get("type") in ("QUOTE", "MIXED_USE"):
        if uw.get("ticket_id") != t.get("ticket_id"):
            halts.append("the underwriting check did not run")
            uw = {}
        elif uw.get("status") == "halted":
            halts.append("Underwriting: " + str(uw.get("reason")))
        else:
            did.append("underwriting")
            flags += uw.get("risk_reasons") or []
            needs += [f"{f}, complete and signed" for f in uw.get("missing_forms") or []]
    gate = _ae_facts(t)
    if gate:
        d = inputs.get("ae_decision")
        problem = _license_problem(t.get("ae") or (d if isinstance(d, dict) else {}).get("ae") or {}, today)
        if problem:
            halts.append(f"{', '.join(gate)} is an AE decision, but {problem}")
    if t.get("possible_claim"):
        flags.insert(0, "the email mentions an accident, injury or damage: this may be a claim")
    past = t.get("loss_runs") if t.get("type") == "RENEWAL" and isinstance(t.get("loss_runs"), dict) else {}
    if past.get("open_claims"):
        flags.append("the loss runs show an open claim")
    if (past.get("claims_5yr") or 0) > 2:
        flags.append(f"{past['claims_5yr']:g} claims in 5 years")
    if t.get("unreadable"):
        flags.append("could not read, please check: " + ", ".join(str(x).replace("_", " ") for x in t["unreadable"]))
    status_only = r["handler"] == "INFO" and not (flags or halts or needs or ask or drafts)
    if t.get("source") == "email" and not status_only:
        needs.append("a person to check the facts read from the email, then send the ticket again")
        if t.get("dropped_facts"):
            flags.append("left out because they were not in the email: " + ", ".join(x.replace("_", " ") for x in t["dropped_facts"]))
    halts, flags, needs, ask = (list(dict.fromkeys(map(str, x))) for x in (halts, flags, needs, ask))
    if halts:
        drafts, status, handler, why = [], "halted", "AE", halts[0]
    elif not status_only:
        status, handler, why = "awaiting_ae", "AE", r["reason"] if r["handler"] == "AE" else flags[0]
    else:
        status, handler, why = "information_only", r.get("desk"), r["reason"]
    urgent = bool(r.get("urgent") or t.get("possible_claim"))
    todo = [f"STOPPED: {x}" for x in halts]
    if urgent and not halts:
        todo.append("URGENT: " + str(r.get("urgent_reason") or "possible claim"))
    todo += [f"Review: {x}" for x in flags]
    if uw and not halts:
        todo.append(f"Underwriting ({uw.get('rule')}): {uw.get('reason')}")
    todo += [f"Still needed: {x}" for x in needs] + [f"Approve or send back: {d.get('kind') or d.get('form') or 'draft'}" for d in drafts]
    if status == "awaiting_ae" and not todo:
        todo.append("Licensed step: " + str(r.get("reason")))
    out = {"ticket_id": t.get("ticket_id"), "ticket_type": t.get("type"), "desk": r.get("desk"), "ticket_status": status, "handler": handler, "urgent": urgent, "why": why,
           "rule": r.get("rule"), "license_basis": r.get("basis"), "to_do": todo, "checks": found, "agent_notes": notes, "notes_thrown_out": withheld,
           "drafts_awaiting_approval": drafts, "for_ae_review": review, "still_needed": needs, "specialists_done": did,
           "records": "not saved: no database is connected", "nothing_sent": True}
    if uw:
        out["underwriting"] = {k: uw.get(k) for k in ("risk_level", "rule", "status", "suggested_route", "route", "retail_carriers", "ruled_out", "wholesalers", "surplus_lines", "missing_forms", "reason")}
    if status == "information_only":
        out["information_reply"] = f"We have your request, reference {t.get('ticket_id')}. Your service team will follow up."
    if status != "information_only":                        # whatever a word list misses, the AE still reads
        words = prose(t)
        email = str(inputs.get("masked_email") or "")
        if t.get("source") == "email" and email:
            words = {"the client's email": email}
        if words:
            out["in_their_own_words"] = {k.replace("_", " "): v[:4000] + (" [cut: open the original]" if len(v) > 4000 else "") for k, v in words.items()}
    if ask and status != "halted":
        out["client_request_draft"] = {"subject": f"What we need for your request {t.get('ticket_id')}", "sent": False,
                                       "body": "Thank you for writing. To move your request forward, please send us:\n" + "\n".join(f"- {x}" for x in ask)}
    if t.get("source") == "email":
        out["ticket_read_from_email"] = {k: v for k, v in t.items() if k != "client_message"}
    if status != "halted":
        out["approval_code"] = _hash(t, drafts, uw)
    rep = inputs.get("intake_report")
    rep = _obj(rep) if rep and uw else {}
    if rep.get("system") in SYSTEMS:
        text = "\n".join([f"{t.get('type')} {t.get('ticket_id')}: {status.replace('_', ' ')}"] + todo + ["Nothing was sent or submitted."])
        out["agency_system_note"] = {"system": SYSTEMS[rep["system"]], "client_number": rep.get("client_number"), "text": text, "sent": False,
                                     "ref_id": str(uuid.uuid5(uuid.NAMESPACE_URL, f"{rep['system']}|{rep.get('client_number')}|{text}"))}
    return out


def finish(out, inputs, today):
    """The plain-English brief and the audit record. Added last, so neither can change a decision."""
    email = str(inputs.get("masked_email") or "")
    if email and out.get("ticket_status") == "halted":           # nobody has read this email, so treat it as urgent
        out.update(urgent=True)
        out.setdefault("in_their_own_words", {"the client's email": email[:4000]})
    gate = inputs.get("front_gate")
    unopened = out.get("rule") == "TOOL_ERROR" or isinstance(gate, dict) and gate.get("ticket_status") == "halted"
    if unopened and "in_their_own_words" not in out:
        try:
            words = prose(_obj(inputs.get("ticket") or {}))
        except Exception:
            words = {"ticket as sent": str(inputs.get("ticket"))[:4000]}
        if words:                                               # the desk could not work on it, so a person reads it now
            out.update(urgent=True, in_their_own_words={k.replace("_", " "): v[:4000] for k, v in words.items()})
    jev = inputs.get("ops_check")
    jev = jev if isinstance(jev, dict) else {}
    status = str(out.get("ticket_status")).replace("_", " ").upper()
    lines = [f"{'URGENT - ' if out.get('urgent') else ''}{status} - {out.get('ticket_type') or 'ticket'} {out.get('ticket_id') or ''}".strip(), f"Why: {out.get('why')}"]
    lines += [f"{n}. {x}" for n, x in enumerate(out.get("to_do") or [], 1)] + [f'{k}: "{v[:600]}{"... (more in the packet)" if len(v) > 600 else ""}"' for k, v in (out.get("in_their_own_words") or {}).items()] + ["Nothing has been sent, issued or bound."]
    out["ae_brief"] = "\n".join(lines)
    d = inputs.get("ae_decision")
    record = {"rules_version": RULES_VERSION, "checked_on": today.isoformat(), "ticket_id": out.get("ticket_id"), "trigger": inputs.get("trigger_type") or "ticket",
              "desk": out.get("desk"), "rule": out.get("rule"), "license_basis": out.get("license_basis"), "status": out.get("ticket_status"),
              "checks_run": out.get("specialists_done") or [], "notes_thrown_out": out.get("notes_thrown_out") or {},
              "ai_class_check": {k: jev.get(k) for k in ("choice", "confidence")} if jev and "underwriting" in (out.get("specialists_done") or []) else None,
              "ai_used_for": "routing, short notes, reading emails, class check", "decided_by": "code rules, then a licensed person",
              "ae_decision": d.get("decision") if isinstance(d, dict) else None,
              "ae_name": (d.get("ae") or {}).get("name") if isinstance(d, dict) and isinstance(d.get("ae"), dict) else None, "approval_code": out.get("approval_code")}
    record["record_hash"] = hashlib.sha256(json.dumps(record, sort_keys=True, default=str).encode()).hexdigest()
    out["audit_record"] = record
    return out


def main(inputs, env_variables):
    t, today = {}, _today()
    try:
        t = _obj(inputs.get("ticket") or {})
        gate = inputs.get("front_gate")
        gate = gate if isinstance(gate, dict) else {}
        if gate.get("ticket_status") == "halted":
            out = {**_stop(gate.get("rule") or "HALTED", str(gate.get("reason") or "the ticket could not be opened")), "ticket_id": t.get("ticket_id"), "ticket_type": t.get("type"), "nothing_sent": True}
        elif not t:
            why = (inputs.get("front_gate") or {}).get("reason") if isinstance(inputs.get("front_gate"), dict) else None
            out = {**_stop("NO_TICKET", why or "the email was not read into a ticket; a person needs to read it"), "nothing_sent": True}
        elif (inputs.get("trigger_type") or "ticket") == "ticket":
            out = packet(inputs, t, today)
        elif inputs.get("trigger_type") == "ae_decision":
            out = answer(inputs, t, _obj(inputs.get("ae_decision")), today)
        else:
            out = {**_stop("UNKNOWN_TRIGGER", "trigger_type is not ticket or ae_decision"), "ticket_id": t.get("ticket_id"), "nothing_sent": True}
    except Exception as e:                          # fail closed: an error always goes to a person
        out = {**_stop("TOOL_ERROR", f"could not build the AE packet ({type(e).__name__})"), "ticket_id": t.get("ticket_id") if isinstance(t, dict) else None, "nothing_sent": True}
    out = finish(out, inputs, today)
    cap = {"ae_packet": out, "ae_brief": out["ae_brief"], "ticket_status": out["ticket_status"], "handler": out["handler"]}
    return {"output": out, "capture_variables": cap, "captured_variables": cap}
