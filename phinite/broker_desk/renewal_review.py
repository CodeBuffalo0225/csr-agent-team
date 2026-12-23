"""
renewal_review: days left, tasks due, and reasons to remarket. Child agent of CSR 2.
Built by phinite/broker_desk/build.py from tools/csr2_renewals.py plus the part below. Edit those, not this file.
Remarket at +10% rate, 60% loss ratio or a non-renewal notice. No model, database or network. Nothing is sent.
"""
# base: csr2_renewals
KEY = "renewal_review"


def work(t, today):
    return renewal(t, today) if t.get("type") == "RENEWAL" else None
