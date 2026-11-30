"""Collect bounded public-source probes for the paper's missing fields.
No credentials, proxy rotation, CAPTCHA solving, or inferred race points."""
import argparse, csv, json, re, time, unicodedata, urllib.robotparser
from pathlib import Path
from urllib.parse import urljoin, urlsplit
import requests
from bs4 import BeautifulSoup

BASE = "https://www.yen-joy.net"
AGENT = "KeirinPaperResearch/1.0 (+https://github.com/yuhevita-wq/-Transformer-AI)"
SESSION = requests.Session()
SESSION.headers["User-Agent"] = AGENT
ROBOTS = {}
LAST = 0.0
class AccessDenied(RuntimeError): pass

def get(url):
    global LAST
    host = "{0.scheme}://{0.netloc}".format(urlsplit(url))
    if host not in ROBOTS:
        r = SESSION.get(host+"/robots.txt",timeout=30)
        rp = urllib.robotparser.RobotFileParser()
        if r.status_code in (404,410):
            # RFC 9309: absent robots.txt is not an explicit Disallow.
            rp.parse(["User-agent: *", "Disallow:"])
        elif r.status_code == 200:
            rp.parse(r.text.splitlines())
        else:
            raise AccessDenied(f"robots not verified: {host} ({r.status_code})")
        ROBOTS[host]=rp
    rp=ROBOTS[host]
    if not rp.can_fetch(AGENT,url):
        raise AccessDenied(f"robots disallows {url}")
    time.sleep(max(0, max(2, rp.crawl_delay(AGENT) or 0)-(time.monotonic()-LAST)))
    r=SESSION.get(url,timeout=45)
    LAST=time.monotonic()
    if r.status_code in (401,403,429):
        raise AccessDenied(f"access denied or rate limited: {r.status_code} {url}")
    r.raise_for_status()
    return BeautifulSoup(r.content,"html.parser")

def links(soup,url):
    return sorted({urljoin(url,a["href"]).split("#")[0] for a in soup.select("a[href]")})

def tables(soup):
    out=[]
    for t in soup.find_all("table"):
        rows=[]
        for tr in t.find_all("tr"):
            if tr.find_parent("table") is not t: continue
            cells=[" ".join(c.stripped_strings) for c in tr.find_all(["th","td"],recursive=False)]
            if cells: rows.append(cells)
        if rows: out.append({"class":t.get("class",[]),"rows":rows})
    return out

def norm(s):
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", s))

def parse_markers(soup):
    # Only accept explicit result-row columns, never retrospective aggregate H/B counts.
    for t in tables(soup):
        for i, row in enumerate(t["rows"]):
            h=[norm(c) for c in row]
            if "着" not in h or "車番" not in h: continue
            mi=[j for j,c in enumerate(h) if c in ("S/JH/B","S/J/H/B","SJHB","S/J","H/B")]
            if not mi: continue
            if not any("H" in h[j] and "B" in h[j] for j in mi): continue
            ci=h.index("車番"); fi=h.index("着")
            riders=[]; invalid=False
            for cells in t["rows"][i+1:]:
                if len(cells)<=max(ci,fi): continue
                car=norm(cells[ci])
                if not re.fullmatch(r"[1-9]",car): continue
                if len(cells)!=len(h): invalid=True; break
                mark="".join(norm(cells[j]) for j in mi)
                mark=mark.replace("/","")
                if not re.fullmatch(r"[SJHB]*",mark): invalid=True; break
                riders.append({"car_no":int(car),"finish_text":norm(cells[fi]),"S":int("S" in mark),"J":int("J" in mark),"H":int("H" in mark),"B":int("B" in mark)})
            if not invalid and 3<=len(riders)<=9 and len({x["car_no"] for x in riders})==len(riders) and sum(x["B"] for x in riders)==1:
                return riders
    return []

