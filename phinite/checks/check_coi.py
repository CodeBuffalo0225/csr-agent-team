"""COI_Check against the repo engine: four sample tickets and 5,000 random ones."""
import sys,json,copy,datetime as dt,random,itertools
from pathlib import Path
PH = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(PH / "tools"), str(PH.parent / "engine")]
import coi_check as C
from csrdesk import acord,decpages,exclusions,pii,schemas
from csrdesk.desk import Ctx
base=json.loads((PH / "samples/coi-test-1.json").read_text()); day="2026-12-21"
C._today=lambda: dt.date(2026,12,21)
def engine(t):
    try: schemas.check_ticket(t)
    except Exception: return "INVALID",None
    ctx=Ctx(ticket=pii.masked_ticket(t),state={},as_of=day,budget=None,config={"profile":None},fetch=None,note=None)
    for k,f in (("CSR9:dec_review",decpages.run),("CSR10:exclusions",exclusions.run)): ctx.state[k]=f(ctx)
    r=acord.coi(ctx); return r["findings"]["gate"],r["findings"].get("acord25")
M={"dec_page_unreviewed":"dec_page_missing"}
print("== four tests")
for n in range(1,5):
    t=json.loads((PH / f"samples/coi-test-{n}.json").read_text()); p=C.main({"trigger_type":"ticket","ticket":t},{})["output"]
    print(n,p["ticket_status"],p["gate"],p["escalations"],len(p["drafts_awaiting_approval"]),"| engine:",engine(t)[0])
    assert "12-3456789" not in json.dumps(p)
t1=C.main(base,{})["output"]; assert C.main({"ticket":json.dumps(base)},{})["output"]==t1
print(json.dumps(t1,indent=1))
print("== your two failed Phinite payloads")
x=copy.deepcopy(base); del x["account"]["prior_policies"][0]["dec_page"]; x["account"]["prior_policies"][0]["policy_number"]="[POLICY_NUMBER]"; print(C.main(x,{})["output"]["halts"])
x=copy.deepcopy(base); del x["account"]["prior_policies"]; print(C.main(x,{})["output"]["halts"])
print(C.main({},{})["output"]["ticket_status"],C.main(None,{})["output"]["ticket_status"],C.main({"ticket":"{bad"},{})["output"]["gate"])
print("== random comparison")
rnd=random.Random(7); from collections import Counter; c=Counter(); diffs=[]
E=["Blanket additional insured where required by written contract","Blanket waiver of subrogation","Primary and noncontributory","CG 20 10 Additional Insured","CG 24 04 Waiver","CG 20 11 Managers"]
auto=dict(copy.deepcopy(base["account"]["prior_policies"][0]),line="AUTO",policy_number="A-1",carrier="Example Casualty")
auto["dec_page"]=dict(auto["dec_page"],limits={"combined_single_limit":1000000})
for i in range(5000):
    t=copy.deepcopy(base); pols=[t["account"]["prior_policies"][0],copy.deepcopy(auto)]; t["account"]["prior_policies"]=pols
    for p in pols:
        p["effective"],p["expiration"]=rnd.choice([("2026-07-01","2027-07-01")]*5+[("2025-12-21","2026-12-21"),("2026-12-21","2027-12-21"),("2027-01-01","2028-01-01")])
        p["dec_page"]["endorsements"]=rnd.sample(E,rnd.randint(0,5)); p["dec_page"]["forms"]=rnd.sample(["CG 00 01","CG 00 02 Claims-Made","CG 20 33"],1)
        p["dec_page"]["exclusions"]=rnd.sample(["Residential construction exclusion","Total Pollution"],rnd.randint(0,2))
        if rnd.random()<.05: p["dec_page"]=None
    r=t["request"]; r["lines"]=rnd.choice([["GL"],["GL"],["AUTO"],["GL","AUTO"],["PROPERTY"]]); r["project_type"]=rnd.choice(["commercial","residential"])
    r["description"]=rnd.choice(["Lawn work at 100 Example Plaza"]*5+["Holder is additional insured"])
    r["requirements"]={"limits":rnd.choice([{}, {"GL.each_occurrence":1000000},{"GL.each_occurrence":1000001},{"AUTO.combined_single_limit":500000},{"GL.nope":1}]),**{f:rnd.random()<.3 for f in C.FLAGS}}
    g,ac=engine(t); p=C.check(t,dt.date(2026,12,21)); c[p["gate"]]+=1
    ok=M.get(g,g)==p["gate"] or (g=="INVALID" and not p["drafts_awaiting_approval"])
    if ok and ac:
        d=p["drafts_awaiting_approval"][0]
        for a,b in zip(ac["coverages"],d["coverages"]):
            for k in ("line","policy_number","limits","claims_made","effective","expiration","insurer"): ok&=a[k]==b[k]
            # tool marks Y only when requested; must never say Y where engine says N
            for k in("addl_insd","subr_wvd"): ok&=not(b[k]=="Y" and a[k]=="N")
    if not ok: diffs.append((g,p["gate"],t["request"]))
print(dict(c),"mismatches",len(diffs),diffs[:3])
assert not diffs
