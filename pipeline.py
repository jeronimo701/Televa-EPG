"""Disk-backed private XMLTV pipeline; no third-party feeds configured by default."""
import argparse, contextlib, gzip, hashlib, json, os, re, shutil, sqlite3, tempfile, time
from datetime import datetime,timedelta
from functools import lru_cache
from pathlib import Path
from urllib.request import Request,build_opener,HTTPRedirectHandler
from urllib.parse import urlsplit
from xml.parsers import expat
from xml.sax.saxutils import escape,quoteattr
from zoneinfo import ZoneInfo
M=1024**2; MAX_GZ=64*M; MAX_XML=512*M; MAX_RECORD=2*M
TZ=ZoneInfo("Europe/Moscow")
@lru_cache(maxsize=16384)
def ts(v):
    if not re.fullmatch(r"\d{14} [+-]\d{4}",v or ""):raise ValueError("missing or ambiguous timestamp")
    return int(datetime.strptime(v,"%Y%m%d%H%M%S %z").timestamp())
def dt(v):return datetime.fromtimestamp(v,TZ).isoformat()
def day_bounds(day):
    d=datetime.fromisoformat(day).replace(tzinfo=TZ)
    if d.time()!=datetime.min.time():raise ValueError("day must be YYYY-MM-DD")
    return tuple(int((d+timedelta(days=n)).timestamp()) for n in (-7,0,1,8))
def output_bounds(bounds,period):
    lo,today,tomorrow,hi=bounds
    return (today,tomorrow+12*3600) if period=="day" else (lo,hi)
def atom(path,data):
    fd,tmp=tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd,"wb") as f:f.write(data);f.flush();os.fsync(f.fileno())
        os.replace(tmp,path)
    finally:
        if os.path.exists(tmp):os.unlink(tmp)
def digest(path):
    h=hashlib.sha256()
    with path.open("rb") as f:
        for b in iter(lambda:f.read(M),b""):h.update(b)
    return h.hexdigest()
def query(db,q,args=()):return db.execute(q,args)
def setup(path):
    d=sqlite3.connect(path)
    d.executescript("""PRAGMA cache_size=-16384; PRAGMA temp_store=FILE; PRAGMA journal_mode=DELETE;
    CREATE TABLE raw_channels(id TEXT PRIMARY KEY,name TEXT,sig TEXT);
    CREATE TABLE raw_quarantine(id TEXT PRIMARY KEY);
    CREATE TABLE raw_rows(id TEXT,start INTEGER,stop INTEGER,full TEXT,lite TEXT);
    CREATE TABLE channels(id TEXT PRIMARY KEY,name TEXT);
    CREATE TABLE aliases(source TEXT,raw TEXT,id TEXT,PRIMARY KEY(source,raw));
    CREATE TABLE rows(id TEXT,start INTEGER,stop INTEGER,full TEXT,lite TEXT,source TEXT,PRIMARY KEY(id,start));
    CREATE INDEX rows_stop ON rows(id,stop);
    """)
    return d
class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):raise ValueError("redirect not authorized; configure final HTTPS endpoint")
def fetch(src,path,cfg):
    local=src.get("path")
    if local:
        f=Path(local).open("rb")
    else:
        url=src.get("url","");u=urlsplit(url)
        if u.scheme!="https" or u.username or u.password or u.fragment or url not in cfg.get("authorized_urls",[]):raise ValueError("URL not explicitly authorized")
        if src.get("permission") not in ("authorized","private_audit") or not src.get("rights_note"):raise ValueError("source rights not configured")
        f=build_opener(NoRedirect()).open(Request(url,headers={"Accept-Encoding":"identity","User-Agent":"Televa-EPG/0.2"}),timeout=20)
    n=0;t=time.monotonic()
    with f,path.open("wb") as out:
        while True:
            if time.monotonic()-t>180:raise TimeoutError("download elapsed limit")
            b=f.read(M)
            if not b:break
            n+=len(b)
            if n>MAX_XML:raise ValueError("input cap")
            out.write(b)
    with path.open("rb") as f:
        if f.read(2)==b"\x1f\x8b" and n>MAX_GZ:raise ValueError("compressed cap")
    return n
