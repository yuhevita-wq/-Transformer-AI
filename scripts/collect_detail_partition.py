"""Small, independent historical detail backfill. No betting, no odds.
Reuse owner archive race IDs and known URLs; stop on explicit access restrictions."""
import argparse,csv,gzip,io,json,os,re,sys,time,urllib.robotparser,unicodedata
from pathlib import Path
from urllib.request import urlopen
from urllib.parse import urlsplit,urlunsplit,quote
import requests
from bs4 import BeautifulSoup

SOURCE="https://raw.githubusercontent.com/yuhevita-wq/keirin-market-analysis-/4b9b1eac6b04083ea47b6d27e0c154eadbe97917/"
AGENT="KeirinPaperResearch/1.0 (+https://github.com/yuhevita-wq/-Transformer-AI)"
class Blocked(RuntimeError): pass
def read_source(path):
    with urlopen(SOURCE+quote(path,safe="/"),timeout=60) as f:return f.read()
def parsers():
    root=Path("parser_source");pkg=root/"keirin_market_analysis";pkg.mkdir(parents=True,exist_ok=True)
    (pkg/"__init__.py").write_text("")
    for name in ("s_yosen_2025.py","results_payouts_2025.py"):
        (pkg/name).write_bytes(read_source("src/keirin_market_analysis/"+name))
    sys.path.insert(0,str(root.resolve()))
    from keirin_market_analysis import s_yosen_2025 as cards, results_payouts_2025 as results
    return cards,results
def norm(s):return re.sub(r"\s+","",unicodedata.normalize("NFKC",str(s or "")))
class Client:
    def __init__(self):
        self.s=requests.Session();self.s.headers.update({"User-Agent":AGENT});self.last=0
        r=self.s.get("https://keirin.kdreams.jp/robots.txt",timeout=30)
        self.rp=urllib.robotparser.RobotFileParser()
        if r.status_code==200:self.rp.parse(r.text.splitlines())
        elif r.status_code in (404,410):self.rp.parse(["User-agent: *","Disallow:"])
        else:raise Blocked("robots not verified: "+str(r.status_code))
    def get(self,url):
        if urlsplit(url).netloc!="keirin.kdreams.jp":raise ValueError("unexpected host")
        if not self.rp.can_fetch(AGENT,url):raise Blocked("robots disallows "+url)
        time.sleep(max(0,max(2,self.rp.crawl_delay(AGENT) or 0)-(time.monotonic()-self.last)))
        r=self.s.get(url,timeout=45,allow_redirects=False);self.last=time.monotonic()
        if r.status_code in (401,403,429):raise Blocked("access denied/rate limited "+str(r.status_code))
        if r.status_code!=200:raise ValueError("HTTP "+str(r.status_code)+" "+url)
        if not r.encoding or r.encoding.lower()=="iso-8859-1":r.encoding=r.apparent_encoding
        return r.text
def write(path,rows):
    fields=sorted(set().union(*(r.keys() for r in rows))) if rows else ["race_id"]
    with gzip.open(path,"wt",encoding="utf-8",newline="") as f:
        w=csv.DictWriter(f,fieldnames=fields);w.writeheader();w.writerows(rows)
def main():
    p=argparse.ArgumentParser();p.add_argument("--month",default="2021-03");p.add_argument("--limit",type=int,default=5);p.add_argument("--offset",type=int,default=0);a=p.parse_args()
    if not re.fullmatch(r"202[12]-(0[1-9]|1[0-2])",a.month) or not 1<=a.limit<=100 or a.offset<0:p.error("invalid month, limit, or offset")
    out=Path("output");out.mkdir(exist_ok=True)
    report={"month":a.month,"limit":a.limit,"offset":a.offset,"status":"incomplete","errors":[],"excluded_girls":[]}
    races=[];entries=[];results=[]
    try:
        import calendar
        year,month=map(int,a.month.split("-"))
        last=calendar.monthrange(year,month)[1]
        path=f"data/nationwide_calendar/{a.month}-01__{a.month}-{last:02d}/race_index.csv.gz"
        index=list(csv.DictReader(io.StringIO(gzip.decompress(read_source(path)).decode("utf-8-sig"))))
        report["index_columns"]=list(index[0]) if index else []
        candidates={}
        for row in index:
            rid=row.get("race_id","");day=row.get("race_date","")
            url=row.get("odds_page_url","") or row.get("source_url","") or row.get("race_url","")
            if not url:
                url=next((v for v in row.values() if isinstance(v,str) and "/racedetail/"+rid+"/" in v),"")
            if re.fullmatch(r"\d{16}",rid) and day.startswith(a.month) and urlsplit(url).netloc=="keirin.kdreams.jp" and "/racedetail/"+rid+"/" in url:
                candidates[rid]=(day,url,row.get("race_type",""))
        report["index_races"]=len(candidates)
        batch=sorted(candidates.items(),key=lambda t:(t[1][0],t[0]))[a.offset:a.offset+a.limit]
        report["attempted_ids"]=[x[0] for x in batch]
        if not batch:raise ValueError("No valid source URLs in requested partition")
        cards,res=parsers();client=Client()
        for rid,(day,url,label) in batch:
            try:
                if any(x in norm(label) for x in ("ガールズ","女子","L級","ガ予","ガ決","ガ一般")):
                    report["excluded_girls"].append(rid);continue
                parts=urlsplit(url);url=urlunsplit((parts.scheme,parts.netloc,parts.path,"pageType=odds",""))
                html=client.get(url);cards.TARGET_RACE_TYPE=label or "unverified"
                meta,rows=cards.extract_entries(html,cards.RaceRef(day,int(rid[-2:]),url),require_target_label=False)
                if str(meta["race_id"])!=rid or str(meta["race_date"])!=day:raise ValueError("race identity mismatch")
                if any(norm(e.get("class")).startswith("L") for e in rows):
                    report["excluded_girls"].append(rid);continue
                if not all(e.get("player_name") and e.get("class") and e.get("age") and e.get("term") for e in rows):
                    raise ValueError("missing rider identity fields")
                races.append(meta);entries.extend(rows)
                result_url=res.result_url(url)
                rr=res.parse_result_rows(BeautifulSoup(client.get(result_url),"lxml"))
                if {int(e["car_no"]) for e in rows}!={int(r["car_no"]) for r in rr}:raise ValueError("result car set mismatch")
                results.extend({"race_id":rid,"race_date":day,"result_source_url":result_url,**r} for r in rr)
                print("verified",rid,len(rows),len(rr),flush=True)
            except Blocked:raise
            except Exception as e:report["errors"].append({"race_id":rid,"error":str(e)})
        report["status"]="partition_collected" if results and not report["errors"] else "partial_or_failed"
    except Exception as e:
        report["errors"].append({"error":str(e)});report["status"]="blocked_or_failed"
    finally:
        write(out/"races.csv.gz",races);write(out/"entries.csv.gz",entries);write(out/"results.csv.gz",results)
        report.update({"racecards":len(races),"entry_rows":len(entries),"full_result_races":len({r["race_id"] for r in results}),"result_rows":len(results),"note":"No H, earned points, official ID or historical lineup completeness claimed. Archived historical page is not independently pre-start timestamp verified."})
        (out/"manifest.json").write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf-8")
        print(json.dumps(report,ensure_ascii=False),flush=True)
    if report["status"]!="partition_collected":raise SystemExit(1)
if __name__=="__main__":main()
