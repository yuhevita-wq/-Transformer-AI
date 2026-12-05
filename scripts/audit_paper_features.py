"""Paper §3.3 audit, not a feature generator or training run.
Count usable values, full-race coverage and conflicts. Source commits immutable.
Never infer H, earned points, official IDs or missing line positions."""
import csv,gzip,io,json,os,re,subprocess,sys,unicodedata,zipfile
from pathlib import Path
from collections import Counter,defaultdict
from datetime import date,timedelta
from urllib.request import urlopen
from urllib.parse import quote
SRC="yuhevita-wq/keirin-market-analysis-"
PIN=os.environ["SOURCE_SHA"]
OUT=Path("audit-output")
ROOT=Path("store/history")
FIELDS={
 "races":("race_date","track","entry_count","race_type","predicted_line_formation","line_status","line_source","first_place_awarded_points","winner_awarded_points"),
 "entries":("race_date","player_name","prefecture","term","age","class","style","player_id","player_id_status","score"),
 "results":("race_date","player_name","finish_position","finish_text","sb","shb","s","h","b","winning_method","last200","earned_points","awarded_points")
}
def n(x):return re.sub(r"\s+","",unicodedata.normalize("NFKC",str(x or "")))
def valid_num(x,lo,hi):
    try:return lo<=float(n(x))<=hi
    except (ValueError,TypeError):return False
def csvrows(data,name):
    if name.endswith(".gz"):data=gzip.decompress(data)
    return csv.DictReader(io.StringIO(data.decode("utf-8-sig")))
def get(path):
    with urlopen(f"https://raw.githubusercontent.com/{SRC}/{PIN}/"+quote(path,safe="/"),timeout=120) as f:return f.read()
def run(*args):return subprocess.check_output(args,text=True).strip()
def source_paths():
    names=run("git","-C","source-index","ls-tree","-r","--name-only",PIN,"data").splitlines()
    groups=defaultdict(dict);zips=[]
    for path in names:
        # Canonical raw race/card/result collections, not derived features or odds-only rows.
        if re.match(r"data/(202[3-5]/|2026_h1/|2026_future_block1/|a_class_12/202[3-6]|a3_challenge/202[3-6]|rider_condition_2026_backfill/|rider_condition_gap_2026/)",path):
            m=re.search(r"/(races|entries|results|payouts)\.csv(?:\.gz)?$",path)
            if m:groups[path.rsplit("/",1)[0]][m[1]]=path
        if path.startswith("data/grade_races/") and path.endswith(".zip") and re.search(r"202[1-6]",path):zips.append(path)
    return groups,zips
