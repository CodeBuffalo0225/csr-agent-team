"""
client_service: policy change requests and status questions. Child agent of CSR 4.
Built by phinite/broker_desk/build.py from tools/csr4_client_service.py plus the part below. Edit those, not this file.
Coverage questions always go to the AE. No model, database or network. Nothing is changed or sent.
"""
# base: csr4_client_service
KEY = "client_service"


def work(t, today):
    if t.get("type") != "SERVICE":
        return None
    res = service(t, today)
    res["ask_client"] = list(res["needs"])
    return res
