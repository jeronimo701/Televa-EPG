import os, re, json, time, subprocess, tempfile, pathlib, concurrent.futures, hashlib, datetime, sys, shutil
import scoped
P=pathlib.Path
start=time.monotonic()
report={"started_utc":datetime.datetime.now(datetime.timezone.utc).isoformat(),"mode":"manual count-only diagnostic, no XML outputs or programme records in report","fetches":{},"timings":{}}
def checkpoint(): P("control-report.json").write_text(json.dumps(report,ensure_ascii=False,indent=2))
def elapsed(t):return round(time.monotonic()-t,3)
with tempfile.TemporaryDirectory(prefix="televa-1800-") as tmp:
    tmp=P(tmp)
    def fetch(n,url,cap):
        t=time.monotonic();p=tmp/(n+".input")
        try:
            r=subprocess.run(["curl","-sS","--proto",("=http" if url=="http://cdn.epg.one/epg2.xml.gz" else "=https"),"--connect-timeout","15","--max-time","120","--max-filesize",str(cap),"--retry","0","--header","Accept-Encoding: identity","--user-agent","Televa-EPG private schedule audit","--output",str(p),"--write-out","%{http_code} %{size_download} %{time_total} %{redirect_url}",url],capture_output=True,text=True,timeout=125)
            parts=r.stdout.split()
            status=int(parts[0]) if parts and parts[0].isdigit() else 0
            result={"seconds":elapsed(t),"status":status,"curl_exit":r.returncode,"bytes":p.stat().st_size if p.exists() else 0}
            if status in (301,302,303,307,308) and len(parts)>3:result["redirect"]="allowed official redirect" if parts[3]=="http://cdn.epg.one/epg2.xml.gz" else "not allowed"
            if r.returncode or status!=200:
                result["error"]="curl request failed"
                p.unlink(missing_ok=True)
            else:result["sha256"]=hashlib.sha256(p.read_bytes()).hexdigest()
        except Exception as e:
            result={"seconds":elapsed(t),"status":0,"error":type(e).__name__};p.unlink(missing_ok=True)
        print(n,json.dumps(result),flush=True)
        return n,p,result
    jobs=[("EPG.One","https://cdn.epg.one/epg2.xml.gz",64<<20),("EPGX","https://epgx.net/epg.xml.gz",64<<20),("AnZo","https://veranzo.ru/other/epg.xml.gz",64<<20),("Jeronimo","https://raw.githubusercontent.com/jeronimo701/tv-channels-list/main/channels.m3u",4<<20),("Briaks01","https://raw.githubusercontent.com/Briaks01/tv-channels-list/main/channels.m3u",4<<20),("Loganet-M3U","https://raw.githubusercontent.com/loganettv/playlists/main/all.m3u",4<<20)]
    t=time.monotonic();paths={}
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as ex:
        futures={ex.submit(fetch,*j) for j in jobs}
        for f in concurrent.futures.as_completed(futures):
            n,p,result=f.result();paths[n]=p;report["fetches"][n]=result;checkpoint()
        if report["fetches"]["EPG.One"].get("redirect")=="allowed official redirect":
            n,p,result=ex.submit(fetch,"EPG.One-HTTP","http://cdn.epg.one/epg2.xml.gz",64<<20).result();report["fetches"][n]=result;paths["EPG.One"]=p;checkpoint()
        if report["fetches"]["EPGX"]["status"] not in (200,429) or (report["fetches"]["EPGX"]["status"]==200 and not paths["EPGX"].exists()):
            n,p,result=ex.submit(fetch,"Loganet-fallback","https://doas.top/epg.xml.gz",64<<20).result();paths[n]=p;report["fetches"][n]=result;checkpoint()
    report["timings"]["parallel_fetch_seconds"]=elapsed(t);checkpoint()
    print("fetch phase",report["timings"],flush=True)
    if not paths["EPG.One"].exists():
        report["blocker"]="Primary full EPG.One unavailable; no substitute or synthetic result; previous generation unchanged"
        report["timings"]["total_seconds"]=elapsed(start);checkpoint();sys.exit(2)
    def meta(n):
        p=paths[n]
        if not p.exists():return []
        req=[]
        with p.open(encoding="utf-8-sig",errors="replace") as f:
            for line in f:
                if not line.startswith("#EXTINF:"):continue
                attrs=dict(re.findall(r'([\w-]+)="([^"]*)"',line))
                display=line.rstrip().rsplit(",",1)[-1]
                req.append({"id":attrs.get("tvg-id",""),"name":attrs.get("tvg-name",""),"display":display,"playlist":n})
        p.unlink()
        return req
    requests=[r for n in ("Jeronimo","Briaks01","Loganet-M3U") for r in meta(n)]
    report["request_counts"]={n:sum(r["playlist"]==n for r in requests) for n in ("Jeronimo","Briaks01","Loganet-M3U")}
    src=[]
    for n,base,family,hosts,shape in [("EPG.One",True,"base",["epg.one","cdn.epg.one","ru.epg.one","epg.it999.ru","it999.ru"],"rect"),("EPGX",False,"epgx-family",["abc.doas.top"],"unknown"),("Loganet-fallback",False,"epgx-family",["abc.doas.top"],"unknown"),("AnZo",False,"anzo",["veranzo.ru"],"unknown")]:
        if n in paths and paths[n].exists():src.append({"name":n,"base":base,"family":family,"path":str(paths[n]),"permission":"private_audit","icon_hosts":hosts,"icon_shape":shape})
    cfg={"sources":src,"requests":requests,"day":datetime.datetime.now(scoped.TZ).date().isoformat(),"logo_mode":"source_declared"}
    for fn,category in [("read_source","parse"),("channel_meta","metadata_parse"),("insert_primary","merge"),("insert_gaps","merge"),("match_requests","match"),("measure","compress_validate")]:
        def wrap(old,cat,fn):
            def inner(*args,**kwargs):
                t=time.monotonic()
                try:return old(*args,**kwargs)
                finally:
                    duration=elapsed(t)
                    report["timings"].setdefault(cat+"_seconds",[]).append(duration)
                    print(fn,duration,flush=True);checkpoint()
            return inner
        setattr(scoped,fn,wrap(getattr(scoped,fn),category,fn))
    t=time.monotonic()
    try:
        result=scoped.run(cfg);result.pop("sidecar",None);report["result"]=result
        report["complete_input_set"]=len(src)==3 and all(report["request_counts"].values())
    except Exception as e:
        report["blocker"]=type(e).__name__+" (details suppressed to avoid source record disclosure)"
        sys.exit(3)
    finally:
        report["timings"]["build_seconds"]=elapsed(t);report["timings"]["total_seconds"]=elapsed(start);checkpoint()
