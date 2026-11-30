"""Recover existing owner-controlled race archives without visiting third-party sites.
One pass across 129 saved recovery batches, month-partitioned audit outputs.
No external site access, no guessed fields, no model training."""
import argparse,csv,gzip,io,json,os,re,hashlib
from collections import defaultdict
from pathlib import Path
from urllib.request import Request,urlopen
from urllib.parse import quote
from datetime import datetime, timezone
SOURCE="yuhevita-wq/keirin-market-analysis-"
API="https://api.github.com/repos/"+SOURCE
def fetch(url,api=False):
    headers={"User-Agent":"TransformerArchiveRecovery/1.0"}
    if api:
        headers["Accept"]="application/vnd.github+json"
        if os.environ.get("GH_TOKEN"):headers["Authorization"]="Bearer "+os.environ["GH_TOKEN"]
    with urlopen(Request(url,headers=headers),timeout=90) as r:return r.read()
def read_csv(ref,path):
    raw=fetch("https://raw.githubusercontent.com/"+SOURCE+"/"+ref+"/"+quote(path,safe="/"))
    rows=list(csv.DictReader(io.StringIO(gzip.decompress(raw).decode("utf-8-sig"))))
    return rows,hashlib.sha256(raw).hexdigest()
def save_csv(path,rows):
    keys=sorted(set().union(*(r.keys() for r in rows))) if rows else ["race_id"]
    with gzip.open(path,"wt",encoding="utf-8",newline="") as f:
        w=csv.DictWriter(f,fieldnames=keys);w.writeheader();w.writerows(rows)
def main():
    p=argparse.ArgumentParser()
    p.add_argument("--year",type=int,choices=[2021,2022],default=2021)
    p.add_argument("--output",default="output")
    a=p.parse_args()
    root=Path(a.output);root.mkdir(parents=True,exist_ok=True)
    ref=json.loads(fetch(API+"/branches/main",True))["commit"]["sha"]
    listing=json.loads(fetch(API+"/contents/data/unarchived_races_v1?ref="+ref,True))
    batches=[x["path"] for x in listing if x["type"]=="dir" and x["name"].startswith("batch_")]
    if not batches:raise RuntimeError("No source archives found")
    data=defaultdict(lambda:defaultdict(dict))
    errors=[]; conflicts=[]; sources=[]; seen=0
    for path in sorted(batches):
        try:
            races,h=read_csv(ref,path+"/races.csv.gz")
            wanted={r["race_id"]:r for r in races if re.fullmatch(r"\d{16}",r.get("race_id","")) and re.fullmatch(str(a.year)+r"-\d{2}-\d{2}",r.get("race_date",""))}
            seen+=1
            if not wanted:continue
            entries,eh=read_csv(ref,path+"/entries.csv.gz")
            results,rh=read_csv(ref,path+"/results.csv.gz")
            sources.append({"path":path,"race_sha256":h,"entry_sha256":eh,"result_sha256":rh,"selected_races":len(wanted)})
            for kind,rows in (("races",wanted.values()),("entries",entries),("results",results)):
                for r in rows:
                    rid=r.get("race_id")
                    if rid not in wanted:continue
                    m=wanted[rid]["race_date"][:7]
                    key=rid if kind=="races" else rid+":"+str(r.get("car_no",""))
                    prev=data[m][kind].get(key)
                    if prev is not None:
                        compare=("race_date","track") if kind=="races" else ("player_name","finish_position") if kind=="results" else ("player_name","age","term")
                        if any(prev.get(k) and r.get(k) and prev[k]!=r[k] for k in compare):
                            conflicts.append({"key":key,"kind":kind,"source":path})
                        continue
                    data[m][kind][key]={**r,"archive_path":path}
        except Exception as e:
            errors.append({"path":path,"error":str(e)})
        if seen and seen%20==0: print("Batches scanned",seen,"of",len(batches),flush=True)
    months={}
    for m in [f"{a.year}-{i:02d}" for i in range(1,13)]:
        d=data[m];race_ids=set(d["races"]);bykind={}
        for kind in ("races","entries","results"):
            rows=list(d[kind].values())
            bykind[kind]=rows
            save_csv(root/(m+"_"+kind+".csv.gz"),rows)
        eids={r["race_id"] for r in bykind["entries"] if r.get("car_no") and r.get("player_name")}
        rids={r["race_id"] for r in bykind["results"] if r.get("car_no") and r.get("finish_position")}
        months[m]={"races":len(race_ids),"entry_rows":len(bykind["entries"]),"result_rows":len(bykind["results"]),"with_entry_and_result":len(race_ids&eids&rids),"columns":{k:sorted(set().union(*(x.keys() for x in rows))) if rows else [] for k,rows in bykind.items()}}
        print(m,months[m]["races"],months[m]["entry_rows"],months[m]["result_rows"],flush=True)
    report={"status":"archive_recovered" if sources and any(x["with_entry_and_result"] for x in months.values()) and not errors and not conflicts else "partial_or_failed","source":SOURCE,"source_commit":ref,"year":a.year,"scanned_batches":seen,"discovered_batches":len(batches),"sources":sources,"months":months,"errors":errors,"conflicts":conflicts,"limitations":"Reused saved source files only. Row presence is not completeness. No H or awarded points inferred; no third-party pages fetched."}
    (root/"manifest.json").write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf-8")
    print("status",report["status"],"errors",len(errors),"conflicts",len(conflicts),flush=True)
    if report["status"]!="archive_recovered":raise SystemExit(1)
if __name__=="__main__":main()