class Audit:
    def __init__(self):
        self.rows={k:{} for k in FIELDS};self.conflict=defaultdict(set);self.schema=defaultdict(Counter);self.sources=[];self.errors=[]
        self.payouts=defaultdict(set)
    def add(self,kind,items,source):
        count=0
        for r in items:
            rid=n(r.get("race_id"))
            if not re.fullmatch(r"\d{16}",rid):continue
            if kind=="payouts":
                typ=n(r.get("ticket_type") or r.get("bet_code"))
                if typ in ("2車単","exacta","3連単","trifecta") and valid_num(r.get("payout_yen"),1,1e9):self.payouts[rid].add("exacta" if typ in ("2車単","exacta") else "trifecta")
                continue
            key=rid if kind=="races" else (rid,n(r.get("car_no")))
            if kind!="races" and not re.fullmatch(r"[1-9]",key[1]):continue
            row={k:n(r.get(k)) for k in FIELDS[kind] if n(r.get(k))}
            # Count original schema including empty columns separately.
            self.schema[kind].update(r.keys())
            prev=self.rows[kind].setdefault(key,{})
            for k,v in row.items():
                if k in prev and prev[k]!=v:
                    # Different published lineups and identity/result values cannot be silently chosen.
                    if k in ("race_date","track","entry_count","player_name","prefecture","term","age","class","finish_position","finish_text","predicted_line_formation","line_status","sb","shb","s","h","b","last200","winning_method","earned_points","awarded_points","player_id","player_id_status","first_place_awarded_points","winner_awarded_points"):
                        self.conflict[kind].add((key,k))
                else:prev[k]=v
            count+=1
        self.sources.append({"source":source,"kind":kind,"rows":count})
    def source(self,kind,path,data=None):
        try:self.add(kind,csvrows(data if data is not None else get(path),path),path)
        except Exception as e:self.errors.append({"path":path,"error":str(e)})
    def clean(self,kind,key):
        return {k:v for k,v in self.rows[kind].get(key,{}).items() if (key,k) not in self.conflict[kind]}
    def audit(self):
        byentry=defaultdict(set);byresult=defaultdict(set)
        for rid,car in self.rows["entries"]:byentry[rid].add(car)
        for rid,car in self.rows["results"]:byresult[rid].add(car)
        stats=defaultdict(Counter); missing=[]; hist=defaultdict(list); daily=[]
        bank={}
        with open("data/reference/bank_candidates.csv",encoding="utf-8-sig") as f:
            for r in csv.DictReader(f):bank[n(r.get("venue"))]=r
        for rid in sorted(self.rows["races"]):
            r=self.clean("races",rid);day=r.get("race_date","");track=r.get("track","")
            try:dt=date.fromisoformat(day)
            except ValueError:
                missing.append({"race_id":rid,"race_date":day,"missing":"date_invalid_or_conflict"});continue
            if not date(2021,1,1)<=dt<=date(2026,11,30):continue
            cars=byentry[rid];es=[self.clean("entries",(rid,c)) for c in sorted(cars)]
            rs=[self.clean("results",(rid,c)) for c in sorted(cars)]
            if any(e.get("class","").upper().startswith("L") for e in es) or any(x in r.get("race_type","") for x in ("ガールズ","女子","L級")):continue
            st=stats[day[:7]];st["races"]+=1;st["entrant_rows"]+=len(es)
            full=5<=len(cars)<=9 and valid_num(r.get("entry_count"),5,9) and int(float(r["entry_count"]))==len(cars)
            matched=full and byresult[rid]==cars
            def all_e(fn):return full and all(fn(e) for e in es)
            def all_r(fn):return matched and all(fn(x) for x in rs)
            rank_ok=all_r(lambda x:valid_num(x.get("finish_position"),1,9))
            ranks=[x.get("finish_position","") for x in rs]
            podium=matched and all(ranks.count(str(i))==1 for i in (1,2,3))
            abnormal=any(any(t in x.get("finish_text","") for t in ("失","落","棄","欠")) for x in rs)
            line=r.get("predicted_line_formation","");line_cars=re.findall(r"[1-9]",line)
            line_ok=full and r.get("line_status","").lower()=="published" and bool(re.fullmatch(r"[1-9](?:-[1-9])*(?:/[1-9](?:-[1-9])*)*",line)) and len(line_cars)==len(set(line_cars)) and set(line_cars)==cars
            # Unique B confirms an observed marker column; absence of all symbols is not enough.
            marks=[x.get("shb") or x.get("sb") or "" for x in rs]
            b_ok=matched and all(re.fullmatch(r"[SHBJ]*",v) for v in marks) and sum("B" in v for v in marks)==1
            h_ok=matched and all(re.fullmatch(r"[SHBJ]*",v) for v in marks) and sum("H" in v for v in marks)==1
            provisional=all_e(lambda e:all(e.get(k) for k in ("player_name","prefecture","term")))
            official=all_e(lambda e:bool(e.get("player_id")) and e.get("player_id_status","").lower() in ("verified","official_verified"))
            age=all_e(lambda e:valid_num(e.get("age"),15,90))
            time_ok=all_r(lambda x:valid_num(x.get("last200"),5,40))
            # Winning methods describe first/second place; missing for lower ranks is normal.
            method=podium and all(x.get("winning_method","") in ("逃","逃げ","捲","捲り","まくり","差","差し","マ","マーク") for x in rs if x.get("finish_position") in ("1","2"))
            first_points=any(valid_num(r.get(k),1,200) for k in ("first_place_awarded_points","winner_awarded_points"))
            earned=all_r(lambda x:any(valid_num(x.get(k),1,200) for k in ("earned_points","awarded_points")))
            geom=bank.get(track) or bank.get(track.removesuffix("競輪"))
            # A candidate bank value is NOT historically verified.
            flags={"date_track":bool(track),"full_entry_set":full,"age":age,"provisional_identity":provisional,"official_identity":official,"full_result_set":matched,"numeric_all_ranks":rank_ok,"unique_podium":podium,"paper_clean_result":rank_ok and len(set(ranks))==len(ranks) and not abnormal,"published_line_structure":line_ok,"B_unique_observed":b_ok,"H_unique_observed":h_ok,"last200_numeric":time_ok,"top2_winning_method":method,"first_place_awarded_points":first_points,"all_earned_points":earned,"bank_candidate":bool(geom),"bank_historical_verified":bool(geom and geom.get("historical_validity")=="verified"),"exacta_payout": "exacta" in self.payouts[rid],"trifecta_payout":"trifecta" in self.payouts[rid]}
            for k,v in flags.items():
                if v:st[k]+=1
            st["entry_rows_with_age"]+=sum(valid_num(e.get("age"),15,90) for e in es)
            st["result_rows_with_numeric_rank"]+=sum(valid_num(x.get("finish_position"),1,9) for x in rs)
            st["result_rows_with_numeric_last200"]+=sum(valid_num(x.get("last200"),5,40) for x in rs)
            needed=("full_entry_set","age","official_identity","paper_clean_result","published_line_structure","B_unique_observed","H_unique_observed","last200_numeric","top2_winning_method","first_place_awarded_points","all_earned_points","bank_historical_verified")
            if all(flags[k] for k in needed):st["strict_raw_prerequisites"]+=1
            missing.append({"race_id":rid,"race_date":day,"missing":";".join(k for k in needed if not flags[k])})
            # History exposure only, not sufficient feature completeness. Exclude same-day future information.
            if provisional and matched:
                for e in es:
                    key="|".join(e[k] for k in ("player_name","prefecture","term"))
                    hist[key].append(dt)
                    daily.append((day[:7],dt,key))
        import bisect
        for dates in hist.values():dates.sort()
        for month,dt,key in daily:
            ds=hist[key];end=bisect.bisect_left(ds,dt)
            st=stats[month];st["provisional_history_rows"]+=1
            for days in (120,1095):
                count=end-bisect.bisect_left(ds,dt-timedelta(days=days))
                if dt>=date(2021,1,1)+timedelta(days=days):st[f"calendar_window_{days}_within_archive"]+=1
                if count:st[f"history_{days}_has_prior_race"]+=1
            if end>=3:st["has_3_prior_races"]+=1
            if end>=10:st["has_10_prior_races"]+=1
        return stats,missing
