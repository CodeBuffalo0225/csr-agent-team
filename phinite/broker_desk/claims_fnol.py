"""
claims_fnol: first notice of loss draft and urgency. Child agent of CSR 4.
Built by phinite/broker_desk/build.py from tools/csr4_client_service.py plus the part below. Edit those, not this file.
$10,000 or more, an unknown amount, or any possible injury is urgent. It never says covered or not covered.
No model, database or network. Nothing is filed.
"""
# base: csr4_client_service
KEY = "claims_fnol"


def work(t, today):
    return claim(t, today) if t.get("type") == "CLAIM" else None
