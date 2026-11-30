"""Collect bounded public-source probes for the paper's missing fields.
No credentials, proxy rotation, CAPTCHA solving, or inferred race points."""
import argparse, csv, json, re, time, urllib.robotparser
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

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--month",default="202101")
    p.add_argument("--limit",type=int,default=3)
    p.add_argument("--output",default="output")
    a=p.parse_args()
    if not re.fullmatch(r"202[1-6](0[1-9]|1[0-2])",a.month) or not 1<=a.limit<=100:
        p.error("month 202101–202612, limit 1–100")
    out=Path(a.output);out.mkdir(parents=True,exist_ok=True)
    report={"month":a.month,"requested_limit":a.limit,"status":"incomplete","details":[],"errors":[],"score_indexes":[]}
    try:
        # Index official score schedules; do not infer race-specific awarded points.
        for y in range(2021,2027):
            url=f"https://keirin.jp/pc/dfw/portal/guest/data/prize/{y}/{y}.html"
            try:
                s=get(url)
                rows=[]
                for link in s.select("a[href]"):
                    label=" ".join(link.stripped_strings)
                    if "概定番組" in label or "競走得点" in label:
                        rows.append({"label":label,"url":urljoin(url,link["href"])})
                report["score_indexes"].append({"year":y,"url":url,"links":rows})
            except AccessDenied as e:
                report["errors"].append({"url":url,"error":str(e)})
                break  # no further automated requests to the restricted host
            except Exception as e: report["errors"].append({"url":url,"error":str(e)})
        # Probe detail pages, starting with an independently verified 2021 example.
        seeds=[]
        if a.month=="202101":
            seeds=[BASE+"/kaisai/race/result/202101/36/20210108/20210110", BASE+"/kaisai/race/result/202101/75/20210121/20210124"]
        else:
            cal=BASE+"/kaisai/"+a.month+"01"
            series=[x for x in links(get(cal),cal) if re.fullmatch(BASE+r"/kaisai/race/\d{6}/\d{2}/\d{8}/?",x)]
            for u in series:
                seeds.extend(x for x in links(get(u),u) if re.fullmatch(BASE+r"/kaisai/race/result/\d{6}/\d{2}/\d{8}/"+a.month+r"\d{2}/?",x))
                if len(seeds)>=a.limit: break
        for day in sorted(set(seeds)):
            detail_urls=[x for x in links(get(day),day) if re.fullmatch(BASE+r"/kaisai/race/result/detail/\d{6}/\d{2}/\d{8}/\d{8}/\d+/?",x)]
            if a.month=="202101" and day.endswith("/20210124"):
                detail_urls=sorted(set(detail_urls+[BASE+"/kaisai/race/result/detail/202101/75/20210121/20210124/11"]))
            for url in detail_urls:
                if len(report["details"])>=a.limit: break
                try:
                    s=get(url)
                    ts=tables(s)
                    # Only record field presence and rows from race result tables.
                    candidates=[t for t in ts if any("H/B" in "".join(r).replace(" ","") or "S/J" in "".join(r).replace(" ","") for r in t["rows"])]
                    report["details"].append({"url":url,"table_count":len(ts),"marker_tables":len(candidates),"status":"candidate" if candidates else "missing","marker_headers":[r for t in candidates for r in t["rows"] if "H/B" in "".join(r).replace(" ","") or "S/J" in "".join(r).replace(" ","")],"marker_values":[cell for t in candidates for row in t["rows"] for cell in row if re.fullmatch(r"[SJHB]{1,4}",cell)]})
                except AccessDenied: raise
                except Exception as e: report["errors"].append({"url":url,"error":str(e)})
            if len(report["details"])>=a.limit: break
        report["status"]="probe_collected" if report["details"] and any(d["marker_tables"] for d in report["details"]) else "no_verified_marker_tables"
    except Exception as e:
        report["errors"].append({"error":str(e)})
        report["status"]="blocked"
    finally:
        (out/"probe.json").write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf-8")
        print(json.dumps({"status":report["status"],"detail_count":len(report["details"]),"score_index_count":len(report["score_indexes"]),"errors":report["errors"]},ensure_ascii=False))
    if report["status"]!="probe_collected": raise SystemExit(1)

if __name__=="__main__": main()