def read_source(db,path,bounds,factual_only=False):
    """Store one source in disk table; never store full XML document in memory."""
    db.execute("DELETE FROM raw_channels");db.execute("DELETE FROM raw_rows");db.execute("DELETE FROM raw_quarantine")
    lo,today,tomorrow,hi=bounds
    count=0;programme_records=0;invalid_programmes=0;invalid_timestamps=0;total_channels=0;missing_id=0;duplicate_same=0;duplicate_conflicting=0;raw=0;rows=0;min_start=None;max_stop=None;name=[];stack=[];attr={};full=[];lite=[];size=0;mode=None;capture=False;title_depth=0;title_seen=False
    def reject(*a):raise ValueError("entity forbidden")
    def dtd(n,s,p,i):
        if n!="tv" or i or p or s not in ("xmltv.dtd","http://xmltv.org/dtd/xmltv.dtd","https://xmltv.org/dtd/xmltv.dtd","https://epgx.net/xmltv.dtd","http://epg.it999.ru/xmltv.dtd"):raise ValueError("DTD rejected")
    x=expat.ParserCreate();x.StartDoctypeDeclHandler=dtd;x.EntityDeclHandler=reject;x.ExternalEntityRefHandler=reject;x.SetParamEntityParsing(expat.XML_PARAM_ENTITY_PARSING_NEVER)
    def append(lst,text):
        nonlocal size
        size+=len(text)
        if size>MAX_RECORD:raise ValueError("record cap")
        lst.append(text)
    def start(tag,a):
        nonlocal mode,attr,full,lite,name,capture,size,title_depth,title_seen
        stack.append(tag)
        if len(stack)>48 or len(a)>64:raise ValueError("XML nesting/attribute cap")
        if len(stack)==1 and tag!="tv":raise ValueError("not XMLTV")
        if len(stack)==2 and tag in ("channel","programme"):
            mode=tag;attr=a;full=[];lite=[];name=[];size=0;capture=False;title_depth=0;title_seen=False
            # outer programme attributes rebuilt with canonical id after merge
            return
        if mode:
            chunk="<"+tag+"".join(" "+k+"="+quoteattr(v) for k,v in a.items())+">"
            append(full,chunk)
            if mode=="channel" and len(stack)==3 and tag=="display-name" and not name:capture=True
            if mode=="programme" and len(stack)==3 and tag=="title":title_depth=3
            if title_depth:append(lite,chunk)
    def chars(v):
        nonlocal title_seen
        if mode:
            append(full,escape(v))
            if capture:append(name,v)
            if title_depth:
                append(lite,escape(v))
                if v.strip():title_seen=True
    def end(tag):
        nonlocal mode,capture,title_depth,count,programme_records,invalid_programmes,invalid_timestamps,total_channels,missing_id,duplicate_same,duplicate_conflicting,rows,min_start,max_stop
        if mode and len(stack)>2:
            append(full,"</"+tag+">")
            if title_depth:
                append(lite,"</"+tag+">")
                if len(stack)==title_depth:title_depth=0
            if mode=="channel" and len(stack)==3 and tag=="display-name":capture=False
        if mode=="channel" and len(stack)==2:
            i=attr.get("id")
            total_channels+=1;mode=None
            if total_channels>50000:raise ValueError("channel cap")
            if not i or not i.strip() or len(i)>512:
                missing_id+=1;stack.pop();return
            v="".join(name).strip()[:4096] or i
            if db.execute("SELECT 1 FROM raw_quarantine WHERE id=?",(i,)).fetchone():
                duplicate_conflicting+=1;stack.pop();return
            sig=hashlib.sha256("".join(full).encode()).hexdigest()
            prior=db.execute("SELECT name,sig FROM raw_channels WHERE id=?",(i,)).fetchone()
            if prior:
                if prior==(v,sig):duplicate_same+=1
                else:
                    duplicate_conflicting+=1
                    db.execute("INSERT INTO raw_quarantine VALUES(?)",(i,))
                    db.execute("DELETE FROM raw_channels WHERE id=?",(i,))
                    count-=1
                stack.pop();return
            db.execute("INSERT INTO raw_channels VALUES (?,?,?)",(i,v,sig));count+=1
        elif mode=="programme" and len(stack)==2:
            programme_records+=1
            i=attr.get("channel")
            try:a=ts(attr.get("start"));b=ts(attr.get("stop"))
            except ValueError:
                invalid_timestamps+=1;mode=None;stack.pop();return
            if b<=a or not title_seen:
                invalid_programmes+=1;mode=None;stack.pop();return
            if not i or not i.strip() or len(i)>512:i=""
            min_start=a if min_start is None else min(min_start,a);max_stop=b if max_stop is None else max(max_stop,b)
            if a<hi and b>lo:
                db.execute("INSERT INTO raw_rows VALUES(?,?,?,?,?)",(i,a,b,"".join(lite if factual_only else full),"".join(lite)));rows+=1
            mode=None
        stack.pop()
    x.StartElementHandler=start;x.EndElementHandler=end;x.CharacterDataHandler=chars
    with path.open("rb") as f:
        magic=f.read(2);f.seek(0)
        with (gzip.GzipFile(fileobj=f) if magic==b"\x1f\x8b" else f) as g:
            while b:=g.read(65536):
                raw+=len(b)
                if raw>MAX_XML:raise ValueError("decoded cap")
                x.Parse(b,False)
            x.Parse(b"",True)
    if not count or not rows:raise ValueError("empty coverage")
    quarantined=db.execute("SELECT COUNT(*) FROM raw_quarantine").fetchone()[0]
    unknown_rows=db.execute("SELECT COUNT(*) FROM raw_rows r LEFT JOIN raw_channels c USING(id) WHERE c.id IS NULL").fetchone()[0]
    # Source-level bounded quarantine, fail closed if data loss exceeds 2% or 500 records.
    bad_channels=missing_id+duplicate_conflicting
    if (invalid_programmes+invalid_timestamps)>1000 or (invalid_programmes+invalid_timestamps)/max(programme_records,1)>.005:
        raise ValueError("invalid programme threshold exceeded")
    if bad_channels>500 or bad_channels/max(total_channels,1)>0.02 or unknown_rows/max(rows,1)>0.02:
        raise ValueError("channel quarantine threshold exceeded")
    db.execute("DELETE FROM raw_rows WHERE id NOT IN (SELECT id FROM raw_channels)")
    rows-=unknown_rows
    if not count or not rows:raise ValueError("empty usable coverage")
    daily=db.execute("SELECT COUNT(DISTINCT id) FROM raw_rows WHERE start<? AND stop>?",(tomorrow,today)).fetchone()[0]
    if not daily:raise ValueError("no current day coverage")
    return {"channels":count,"rows":rows,"programme_records":programme_records,"invalid_programmes":invalid_programmes,"invalid_timestamps":invalid_timestamps,"channel_records":total_channels,"duplicate_same":duplicate_same,"duplicate_conflicting":duplicate_conflicting,"missing_id":missing_id,"quarantined_ids":quarantined,"quarantined_rows":unknown_rows,"day_channels":daily,"coverage_start":dt(min_start),"coverage_end":dt(max_stop),"decoded_bytes":raw}
