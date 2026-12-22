"""AMS_Intake and AMS_Note, alone and chained through Underwriting, for all three systems."""
import sys,json,datetime as dt,copy
from pathlib import Path
PH = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(PH / "tools"), str(PH.parent / "engine")]
import ams_intake as A, ams_note as N, underwriting as U
T=dt.date(2026,12,22);A._today=U._today=lambda: T;n=0
def ok(c,m=""):
    global n;n+=1;assert c,m
H={"clientNumber":1042,"details":{"companyName":"Sample Lawn LLC","feinNum":"12-3456789","NAICS":"561730","physicalAddress":{"state":"nj"}},"people":[],"contacts":[],"claims":[{"lossDate":"2024-03-02T00:00:00","lossAmount":2100,"claimStatus":"Closed","deleted":False}],"policies":[{"locations":[{"underwriting":{"descOfOperations":"Lawn mowing and planting. FEIN 12-3456789"}}]}]}
C=dict(business_class="Landscaping services",annual_revenue="$1,850,000",years_in_business=9,nonrenewed_or_cancelled="no",coverage_lapse=False,mixed_use=False)
L=dict(claims_5yr=1,largest_loss=2100,loss_ratio=.2,open_claims=False,confirmed_by="Sample CSR")
def g(rec=H,csr=None,runs=L,system="hawksoft",**k): 
    i=dict(ticket_id="UW-10",line="GL",ams=dict(system=system,record=rec,**k),csr_facts={**C,**(csr or {})},loss_runs=runs); return A.main(i,{})["output"]
x=g(); print(json.dumps(x,indent=1)); r=x["risk"]
ok(U.risk_level(r)==("LOW",[]) and r["naics"]=="561730" and r["state"]=="NJ" and r["annual_revenue"]==1850000); ok("12-3456789" not in json.dumps(x)); ok(x["business_class"]=="Landscaping services (NAICS 561730)" and not x["intake_report"]["still_needed"])
P=json.loads(json.dumps(H)); P={"ClientNumber":7,"Details":{"NAICS":"561730","PhysicalAddress":{"State":"NJ"}},"Claims":H["claims"],"Policies":[]}; ok(g(P)["risk"]["naics"]=="561730"); ok("described_operations" in g(P)["intake_report"]["still_needed"])
for runs in ({},{**L,"confirmed_by":""}): y=g(runs=runs); ok(y["risk"]["claims_5yr"] is None and y["risk"]["open_claims"] is None and U.risk_level(y["risk"])[0]=="HIGHER")
def hc(cl): z=copy.deepcopy(H); z["claims"]=cl; return z
c=lambda **k:dict(dict(lossDate="2025-01-01",lossAmount=500,claimStatus="Closed",deleted=False),**k)
ok(g(hc([c()]*3))["risk"]["claims_5yr"]==3); ok(g(hc([c(deleted=True)]*3))["risk"]["claims_5yr"]==1); ok(g(hc([c(lossDate="2019-01-01")]*3))["risk"]["claims_5yr"]==1); ok(g(hc([c(lossDate=None)]*3))["risk"]["claims_5yr"]==3)
ok(g(hc([c(amountPaid=6000,reserveAmount=4000)]))["risk"]["largest_loss"]==10000); ok(g(hc([c(claimStatus="Open")]))["risk"]["open_claims"] is True)
y=g(csr={"naics":"238160"}); ok(y["risk"]["naics"] is None and y["intake_report"]["conflicts"])
y=g(csr={"class_confirmed_by_ae":"238160","business_class":"Roofing contractors"}); ok(y["risk"]["naics"]=="238160" and y["business_class"]=="Roofing contractors (NAICS 238160)" and y["risk"]["class_confirmed_by_ae"]=="238160")
ok("Landscap" not in g(csr={"class_confirmed_by_ae":"238160","business_class":None})["business_class"]); ok(g(csr={"state":"PA"})["risk"]["state"] is None)
for s in ("applied_epic","ams360"):
    row={"NAICS Code":"561730","Loc State":"NJ","Ops":"Lawn mowing","Revenue":"1,850,000.00","Acct":"A1","Started":"2017"}; fm={"naics":"NAICS Code","state":"Loc State","described_operations":"Ops","annual_revenue":"Revenue","client_number":"Acct","business_start_date":"Started"}
    y=g(row,{"annual_revenue":None,"years_in_business":None},system=s,field_map=fm,map_confirmed_by="T"); ok(y["risk"]["years_in_business"]==8 and U.risk_level(y["risk"])[0]=="LOW",y)
    nest={"account":{"naicsCode":"561730","address":{"state":"NJ"}}}; ok(g(nest,system=s,field_map={"naics":"account.naicsCode","state":"account.address.state"},map_confirmed_by="T")["risk"]["naics"]=="561730")
    for k in ({},{"field_map":fm},{"field_map":{**fm,"claims_5yr":"x"},"map_confirmed_by":"T"}): y=g(row,system=s,**k); ok("error" in y["intake_report"] and "naics" not in y["risk"])
for bad in ("nope",): ok("error" in g(system=bad)["intake_report"])
ok("error" in g({})["intake_report"]); ok(A.main({"ams":"{"},{})["output"]["intake_report"]["error"])
for v in ("5617","56173A",561730.0,"561730.0"): z=copy.deepcopy(H); z["details"]["NAICS"]=v; ok((g(z)["risk"]["naics"]=="561730")==(str(v)=="561730.0"),v)
b=A.main({"risk":{"ticket_id":"x"},"described_operations":"d","business_class":"b"},{})["output"]; ok(b["risk"]=={"ticket_id":"x"} and b["described_operations"]=="d")
ok(A._years("2023-12-23",T)==2 and A._years("2023-12-22",T)==3 and A._years("2023",T)==2 and A._years("x",T) is None)
# whole chain, all three systems
CS=[dict(carrier="Sample Retail A",kind="carrier",admitted=True,appointed=True,line="GL",states=["NJ"],naics_prefixes=["5617"],am_best="A",observed="2026-12-01",confirmed_by="s",preferred_rank=1)]
FM=[dict(form=z,complete=True,signed_by_applicant=True) for z in("ACORD 125","ACORD 126")]
def chain(o,j): u=U.main(dict(risk=o["risk"],carriers=CS,acord_forms=FM,ops_check=j),{})["output"]; return u,N.main(dict(underwriting_result=u,intake_report=o["intake_report"]),{})["output"]
u,t=chain(x,dict(choice="matches",confidence=.91)); ok(u["rule"]=="U-1" and t["sent"] is False and t["client_number"]==1042 and t["task"]["AssignedToRole"]=="Producer"); print(json.dumps(t,indent=1))
u,t=chain(x,dict(choice="differs",confidence=1)); ok(u["rule"]=="U-9" and "Retail carriers" not in t["text"])
u,t=chain(g({}),None); ok(u["status"]=="halted" and "Intake problem" in t["text"])
for q in ({},{"underwriting_result":"x"}): ok(N.main(q,{})["output"]["sent"] is False)
ok(N.build(u,{},dt.datetime(2026,12,18,20))["task"]["DueDate"]=="2026-12-21")
print("ams checks",n)
