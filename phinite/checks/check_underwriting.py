"""Underwriting: limits, Jev gate, retail/wholesale, ACORD forms; carrier fit against the repo engine."""
import sys,copy,random,datetime as dt
from pathlib import Path
PH = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(PH / "tools"), str(PH.parent / "engine")]
import underwriting as U
from csrdesk import market
D=dt.date(2026,12,22); U._today=lambda: D; n=0
def ok(c,m=""):
    global n; n+=1; assert c,m
R=dict(ticket_id="UW-1",state="NJ",line="GL",naics="561730",annual_revenue=1850000,years_in_business=9,claims_5yr=1,largest_loss=2100,loss_ratio=.2,open_claims=False,nonrenewed_or_cancelled=False,coverage_lapse=False,mixed_use=False)
def C(name,**k): return dict(dict(carrier=name,kind="carrier",admitted=True,appointed=True,line="GL",states=["NJ"],naics_prefixes=["5617"],min_revenue=None,max_revenue=None,am_best="A",observed="2026-10-01",confirmed_by="T",preferred_rank=None),**k)
CS=[C("Sample Alpha",am_best="A++"),C("Sample Beta",preferred_rank=1),C("Sample Gamma",preferred_rank=2,naics_prefixes=["238"]),C("Sample Wholesale",kind="wholesaler",admitted=False)]
dec=lambda c,**k:dict(dict(carrier=c,authorized_in_state=True,line="GL",outcome="declined",in_writing=True,date="2026-12-01"),**k)
FM=[dict(form=x,complete=True,signed_by_applicant=True) for x in("ACORD 125","acord 126")]
J=dict(choice="matches",confidence=.93)
f=lambda r=None,cs=CS,d=(),ch=None,fm=FM,j=J:U.decide({**R,**(r or {})},cs,list(d),ch or {},D,fm,j)
x=f(); ok(x["status"]=="ready_for_ae_signoff" and [c["carrier"] for c in x["retail_carriers"]]==["Sample Beta","Sample Alpha"],x); print(x)
for k,v in dict(years_in_business=2,claims_5yr=3,largest_loss=10000,loss_ratio=.6,open_claims=True,nonrenewed_or_cancelled=True,coverage_lapse=True,mixed_use=True).items():
    ok(f({k:v})["rule"]=="U-2",k); ok(f({k:None})["rule"]=="U-2",k)