def canonical(src,raw,cfg):
    return cfg.get("approved",{}).get(src["name"]+":"+raw,raw if src.get("base") else src.get("id_namespace",src["name"])+":"+raw)
def merge_source(db,src,cfg):
    for raw,name in db.execute("SELECT id,name FROM raw_channels ORDER BY id"):
        c=canonical(src,raw,cfg)
        db.execute("INSERT OR IGNORE INTO channels VALUES(?,?)",(c,name))
        db.execute("INSERT INTO aliases VALUES(?,?,?)",(src["name"],raw,c))
    rejected=0
    for raw,a,b,full,lite in db.execute("SELECT id,start,stop,full,lite FROM raw_rows ORDER BY id,start,stop"):
        c=canonical(src,raw,cfg)
        # Latest interval starting before stop is sufficient because accepted intervals never overlap.
        prior=db.execute("SELECT stop FROM rows WHERE id=? AND start<? ORDER BY start DESC LIMIT 1",(c,b)).fetchone()
        if prior and prior[0]>a:rejected+=1;continue
        db.execute("INSERT INTO rows VALUES(?,?,?,?,?,?)",(c,a,b,full,lite,src["name"]))
    db.commit()
    return rejected
def restore_archive(db,previous,bounds):
    if not previous:return 0
    lo,today,_,_=bounds;n=0
    with sqlite3.connect("file:"+str(previous)+"?mode=ro",uri=True) as old:
        # Do not resurrect channels missing from all current family snapshots.
        for i,a,b,full,lite,s in old.execute("SELECT id,start,stop,full,lite,source FROM rows WHERE start<? AND stop>? ORDER BY id,start",(today,lo)):
            if b>today or not db.execute("SELECT 1 FROM channels WHERE id=?",(i,)).fetchone():continue
            p=db.execute("SELECT stop FROM rows WHERE id=? AND start<? ORDER BY start DESC LIMIT 1",(i,b)).fetchone()
            if p and p[0]>a:continue
            db.execute("INSERT INTO rows VALUES(?,?,?,?,?,?)",(i,a,b,full,lite,"archive:"+s.removeprefix("archive:")));n+=1
    db.commit();return n
