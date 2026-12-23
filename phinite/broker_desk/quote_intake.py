"""
quote_intake: collects the quote facts and lists what is missing. Child agent of CSR 3.
Built by phinite/broker_desk/build.py from tools/csr3_new_business.py plus the part below. Edit those, not this file.
Reads a HawkSoft, Applied Epic or AMS360 record, or plain facts. Hands clean facts to Jev and Underwriting.
No model, database or network. Nothing is submitted.
"""
# base: csr3_new_business
KEY = "quote_intake"
_work = work


def work(t, today):
    res = _work(t, today)
    if res:
        res["needs"] = [n for n in res["needs"] if not n.startswith("mixed-use fact")]      # the Mixed Use agent asks for these
        res["status"] = "escalate" if res["flags"] else "needs_info" if res["needs"] else "done"
        res["summary"] = "intake complete" if not res["needs"] else f"{len(res['needs'])} item(s) still needed"
        res["ask_client"] = [n for n in res["needs"] if n in ("described operations", "annual revenue", "years in business")] if t.get("source") == "email" else []
    return res