ok(f({"largest_loss":9999})["rule"]=="U-1");
AF=[dict(form=x,complete=True,signed_by_applicant=True) for x in U.ACORD_BY_LINE["AUTO"]]; AC=[C("Sample Beta",line="AUTO")]
ok(f({"line":"AUTO","largest_loss":999},cs=AC,fm=AF)["rule"]=="U-1"); z=f({"line":"AUTO","largest_loss":1000},cs=AC,fm=AF); ok(z["rule"]=="U-2" and z["risk_reasons"]==["a loss of $1,000 or more"],z)
ok(f({"loss_ratio":True})["rule"]=="U-2")
none=[CS[2],CS[3]]; y=f(cs=none); ok(y["rule"]=="U-3" and y["suggested_route"]=="WHOLESALE" and y["surplus_lines"]["still_needed"]==3)
W=dict(route="WHOLESALE",wholesaler="Sample Wholesale",paper="surplus"); three=[dec("X"),dec("Y"),dec("Z")]
ok(f(cs=none,ch=W)["status"]=="halted"); ok(f(cs=none,d=three,ch=W)["status"]=="ready_for_ae_signoff"); ok(f(cs=none,ch={**W,"paper":"admitted"})["status"]=="ready_for_ae_signoff")
for b in (dec("x "),dec("Z",outcome="no_response"),dec("Z",authorized_in_state=False),dec("Z",line="AUTO"),dec("Z",in_writing=False),dec("Z",date="2027-01-01"),dec("")): ok(f(cs=none,d=three[:2]+[b],ch=W)["status"]=="halted",b)
ok(f({"exportable_or_exempt_confirmed_by_ae":True},cs=none,ch=W)["status"]=="ready_for_ae_signoff")
ok(f(ch=dict(route="RETAIL",carrier="Sample Gamma"))["status"]=="halted"); ok(f(ch=dict(route="RETAIL",carrier="Sample Beta"))["status"]=="ready_for_ae_signoff")
ok("Sample Beta" not in [c["carrier"] for c in f(d=[dec("sample beta")])["retail_carriers"]])
ok(f({"state":"PA"})["status"]=="halted"); ok(f(cs=[])["rule"]=="U-3"); ok(f({"mixed_use":True},cs=none)["rule"]=="U-3")
for i in ({},None,{"risk":"{"},{"risk":R,"carriers":[1]}): ok(U.main(i,{})["output"]["status"]=="halted",i)
ok(f(j=dict(choice="matches",confidence=.8))["rule"]=="U-1")
for j in (None,{},dict(choice="matches",confidence=.79),dict(choice="matches",confidence=.9,needs_review=True),dict(choice="matches",confidence=.9,needs_review="true"),dict(choice="differs",confidence=.99),dict(choice="unclear",confidence=.9),dict(choice="matches"),dict(choice="matches",confidence=True),dict(choice="matches",confidence=93),dict(confidence=.9)): v=f(j=j); ok(v["rule"]=="U-9" and v["suggested_route"] is None and not v["retail_carriers"] and not v["wholesalers"] and not v["ruled_out"],j)
for k,v in dict(years_in_business=1,open_claims=True,mixed_use=True).items(): ok(f({k:v},j=dict(choice="matches",confidence=1.0))["rule"]=="U-2","Jev cannot clear")
z=f(fm=[]); ok(z["rule"]=="U-7" and z["handler"]=="CSR 1 Documents" and z["missing_forms"]==["ACORD 125","ACORD 126"])
ok(f(fm=[FM[0],dict(FM[1],signed_by_applicant=False)])["rule"]=="U-7"); ok(f(fm=[FM[0],dict(FM[1],complete=False)])["rule"]=="U-7")
ok(f(cs=none,d=three,ch=W,fm=[])["rule"]=="U-7"); ok(f(cs=none,ch=W,fm=[])["status"]=="halted"); ok(f({"open_claims":True},fm=[])["rule"]=="U-2")
U.WHOLESALE_ONLY_NAICS=("5617",); ok(f()["rule"]=="U-8" and f()["suggested_route"]=="WHOLESALE"); U.WHOLESALE_ONLY_NAICS=()
base=dict(risk=R,carriers=CS,acord_forms=FM); m=lambda **k:U.main({**base,**k},{})["output"]["rule"]
ok(m(ops_check=J)=="U-1"); ok(m(ops_check='{"choice":"matches","confidence":0.9}')=="U-1"); ok(m(**{"ops_check.choice":"matches","ops_check.confidence":.9})=="U-1"); ok(m(ops_check=J,needs_review=True)=="U-9"); ok(m()=="U-9"); ok(m(ops_check="{")=="U-0")
rnd=random.Random(3); bad=0
for i in range(5000):
    c=C("K",states=rnd.choice([["NJ"],["*"],["PA"],["NY","NJ"]]),naics_prefixes=rnd.choice([["5617"],["*"],["238"],[]]),min_revenue=rnd.choice([None,1000,2000000]),max_revenue=rnd.choice([None,1000000,5000000]),am_best=rnd.choice(["A","A-","B++","",None]),observed=rnd.choice(["2026-10-01","2025-12-22","2025-12-21"]),confirmed_by=rnd.choice(["T","T","T",""]),appointed=rnd.random()<.9)
    rev=rnd.choice([1850000,500,None])
    row={k:("|".join(v) if isinstance(v,list) else "" if v is None else str(v)) for k,v in c.items()}; row["appetite_url"]="https://example.com/x"
    ap={"K":{"admitted":"Y","kind":"carrier"}} if c["appointed"] else {}
    k,_=market.filter_markets([row],"GL","NJ","561730",rev,"2026-12-22",ap)
    bad+=bool(k)!=bool(U.carrier_fit({**R,"annual_revenue":rev},[c],{},D)[0])
print("checks",n,"| repo comparison mismatches",bad,"of 5000")
assert not bad
D9=dict(choice="differs",confidence=1.0); n0=n
ok(f({"class_confirmed_by_ae":"561730"},j=D9)["rule"]=="U-2"); ok(f({"class_confirmed_by_ae":"561730"},j=D9)["suggested_route"]=="RETAIL")
ok(f({"class_confirmed_by_ae":"238160"},j=D9)["rule"]=="U-9","stale confirmation"); ok(f({"class_confirmed_by_ae":True},j=D9)["rule"]=="U-9")
ok(f(j=D9,ch=dict(route="RETAIL",carrier="Sample Beta"))["rule"]=="U-9"); ok(f({"class_confirmed_by_ae":"561730"},j=D9,ch=dict(route="RETAIL",carrier="Sample Beta"))["rule"]=="U-4")
U.WHOLESALE_ONLY_NAICS=("5617",); ok(f(j=D9)["rule"]=="U-9"); U.WHOLESALE_ONLY_NAICS=()
print("class-gate checks",n-n0,"total",n)
