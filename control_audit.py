"""Manual aggregate-only GitHub control. No EPG payloads or logo bytes are retained or uploaded."""
import concurrent.futures as cf, datetime, hashlib, json, re, subprocess, tempfile, time
from pathlib import Path
import scoped

ARCHIVE_CAP=64*1024**2
M3U_CAP=4*1024**2
OFFICIAL={
 "EPG.One":("https://cdn.epg.one/epg2.xml.gz","http://cdn.epg.one/epg2.xml.gz"),
 "EPG.One-square":("https://cdn.epg.one/epg.xml.gz","http://cdn.epg.one/epg.xml.gz")
}
JOBS=[
 ("EPG.One","https://cdn.epg.one/epg2.xml.gz",ARCHIVE_CAP),
 ("EPG.One-square","https://epg.one/epg.xml.gz",ARCHIVE_CAP),
 ("EPGX","https://epgx.net/epg.xml.gz",ARCHIVE_CAP),
 ("AnZo","https://veranzo.ru/other/epg.xml.gz",ARCHIVE_CAP),
 ("Jeronimo","https://raw.githubusercontent.com/jeronimo701/tv-channels-list/main/channels.m3u",M3U_CAP),
 ("Briaks01","https://raw.githubusercontent.com/Briaks01/tv-channels-list/main/channels.m3u",M3U_CAP),
 ("Loganet-M3U","https://raw.githubusercontent.com/loganettv/playlists/main/all.m3u",M3U_CAP)]
BASE_ICON_HOSTS=["epg.one","cdn.epg.one","ru.epg.one","epg.it999.ru","it999.ru"]
def sec(t):return round(time.monotonic()-t,3)
def fetch(tmp,n,url,cap):
    t=time.monotonic();p=tmp/(n+".input")
    try:
        proto="=http" if url in (OFFICIAL["EPG.One"][1],OFFICIAL["EPG.One-square"][1]) else "=https"
        r=subprocess.run(["curl","-sS","--proto",proto,"--connect-timeout","15","--max-time","120","--max-filesize",str(cap),"--retry","0","--header","Accept-Encoding: identity","--user-agent","Televa-EPG private metadata control","--output",str(p),"--write-out","%{http_code} %{redirect_url}",url],capture_output=True,text=True,timeout=125)
        parts=r.stdout.split();status=int(parts[0]) if parts and parts[0].isdigit() else 0
        result={"seconds":sec(t),"status":status,"curl_exit":r.returncode,"bytes":p.stat().st_size if p.exists() else 0}
        if status in (301,302,303,307,308) and len(parts)>1:
            if parts[1] in OFFICIAL.get(n,()) and parts[1]!=url:result["redirect_target"]=parts[1]
            else:result["redirect"]="not allowed"
        if r.returncode or status!=200:p.unlink(missing_ok=True)
        else:
            if cap==ARCHIVE_CAP:
                with p.open("rb") as f:valid=f.read(2)==b"\x1f\x8b"
                if not valid:result["invalid"]="not gzip";p.unlink()
            if p.exists():
                h=hashlib.sha256()
                with p.open("rb") as f:
                    for b in iter(lambda:f.read(1024**2),b""):h.update(b)
                result["sha256"]=h.hexdigest()
    except Exception as e:
        result={"seconds":sec(t),"status":0,"error":type(e).__name__};p.unlink(missing_ok=True)
    print(n,json.dumps(result,ensure_ascii=False),flush=True)
    return n,p,result