def output(db,path,period,kind,variant,bounds,cfg,max_gz):
    a,b=output_bounds(bounds,period)
    raw=0;rows=0
    with path.open("wb") as f,gzip.GzipFile(filename="",mode="wb",fileobj=f,mtime=0,compresslevel=6) as g:
        def put(s):
            nonlocal raw
            data=s.encode("utf-8");raw+=len(data)
            if raw>MAX_XML:raise ValueError("XML output cap")
            g.write(data)
            if f.tell()>max_gz:raise ValueError("gzip output cap")
        put('<?xml version="1.0" encoding="UTF-8"?><tv>')
        for i,name in db.execute("SELECT id,name FROM channels ORDER BY id"):
            put("<channel id="+quoteattr(i)+"><display-name>"+escape(name)+"</display-name>")
            logo=None if cfg.get("factual_only") else cfg.get("logo_links",{}).get(i,{}).get(kind)
            if logo:
                if urlsplit(logo).scheme!="https":raise ValueError("logo URL must be HTTPS")
                put("<icon src="+quoteattr(logo)+"/>")
            put("</channel>")
        col="lite" if variant=="lite" else "full"
        for i,t,u,body in db.execute("SELECT id,start,stop,"+col+" FROM rows WHERE start<? AND stop>? ORDER BY id,start",(b,a)):
            ftime=lambda n:datetime.fromtimestamp(n,TZ).strftime("%Y%m%d%H%M%S %z")
            put("<programme channel="+quoteattr(i)+" start="+quoteattr(ftime(t))+" stop="+quoteattr(ftime(u))+">"+body+"</programme>");rows+=1
        put("</tv>")
    size=path.stat().st_size
    if size>max_gz:raise ValueError("gzip final cap")
    return {"xml":raw,"gzip":size,"programmes":rows,"target_exceeded":size>50*M,"sha256":digest(path)}
