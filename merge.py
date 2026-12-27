"""Offline-only original XMLTV prototype. All input paths are explicitly local."""
import argparse, bisect, gzip, hashlib, io, json, os, re, shutil, tempfile
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo
from xml.etree import ElementTree as ET
CAP_GZ=64*1024**2
CAP_XML=512*1024**2
TARGET=50*1024**2
MOSCOW=ZoneInfo("Europe/Moscow")
def stamp(s):
    if not re.fullmatch(r"\d{14} [+-]\d{4}",s or ""): raise ValueError("ambiguous timestamp")
    return datetime.strptime(s,"%Y%m%d%H%M%S %z")
def bounded(path):
    if path.stat().st_size>CAP_XML: raise ValueError("input size cap")
    with path.open("rb") as f:
        magic=f.read(2);f.seek(0)
        if magic==b"\x1f\x8b" and path.stat().st_size>CAP_GZ:raise ValueError("input compressed cap")
        with (gzip.GzipFile(fileobj=f) if magic==b"\x1f\x8b" else f) as g:
            data=g.read(CAP_XML+1)
    if len(data)>CAP_XML: raise ValueError("input XML cap")
    data.decode("utf-8")
    if b"\x00" in data or re.search(br"<!\s*(DOCTYPE|ENTITY)",data,re.I): raise ValueError("DTD/entities/UTF16 not allowed")
    root=ET.fromstring(data)
    if root.tag!="tv": raise ValueError("not XMLTV")
    return root
def valid_feed(path):
    root=bounded(path)
    ids=set()
    for c in root.findall("channel"):
        i=c.get("id")
        if not i or i in ids: raise ValueError("duplicate/empty channel id")
        ids.add(i)
    if not ids or not root.findall("programme"): raise ValueError("empty feed")
    for p in root.findall("programme"):
        if p.get("channel") not in ids or stamp(p.get("stop"))<=stamp(p.get("start")) or not p.findtext("title"): raise ValueError("invalid programme")
    return root
def write_atomic(path,data):
    fd,tmp=tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd,"wb") as f: f.write(data); f.flush(); os.fsync(f.fileno())
        os.replace(tmp,path)
    finally:
        if os.path.exists(tmp):os.unlink(tmp)
def blob(path):
    if path.stat().st_size>8*1024**2: raise ValueError("logo too large")
    data=path.read_bytes()
    # Only PNG signature accepted by this local-byte dedup prototype; no image rendering.
    if not data.startswith(b"\x89PNG\r\n\x1a\n"):raise ValueError("not PNG")
    return hashlib.sha256(data).hexdigest(),data