def main(release_output=None):
    start=time.monotonic()
    report={"started_utc":datetime.datetime.now(datetime.timezone.utc).isoformat(),"mode":"real count-only; square metadata only; HEAD sample; no XML or logo output", "fetches":{},"timings":{}}
    def save():Path("control-report.json").write_text(json.dumps(report,ensure_ascii=False,indent=2))
    try:
      with tempfile.TemporaryDirectory(prefix="televa-control-") as d:
        tmp=Path(d);paths={};t=time.monotonic()
        def record(n,p,r):paths[n]=p;report["fetches"][n]=r;save()
        with cf.ThreadPoolExecutor(max_workers=2) as ex:
            for future in cf.as_completed([ex.submit(fetch,tmp,*j) for j in JOBS]):record(*future.result())
            for n in OFFICIAL:
                target=report["fetches"][n].get("redirect_target")
                if target:
                    _,p,r=ex.submit(fetch,tmp,n+"-CDN",target,ARCHIVE_CAP).result();paths[n]=p;report["fetches"][n+"-CDN"]=r;save()
            if not paths["EPGX"].exists() and report["fetches"]["EPGX"]["status"]!=429:record(*ex.submit(fetch,tmp,"Loganet-fallback","https://doas.top/epg.xml.gz",ARCHIVE_CAP).result())
        report["timings"]["parallel_fetch_seconds"]=sec(t);save()
        if not paths["EPG.One"].exists():report["blocker"]="primary unavailable";return 2
        def meta(n):
            p=paths[n];req=[]
            if p.exists():
                with p.open(encoding="utf-8-sig",errors="replace") as f:
                    for line in f:
                        if not line.startswith("#EXTINF:"):continue
                        attrs=dict(re.findall(r'([\w-]+)="([^"]*)"',line))
                        req.append({"id":attrs.get("tvg-id",""),"name":attrs.get("tvg-name",""),"display":line.rstrip().rsplit(",",1)[-1],"playlist":n})
                p.unlink()
            return req
        req=[r for n in ("Jeronimo","Briaks01","Loganet-M3U") for r in meta(n)]
        report["request_counts"]={n:sum(r["playlist"]==n for r in req) for n in ("Jeronimo","Briaks01","Loganet-M3U")}
        src=[]
        for n,base,family,hosts,shape in [("EPG.One",True,"base",BASE_ICON_HOSTS,"rect"),("EPGX",False,"epgx-family",["abc.doas.top"],"unknown"),("Loganet-fallback",False,"epgx-family",["abc.doas.top"],"unknown"),("AnZo",False,"anzo",["veranzo.ru"],"unknown")]:
            if n in paths and paths[n].exists():src.append({"name":n,"base":base,"family":family,"path":str(paths[n]),"permission":"private_audit","icon_hosts":hosts,"icon_shape":shape})
        square=[]
        if paths["EPG.One-square"].exists():square=[{"name":"EPG.One-square","path":str(paths["EPG.One-square"]),"permission":"private_audit","icon_hosts":BASE_ICON_HOSTS,"icon_shape":"square"}]
        cfg={"sources":src,"logo_sources":square,"requests":req,"day":datetime.datetime.now(scoped.TZ).date().isoformat(),"logo_mode":"source_declared","probe_logo_sample":True}
        for name,category in [("read_source","parse"),("channel_meta","metadata_parse"),("insert_primary","merge"),("insert_gaps","merge"),("match_requests","match"),("measure","compress_validate")]:
            def wrap(old,cat,fn):
                def inner(*a,**kw):
                    m=time.monotonic()
                    try:return old(*a,**kw)
                    finally:
                        elapsed=sec(m);report["timings"].setdefault(cat+"_seconds",[]).append(elapsed);print(fn,elapsed,flush=True);save()
                return inner
            setattr(scoped,name,wrap(getattr(scoped,name),category,name))
        if release_output is not None:
            if len(src)!=3 or not all(report["request_counts"].values()) or not square:
                report["blocker"]="incomplete publication input set";return 3
            for source in src+square:
                source["permission"]="authorized"
                source["rights_note"]="Owner confirmed provider permission for public merged XMLTV including descriptions and source logo URLs."
            cfg["allow_source_declared_links"]=True
            cfg["public_sanitize_links"]=True
        t=time.monotonic()
        try:
            result=scoped.run(cfg,release_output);result.pop("sidecar",None);report["result"]=result
            report["complete_input_set"]=len(src)==3 and all(report["request_counts"].values())
            report["square_metadata_available"]=bool(square)
            if release_output is not None and result["all_variants_within_caps"]:
                import release_publication
                release_publication.prepare(release_output,cfg["day"],report)
            return 0 if result["all_variants_within_caps"] and report["complete_input_set"] and square else 3
        finally:report["timings"]["build_seconds"]=sec(t)
    except Exception as e:
        report["blocker"]=type(e).__name__+" (record details suppressed)";return 4
    finally:report["timings"]["total_seconds"]=sec(start);save()
if __name__=="__main__":
    import argparse
    ap=argparse.ArgumentParser()
    ap.add_argument("--release-output",type=Path)
    ap.add_argument("--confirmed-publication-rights",action="store_true")
    a=ap.parse_args()
    if (a.release_output is not None)!=a.confirmed_publication_rights:ap.error("publication output requires explicit source-rights confirmation")
    raise SystemExit(main(a.release_output))