def main():
    OUT.mkdir(exist_ok=True);a=Audit()
    state=json.loads((ROOT/"state.json").read_text())
    for folder in sorted(ROOT.glob("*/*")):
        if not folder.is_dir():continue
        for kind in ("races","entries","results"):
            path=folder/(kind+".csv.gz")
            if path.is_file():a.source(kind,str(path),path.read_bytes())
    groups,zips=source_paths()
    for group,paths in sorted(groups.items()):
        for kind,path in paths.items():a.source(kind,path)
        print("SOURCE",group,flush=True)
    for path in sorted(zips):
        try:
            with zipfile.ZipFile(io.BytesIO(get(path))) as z:
                for member in z.namelist():
                    match=re.fullmatch(r"(races|entries|results|payouts)\.csv(?:\.gz)?",member.rsplit("/",1)[-1])
                    if match:a.source(match[1],path+"!"+member,z.read(member))
            print("SOURCE",path,flush=True)
        except Exception as e:a.errors.append({"path":path,"error":str(e)})
    stats,missing=a.audit()
    years=defaultdict(Counter)
    for m,st in stats.items():years[m[:4]].update(st)
    totals=Counter()
    for st in stats.values():totals.update(st)
    report={"status":"audit_complete_with_source_errors" if a.errors else "audit_complete","source_commit":PIN,"history_commit":run("git","-C","store","rev-parse","HEAD"),"early_collection_state":state["status"],"early_collection_unresolved":sum(len(m["failed"]) for m in state["months"].values()),"scope":"Saved raw data from selected canonical archives only, 2021 through November 2026. Not a national census; separate November repository and encrypted odds not assumed included.","totals":dict(totals),"years":dict(years),"months":dict(sorted(stats.items())),"schema":{k:dict(v) for k,v in a.schema.items()},"conflict_counts":{k:len(v) for k,v in a.conflict.items()},"source_errors":a.errors,"source_inventory":a.sources,"limitations":["No training, no imputation. Blank S/B only interpretable with unique B; H not derived from B.","History exposure uses provisional identity, not certified uninterrupted history. Same-day prior races conservatively excluded.","Last200 numeric coverage is not proof of half-lap distance equivalence.","Historical line publication timestamp and bank geometry validity are not assumed.","Odds grids/decryption require a separate audit. Payout coverage only for audited raw sources."]}
    (OUT/"report.json").write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf-8")
    with gzip.open(OUT/"missing_by_race.csv.gz","wt",encoding="utf-8",newline="") as f:
        w=csv.DictWriter(f,fieldnames=["race_id","race_date","missing"]);w.writeheader();w.writerows(missing)
    fields=sorted(set().union(*(s.keys() for s in stats.values())))
    with (OUT/"monthly.csv").open("w",encoding="utf-8",newline="") as f:
        w=csv.DictWriter(f,fieldnames=["month"]+fields);w.writeheader()
        for month,st in sorted(stats.items()):w.writerow({"month":month,**{k:st[k] for k in fields}})
    print("AUDIT_TOTALS",json.dumps(dict(totals),ensure_ascii=False),flush=True)
    print("AUDIT_YEARS",json.dumps(dict(years),ensure_ascii=False),flush=True)
    print("SOURCE_ERRORS",json.dumps(a.errors,ensure_ascii=False),flush=True)
    if a.errors:raise SystemExit(1)
if __name__=="__main__":main()
