"""
loss_runs: reads loss runs, or drafts the request for them. Child agent of CSR 1, CSR 2 and CSR 3 (one rule set, three desks).
Built by phinite/broker_desk/build.py from tools/csr1_documents.py plus the part below. Edit those, not this file.
Losses of $10,000 or more (commercial auto $1,000) go to the AE. No model, database or network. Nothing is sent.
"""
# base: csr1_documents
KEY = "loss_runs"


def work(t, today):
    kind = t.get("type")
    if kind == "LOSS_RUNS":
        gone = [f for f in ("insured_name", "carrier", "policy_number") if not t.get(f)]
        if gone:
            return {"status": "halted", "summary": "facts missing", "needs": [], "flags": [], "halts": [f"{f} is missing" for f in gone], "drafts": []}
        needs = [] if t.get("signed_loa") is True else ["the client's signed letter allowing the carrier to release loss runs"]
        body = (f"Please send currently valued loss runs for {t['insured_name']}, policy {t['policy_number']}, covering the most recent 5 years. "
                "The insured's signed letter of authorization is attached.")
        return {"status": "needs_info" if needs else "done", "summary": "loss run request drafted" if not needs else "waiting on the signed letter", "needs": needs, "ask_client": needs,
                "flags": [], "halts": [], "drafts": [] if needs else [{"kind": "loss run request", "to": t["carrier"], "body": body}]}
    if kind not in ("QUOTE", "MIXED_USE", "RENEWAL"):
        return None
    needs, flags, text = _loss_runs(t, today)
    return {"status": "escalate" if flags else "needs_info" if needs else "done", "summary": text, "needs": needs, "flags": flags, "halts": [], "drafts": []}