def run(cfg, out, day, cap=CAP_GZ):
    out.mkdir(parents=True,exist_ok=True); cache=out/"cache";cache.mkdir(exist_ok=True)
    begin=datetime.combine(day,datetime.min.time(),MOSCOW); lo=begin-timedelta(days=7); hi=begin+timedelta(days=8)
    catalog={}; schedule={}; aliases={}; report={"sources":[],"overlap_rejected":0,"name_review":[],"raw_alias_conflicts":{},"logo_missing":[],"sizes":{}}
    families=set(); available={}
    for src in cfg["sources"]:
        name=src["name"]; fam=src["family"]
        if not re.fullmatch(r"[a-z0-9_-]+",name):raise ValueError("invalid source name")
        if name=="epg-pw" or src.get("permission")!="synthetic":raise ValueError("prototype accepts synthetic inputs only")
        if fam in families:continue
        path=Path(src["path"]); cached=cache/(name+".xml")
        try:
            root=valid_feed(path)
            # Reject a syntactically valid feed with no current-window events.
            if not any(stamp(p.get("start"))<hi and stamp(p.get("stop"))>begin for p in root.findall("programme")):raise ValueError("stale feed")
            write_atomic(cached,ET.tostring(root,encoding="utf-8")); status="fresh"
        except (OSError,ValueError,ET.ParseError) as e:
            try:root=valid_feed(cached);status="last-good"
            except (OSError,ValueError,ET.ParseError):
                report["sources"].append({"name":name,"status":"failed"});continue
        families.add(fam);available[name]=root;report["sources"].append({"name":name,"status":status,"last_success":datetime.fromtimestamp(cached.stat().st_mtime,MOSCOW).isoformat(),"channels":len(root.findall("channel")),"programmes":len(root.findall("programme")),"coverage_start":min(stamp(p.get("start")) for p in root.findall("programme")).isoformat(),"coverage_end":max(stamp(p.get("stop")) for p in root.findall("programme")).isoformat(),"cache_bytes":cached.stat().st_size})
    if not available or not cfg["required_families"] or not set(cfg["required_families"])<=families:raise ValueError("required family unavailable; keep current")
    rawids={}
    for src in cfg["sources"]:
        name=src["name"]
        if name not in available:continue
        root=available[name]
        for c in root.findall("channel"):
            raw=c.get("id"); ns=name+":"+raw
            canonical=cfg.get("approved",{}).get(ns,raw if src.get("base") else ns)
            aliases[ns]=canonical;rawids.setdefault(raw,set()).add(canonical)
            title=c.findtext("display-name") or raw
            if canonical not in catalog:catalog[canonical]=title;schedule[canonical]=[]
            for other,v in catalog.items():
                if canonical!=other and title.casefold().strip()==v.casefold().strip():
                    report["name_review"].append([canonical,other])
        for p in sorted(root.findall("programme"),key=lambda p:stamp(p.get("start"))):
            start,stop=stamp(p.get("start")),stamp(p.get("stop"))
            if start>=hi or stop<=lo:continue
            canonical=aliases[name+":"+p.get("channel")]
            rows=schedule[canonical]
            i=bisect.bisect_left(rows,start,key=lambda v:v[0])
            if (i and rows[i-1][1]>start) or (i<len(rows) and rows[i][0]<stop):
                report["overlap_rejected"]+=1;continue
            p.set("channel",canonical);rows.insert(i,(start,stop,p))
    for raw,ids in rawids.items():
        if len(ids)==1:aliases.setdefault(raw,next(iter(ids)))
        else:report["raw_alias_conflicts"][raw]=sorted(ids)
    staging=Path(tempfile.mkdtemp(prefix="generation-",dir=out))
    try:
        logos=staging/"logos";logos.mkdir()
        mapping={}
        for canonical,kinds in cfg.get("logos",{}).items():
            for kind,path in kinds.items():
                if canonical not in catalog or kind not in ("square","rect"):raise ValueError("bad logo mapping")
                h,data=blob(Path(path));p=logos/(h+".png")
                if not p.exists():p.write_bytes(data)
                mapping[(canonical,kind)]=h
        for period,a,b in [("day",begin,begin+timedelta(days=1,hours=12)),("week",lo,hi)]:
            for kind in ("square","rect"):
                tv=ET.Element("tv")
                for canonical,title in sorted(catalog.items()):
                    c=ET.SubElement(tv,"channel",id=canonical);ET.SubElement(c,"display-name").text=title
                    h=mapping.get((canonical,kind))
                    if h:ET.SubElement(c,"icon",src=cfg["logo_base"].rstrip("/")+"/"+h+".png")
                    else:report["logo_missing"].append([canonical,kind])
                for canonical,rows in sorted(schedule.items()):
                    for start,stop,p in rows:
                        if start<b and stop>a:tv.append(p)
                data=ET.tostring(tv,encoding="utf-8",xml_declaration=True); packed=gzip.compress(data,mtime=0)
                key=f"{period}-{kind}.xml.gz"
                report["sizes"][key]={"xml":len(data),"gzip":len(packed),"target_exceeded":len(packed)>TARGET}
                if len(data)>CAP_XML or len(packed)>cap:raise ValueError("output cap exceeded: "+key)
                (staging/key).write_bytes(packed)
                # Same canonical rows, no programme descriptions or artwork.
                lite=ET.Element("tv")
                for c in tv.findall("channel"):lite.append(c)
                for prog in tv.findall("programme"):
                    q=ET.SubElement(lite,"programme",{k:prog.get(k) for k in ("channel","start","stop")})
                    for title in prog.findall("title"):q.append(title)
                ldata=ET.tostring(lite,encoding="utf-8",xml_declaration=True);lpacked=gzip.compress(ldata,mtime=0)
                lkey=f"{period}-{kind}-lite.xml.gz"
                report["sizes"][lkey]={"xml":len(ldata),"gzip":len(lpacked),"target_exceeded":len(lpacked)>TARGET}
                if len(ldata)>CAP_XML or len(lpacked)>cap:raise ValueError("output cap exceeded: "+lkey)
                (staging/lkey).write_bytes(lpacked)
        report["channels"]=len(catalog)
        report["generated_at"]=datetime.now(MOSCOW).isoformat()
        report["window"]=[lo.isoformat(),hi.isoformat()]
        (staging/"aliases.json").write_text(json.dumps(aliases,ensure_ascii=False),encoding="utf-8")
        (staging/"report.json").write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf-8")
        write_atomic(out/"current.json",json.dumps({"generation":staging.name}).encode())
    except BaseException:
        shutil.rmtree(staging);raise
    return report
if __name__=="__main__":
    ap=argparse.ArgumentParser();ap.add_argument("config",type=Path);ap.add_argument("output",type=Path);ap.add_argument("--day",type=lambda s:datetime.strptime(s,"%Y-%m-%d").date(),default=datetime.now(MOSCOW).date());a=ap.parse_args()
    print(json.dumps(run(json.loads(a.config.read_text()),a.output,a.day),ensure_ascii=False))