def _main(cfg,out,day,max_gz=MAX_GZ):
    bounds=day_bounds(day);out.mkdir(parents=True,exist_ok=True)
    cache=out/"private-cache";cache.mkdir(exist_ok=True)
    stage=Path(tempfile.mkdtemp(prefix="generation-",dir=out))
    db=setup(stage/"private.sqlite")
    report={"private_factual_audit":bool(cfg.get("factual_only")),"date":day,"window":[dt(bounds[0]),dt(bounds[3])],"sources":[],"sizes":{},"rejected":0}
    previous=None;oldreport={}
    try:
        pointer=out/"current.json"
        if pointer.exists():
            gen=json.loads(pointer.read_text())["generation"]
            if not re.fullmatch(r"generation-[a-z0-9_]+",gen):raise ValueError("invalid prior generation")
            previous=out/gen/"private.sqlite";oldreport=json.loads((previous.parent/"report.json").read_text())
        families={}
        for s in cfg["sources"]:
            if not re.fullmatch(r"[a-z0-9_-]+",s["name"]):raise ValueError("invalid source name")
            if s["name"] in ("epgpw","epg-pw") or "epg.pw" in s.get("url","").lower():raise ValueError("EPG.PW is excluded")
            if s.get("permission") not in ("synthetic","authorized","private_audit") or (s.get("permission")!="synthetic" and not s.get("rights_note")):raise ValueError("explicit authorization required")
            if s.get("permission")=="private_audit" and not cfg.get("factual_only"):raise ValueError("private audit requires factual-only mode")
            families.setdefault(s["family"],[]).append(s)
        active=set()
        for family,members in families.items():
            chosen=None
            # Fresh alternatives first; only then use cached last-good.
            for attempt in ("fresh","cached"):
                for src in members:
                    n=src["name"];meta=cache/(n+".json")
                    tmp=None
                    try:
                        prior=json.loads(meta.read_text()) if meta.exists() else {}
                        if attempt=="fresh":
                            fd,tmp0=tempfile.mkstemp(dir=cache);os.close(fd);tmp=Path(tmp0)
                            size=fetch(src,tmp,cfg);sha=digest(tmp);stats=read_source(db,tmp,bounds,cfg.get("factual_only",False))
                            if prior and stats["channels"]<0.8*prior["stats"]["channels"]:raise ValueError("channel coverage dropped by >20%")
                            if prior and stats["day_channels"]<0.8*prior["stats"]["day_channels"]:raise ValueError("day coverage dropped by >20%")
                            saved=cache/(n+"-"+sha+".input")
                            os.replace(tmp,saved);tmp=None
                            prior={"sha256":sha,"last_success":datetime.now(TZ).isoformat(),"bytes":size,"stats":stats}
                            atom(meta,json.dumps(prior).encode())
                        else:
                            if not prior:raise ValueError("no cached snapshot")
                            if datetime.now(TZ)-datetime.fromisoformat(prior["last_success"])>timedelta(hours=cfg.get("max_stale_hours",48)):raise ValueError("cached snapshot expired")
                            sha=prior["sha256"]
                            if not re.fullmatch(r"[a-f0-9]{64}",sha):raise ValueError("invalid checksum")
                            saved=cache/(n+"-"+sha+".input")
                            if digest(saved)!=sha:raise ValueError("cache checksum mismatch")
                            stats=read_source(db,saved,bounds,cfg.get("factual_only",False))
                        db.commit()
                        chosen=(src,stats,prior,attempt);break
                    except (OSError,ValueError,expat.ExpatError,sqlite3.IntegrityError) as e:
                        db.rollback();report["sources"].append({"source":n,"family":family,"attempt":attempt,"status":"failed","reason":type(e).__name__})
                    finally:
                        if tmp and tmp.exists():tmp.unlink()
                if chosen:break
            if chosen:
                src,stats,prior,attempt=chosen
                report["rejected"]+=merge_source(db,src,cfg);active.add(family)
                report["sources"].append({"source":src["name"],"family":family,"status":attempt,"last_success":prior["last_success"],"sha256":prior["sha256"],"bytes":prior["bytes"],**stats})
        required=set(cfg["required_families"])|set(oldreport.get("active_families",[]))
        if not required or not required<=active:raise ValueError("required/previous family unavailable; keeping last good output")
        report["active_families"]=sorted(active)
        report["restored_archive_rows"]=restore_archive(db,previous,bounds)
        report["channels"]=db.execute("SELECT COUNT(*) FROM channels").fetchone()[0]
        if oldreport.get("channels",0)*0.8>report["channels"]:raise ValueError("global channel coverage drop")
        report["day_channels"]=db.execute("SELECT COUNT(DISTINCT id) FROM rows WHERE start<? AND stop>?",(bounds[2],bounds[1])).fetchone()[0]
        report["alias_conflicts"]=db.execute("SELECT COUNT(*) FROM (SELECT raw FROM aliases GROUP BY raw HAVING COUNT(DISTINCT id)>1)").fetchone()[0]
        aliases={"namespaced":{},"raw":{}}
        for n,r,i in db.execute("SELECT source,raw,id FROM aliases ORDER BY source,raw"):aliases["namespaced"][n+":"+r]=i
        for r,i in db.execute("SELECT raw,MIN(id) FROM aliases GROUP BY raw HAVING COUNT(DISTINCT id)=1"):aliases["raw"][r]=i
        (stage/"aliases.json").write_text(json.dumps(aliases,ensure_ascii=False,sort_keys=True))
        # Optional dedup of explicitly supplied local PNG bytes. Never fetch logo author images.
        logo_dir=stage/"logos";logo_dir.mkdir()
        for i,kinds in ({} if cfg.get("factual_only") else cfg.get("local_logos",{})).items():
            for kind,p in kinds.items():
                p=Path(p)
                if p.stat().st_size>8*M:raise ValueError("logo cap")
                data=p.read_bytes()
                if not data.startswith(b"\x89PNG\r\n\x1a\n"):raise ValueError("PNG required")
                h=hashlib.sha256(data).hexdigest();target=logo_dir/(h+".png")
                if not target.exists():target.write_bytes(data)
                cfg.setdefault("logo_links",{}).setdefault(i,{})[kind]=cfg["logo_base"].rstrip("/")+"/"+h+".png"
        for period in ("day","week"):
            for kind in ("square","rect"):
                for v in (("lite",) if cfg.get("factual_only") else ("standard","lite")):
                    key=f"{period}-{kind}"+("-lite" if v=="lite" else "")+".xml.gz"
                    report["sizes"][key]=output(db,stage/key,period,kind,v,bounds,cfg,max_gz)
        # Private DB retains only merged schedule, not redundant source scratch.
        db.execute("DELETE FROM raw_channels");db.execute("DELETE FROM raw_rows");db.execute("DELETE FROM raw_quarantine");db.commit();db.execute("VACUUM")
        db.close()
        report["generated_at"]=datetime.now(TZ).isoformat()
        (stage/"report.json").write_text(json.dumps(report,indent=2,ensure_ascii=False,sort_keys=True))
        lines=["# Televa-EPG status","",f"Last successful generation: {report['generated_at']}",f"Channels: {report['channels']}; today with programme: {report['day_channels']}", "", "| File | gzip bytes | XML bytes | Programmes |","|---|---:|---:|---:|"]
        for k,v in sorted(report["sizes"].items()):lines.append(f"| {k} | {v['gzip']} | {v['xml']} | {v['programmes']} |")
        lines+=["","## Sources","","| Source | Status | Last success | Channels | Range |","|---|---|---|---:|---|"]
        for r in report["sources"]:
            lines.append(f"| {r['source']} | {r['status']} | {r.get('last_success','—')} | {r.get('channels','—')} | {r.get('coverage_start','—')} .. {r.get('coverage_end','—')} |")
        (stage/"STATUS.md").write_text("\n".join(lines)+"\n")
        atom(pointer,json.dumps({"generation":stage.name},sort_keys=True).encode())
        return report
    except BaseException:
        db.close();shutil.rmtree(stage);raise
def main(cfg,out,day,max_gz=MAX_GZ):
    out.mkdir(parents=True,exist_ok=True)
    lock=out/".run.lock"
    try:fd=os.open(lock,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600)
    except FileExistsError:raise ValueError("another run holds the lock; inspect stale lock before manual removal") from None
    try:
        with os.fdopen(fd,"w") as f:f.write(str(os.getpid()))
        return _main(cfg,out,day,max_gz)
    finally:lock.unlink()
if __name__=="__main__":
    ap=argparse.ArgumentParser();ap.add_argument("config",type=Path);ap.add_argument("output",type=Path);ap.add_argument("--day",default=datetime.now(TZ).date().isoformat());a=ap.parse_args()
    print(json.dumps(main(json.loads(a.config.read_text()),a.output,a.day),ensure_ascii=False))