def self_test():
    sample="<table><tr><th>着</th><th>車番</th><th>選手名</th><th>S/J H/B</th></tr><tr><td>1</td><td>4</td><td>A</td><td>ＪＨＢ</td></tr><tr><td>2</td><td>2</td><td>B</td><td>Ｓ</td></tr><tr><td>3</td><td>1</td><td>C</td><td></td></tr></table>"
    rows=parse_markers(BeautifulSoup(sample,"html.parser"))
    assert len(rows)==3 and rows[0]["H"]==rows[0]["B"]==1 and rows[2]["B"]==0
    assert not parse_markers(BeautifulSoup(sample.replace("ＪＨＢ",""),"html.parser"))
    assert not parse_markers(BeautifulSoup(sample.replace("S/J H/B","直近H/B"),"html.parser"))
    print("parser fixture tests passed")

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--month",default="202101")
    p.add_argument("--limit",type=int,default=3)
    p.add_argument("--output",default="output")
    a=p.parse_args()
    if not re.fullmatch(r"202[1-6](0[1-9]|1[0-2])",a.month) or not 1<=a.limit<=100:
        p.error("month 202101–202612, limit 1–100")
    self_test()
    out=Path(a.output);out.mkdir(parents=True,exist_ok=True)
    report={"month":a.month,"requested_limit":a.limit,"status":"incomplete","details":[],"errors":[],"score_status":"blocked by official robots.txt in previous run; not retried"}
    records=[]
    try:
        # January pilot links were independently opened, not guessed.
        urls=[]
        if a.month=="202101":
            urls=[BASE+"/kaisai/race/result/detail/202101/22/20210101/20210103/"+str(n) for n in (1,4,9)]
        else:
            cal=BASE+"/kaisai/"+a.month+"01"
            series=[x for x in links(get(cal),cal) if re.fullmatch(BASE+r"/kaisai/race/\d{6}/\d{2}/\d{8}/?",x)]
            for u in series:
                try:
                    days=[x for x in links(get(u),u) if re.fullmatch(BASE+r"/kaisai/race/result/\d{6}/\d{2}/\d{8}/"+a.month+r"\d{2}/?",x)]
                except AccessDenied: raise
                except Exception as e:
                    report["errors"].append({"url":u,"error":str(e)});continue
                for day in days:
                    try:
                        urls.extend(x for x in links(get(day),day) if re.fullmatch(BASE+r"/kaisai/race/result/detail/\d{6}/\d{2}/\d{8}/\d{8}/\d+/?",x))
                    except AccessDenied: raise
                    except Exception as e: report["errors"].append({"url":day,"error":str(e)})
                    if len(set(urls))>=a.limit: break
                if len(set(urls))>=a.limit: break
        for url in list(dict.fromkeys(urls))[:a.limit]:
            try:
                soup=get(url)
                rows=parse_markers(soup)
                # Do not mistake a login/challenge page or header-only page for actual results.
                report["details"].append({"url":url,"valid_riders":len(rows),"table_count":len(tables(soup)),"status":"verified_structure" if rows else "missing_or_unrecognized"})
                records.extend({"source_url":url,**r} for r in rows)
                print("DETAIL",url,"riders",len(rows),flush=True)
            except AccessDenied: raise
            except Exception as e: report["errors"].append({"url":url,"error":str(e)})
        valid=sum(x["valid_riders"]>0 for x in report["details"])
        report["verified_races"]=valid
        report["status"]="probe_collected" if valid==a.limit else "partial" if valid else "no_verified_marker_rows"
    except Exception as e:
        report["errors"].append({"error":str(e)})
        report["status"]="blocked"
    finally:
        (out/"probe.json").write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf-8")
        with (out/"marker_rows.csv").open("w",encoding="utf-8",newline="") as f:
            w=csv.DictWriter(f,fieldnames=["source_url","car_no","finish_text","S","J","H","B"])
            w.writeheader();w.writerows(records)
        print(json.dumps(report,ensure_ascii=False))
    if report["status"]!="probe_collected": raise SystemExit(1)

if __name__=="__main__": main()
