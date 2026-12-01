"""Sequential historical collection with durable 100-candidate checkpoints.
Uses the previously verified collector's parser, source index and rate limiter.
No retries after explicit source restrictions. The source archive is read-only."""
import calendar,csv,gzip,io,json,re,shutil,subprocess,sys,time
from collections import defaultdict
from pathlib import Path
from urllib.parse import urlsplit,urlunsplit
from bs4 import BeautifulSoup
import collect_detail_partition as c

MONTHS=["2021-03"]+[f"{y}-{m:02d}" for y in (2021,2022) for m in range(1,13) if (y,m)!=(2021,3)]
STORE=Path("store").resolve()
ROOT=STORE/"history"
STATE=ROOT/"state.json"
SEEDS=[(Path("seed0"),"pilot-0",5),(Path("seed5"),"pilot-5",100)]
def git(*args):
    subprocess.run(["git","-C",str(STORE),*args],check=True)
def persist(state,message):
    ROOT.mkdir(parents=True,exist_ok=True)
    STATE.write_text(json.dumps(state,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    git("add","history")
    result=subprocess.run(["git","-C",str(STORE),"diff","--cached","--quiet"])
    if result.returncode==1:
        git("commit","-m",message);git("push","origin","HEAD:collection-data")
    elif result.returncode!=0:raise RuntimeError("git diff failed")
def rows(path):
    with gzip.open(path,"rt",encoding="utf-8-sig",newline="") as f:return list(csv.DictReader(f))
def verified_ids(folder):
    e=defaultdict(set);r=defaultdict(set)
    for x in rows(folder/"entries.csv.gz"):
        if x.get("player_name") and x.get("car_no"):e[x["race_id"]].add(x["car_no"])
    for x in rows(folder/"results.csv.gz"):
        if x.get("car_no"):r[x["race_id"]].add(x["car_no"])
    return {rid for rid,cs in e.items() if 3<=len(cs)<=9 and cs==r[rid]}
def init():
    if STATE.exists():return json.loads(STATE.read_text(encoding="utf-8"))
    state={"status":"active","source":c.SOURCE,"sequence":0,"months":{}}
    for folder,name,count in SEEDS:
        m=json.loads((folder/"manifest.json").read_text(encoding="utf-8"))
        if m["month"]!="2021-03" or len(m["attempted_ids"])!=count or m["errors"]:raise RuntimeError("Pilot manifest mismatch")
        ok=verified_ids(folder);girls=set(m["excluded_girls"])
        if ok&girls or ok|girls!=set(m["attempted_ids"]):raise RuntimeError("Pilot data validation failed")
        dest=ROOT/"2021-03"/name
        shutil.copytree(folder,dest,dirs_exist_ok=True)
        ms=state["months"].setdefault("2021-03",{"completed":[],"excluded":[],"failed":{},"index_count":None})
        ms["completed"]=sorted(set(ms["completed"])|ok)
        ms["excluded"]=sorted(set(ms["excluded"])|girls)
    persist(state,"Preserve verified 105 pilot candidates and initialize history checkpoints")
    return state
def candidates(month):
    y,m=map(int,month.split("-"));last=calendar.monthrange(y,m)[1]
    path=f"data/nationwide_calendar/{month}-01__{month}-{last:02d}/race_index.csv.gz"
    index=csv.DictReader(io.StringIO(gzip.decompress(c.read_source(path)).decode("utf-8-sig")))
    out={}
    for row in index:
        rid=row.get("race_id","");day=row.get("race_date","")
        url=row.get("odds_page_url","") or row.get("source_url","") or row.get("race_url","")
        if not url:url=next((v for v in row.values() if isinstance(v,str) and "/racedetail/"+rid+"/" in v),"")
        if re.fullmatch(r"\d{16}",rid) and day.startswith(month) and urlsplit(url).netloc=="keirin.kdreams.jp" and "/racedetail/"+rid+"/" in url:
            out[rid]=(day,url,row.get("race_type",""))
    if not out:raise RuntimeError("No valid source URLs for "+month)
    return dict(sorted(out.items(),key=lambda t:(t[1][0],t[0])))
def collect(batch,cards,res,client,folder,month):
    races=[];entries=[];results=[];excluded=[];errors={};blocked=None;attempted=[]
    for rid,(day,url,label) in batch:
        attempted.append(rid)
        try:
            if any(x in c.norm(label) for x in ("ガールズ","女子","L級","ガ予","ガ決","ガ一般")):
                excluded.append(rid);continue
            parts=urlsplit(url);url=urlunsplit((parts.scheme,parts.netloc,parts.path,"pageType=odds",""))
            html=client.get(url);cards.TARGET_RACE_TYPE=label or "unverified"
            meta,rr=cards.extract_entries(html,cards.RaceRef(day,int(rid[-2:]),url),require_target_label=False)
            if str(meta["race_id"])!=rid or str(meta["race_date"])!=day:raise ValueError("race identity mismatch")
            if any(c.norm(e.get("class")).startswith("L") for e in rr):
                excluded.append(rid);continue
            if not all(e.get("player_name") and e.get("class") and e.get("age") and e.get("term") for e in rr):raise ValueError("missing rider identity fields")
            result_url=res.result_url(url)
            rs=res.parse_result_rows(BeautifulSoup(client.get(result_url),"lxml"))
            if {int(e["car_no"]) for e in rr}!={int(r["car_no"]) for r in rs}:raise ValueError("result car set mismatch")
            races.append(meta);entries.extend(rr)
            results.extend({"race_id":rid,"race_date":day,"result_source_url":result_url,**r} for r in rs)
        except c.Blocked as e:
            blocked=str(e);errors[rid]=blocked;break
        except Exception as e:errors[rid]=str(e)[:1000]
    folder.mkdir(parents=True,exist_ok=False)
    for name,rs in (("races",races),("entries",entries),("results",results)):
        c.write(folder/(name+".csv.gz"),rs)
    ok=verified_ids(folder)
    if ok!={str(r["race_id"]) for r in races}:raise RuntimeError("Batch data verification failed")
    if set(attempted)!=ok|set(excluded)|set(errors):raise RuntimeError("Unaccounted candidates")
    manifest={"month":month,"source":c.SOURCE,"attempted_ids":attempted,"completed_ids":sorted(ok),"excluded_girls":excluded,"errors":errors,"blocked":blocked,"racecards":len(races),"entry_rows":len(entries),"result_rows":len(results)}
    (folder/"manifest.json").write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding="utf-8")
    print("PARTITION",month,len(attempted),"complete",len(ok),"girls",len(excluded),"errors",len(errors),flush=True)
    return manifest
def main():
    state=init()
    if state["status"]!="active":
        print("No automatic collection:",state["status"],state.get("halt_reason",""),flush=True);return
    # Begin with the same pinned parser and rate-limited source client as successful pilot.
    try:cards,res=c.parsers();client=c.Client()
    except c.Blocked as e:
        state["status"]="halted";state["halt_reason"]=str(e);persist(state,"Halt collection on source access restriction");raise
    deadline=time.monotonic()+300*60
    for month in MONTHS:
        if time.monotonic()>deadline:break
        idx=candidates(month)
        ms=state["months"].setdefault(month,{"completed":[],"excluded":[],"failed":{},"index_count":None})
        if ms["index_count"] is not None and ms["index_count"]!=len(idx):raise RuntimeError("Pinned index count changed")
        ms["index_count"]=len(idx)
        while time.monotonic()<deadline:
            done=set(ms["completed"])|set(ms["excluded"])
            pending=[(rid,x) for rid,x in idx.items() if rid not in done and rid not in ms["failed"]]
            if not pending:
                # Retry ordinary failures once, after new candidates; never retry an access block.
                pending=[(rid,x) for rid,x in idx.items() if rid in ms["failed"] and ms["failed"][rid]["attempts"]<2]
            if not pending:break
            batch=pending[:100]
            state["sequence"]+=1
            folder=ROOT/month/("batch-%06d"%state["sequence"])
            report=collect(batch,cards,res,client,folder,month)
            ms["completed"]=sorted(set(ms["completed"])|set(report["completed_ids"]))
            ms["excluded"]=sorted(set(ms["excluded"])|set(report["excluded_girls"]))
            for rid in report["completed_ids"]+report["excluded_girls"]:ms["failed"].pop(rid,None)
            for rid,error in report["errors"].items():
                ms["failed"][rid]={"attempts":ms["failed"].get(rid,{}).get("attempts",0)+1,"error":error}
            if report["blocked"]:
                state["status"]="halted";state["halt_reason"]=report["blocked"]
            persist(state,f"History {month} checkpoint {state['sequence']}: {report['racecards']} races")
            if state["status"]=="halted":raise RuntimeError(state["halt_reason"])
    if all(m in state["months"] and len(state["months"][m]["completed"])+len(state["months"][m]["excluded"])+len(state["months"][m]["failed"])==state["months"][m]["index_count"] and all(v["attempts"]>=2 for v in state["months"][m]["failed"].values()) for m in MONTHS):
        state["status"]="complete" if not any(m["failed"] for m in state["months"].values()) else "incomplete_with_errors"
        persist(state,"Finish historical source-index collection audit")
    print("COLLECTION_STATUS",state["status"],"completed",sum(len(m["completed"]) for m in state["months"].values()),"excluded",sum(len(m["excluded"]) for m in state["months"].values()),"unresolved",sum(len(m["failed"]) for m in state["months"].values()),flush=True)
    if state["status"]=="incomplete_with_errors":raise SystemExit(1)
if __name__=="__main__":main()
