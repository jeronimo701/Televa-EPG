"""Primary-first, playlist-scoped XMLTV. Local files only, no public publication."""
import collections as C,gzip,json,re,sqlite3,tempfile,unicodedata as U,zlib,time,os,shutil
from pathlib import Path
from datetime import datetime
from functools import lru_cache
from urllib.parse import urlsplit
from urllib.request import Request,build_opener
from urllib.error import HTTPError
from concurrent.futures import ThreadPoolExecutor
from xml.parsers import expat
from xml.sax.saxutils import escape,quoteattr
from pipeline import setup,read_source,day_bounds,TZ,MAX_GZ,MAX_XML,NoRedirect,atom
SUFFIX=r"(?:hdr|sd|hd|fhd|uhd|4k|8k|full\s*hd|hevc|hls|mpegts|mpeg-ts|udp|rtp|orig|original|ориг|оригинал|archive|архив)"
def normal(s):
    s=U.normalize("NFKC",s or "").casefold().replace("ё","е").strip()
    while True:
        v=re.sub(r"(?:[\s._/-]+|\s*[\[(]\s*)"+SUFFIX+r"\s*[\])]?$","",s).strip()
        if v==s:break
        s=v
    return " ".join(re.sub(r"[^\w+\-]+"," ",s).split())
def safe_icon(url,hosts):
    try:
        u=urlsplit(url)
        if u.scheme not in ("https","http") or u.username or u.password or u.query or u.fragment or u.port not in (None,80,443):return None
        if u.hostname not in hosts or not u.path.startswith("/") or len(url)>2048:return None
        if re.search(r"(?i)(?:token|secret|password|api[_-]?key|access[_-]?key)",u.path):return None
        return url
    except ValueError:return None
def select_logo(candidates,kind,cache,mode,now=None):
    now=time.time() if now is None else now
    # Exact genuine shape first; then priority for shape-unknown/same-image fallback.
    ranked=sorted(candidates,key=lambda x:(x[1]!=kind,x[0]))
    for priority,shape,url in ranked:
        c=cache.get(url,{})
        fresh=c.get("checked_at",0)>now-86400
        if c.get("status")=="ok" and fresh:return url,"verified"
        if mode=="source_declared" and c.get("status")!="failed":return url,"source_declared"
    return None,"missing"
def probe_logos(urls,cache,hosts,limit=24):
    """Optional HEAD-only availability metadata; no body download, no redirects, max 2 workers."""
    now=time.time();pending=[]
    if limit<=0:return cache
    for url in dict.fromkeys(urls):
        if safe_icon(url,set(hosts)) and cache.get(url,{}).get("checked_at",0)<now-86400:pending.append(url)
        if len(pending)>=min(24,limit):break
    def probe(url):
        state="unknown"
        try:
            with build_opener(NoRedirect()).open(Request(url,method="HEAD",headers={"User-Agent":"Televa-icon-metadata-check"}),timeout=5) as r:
                if 200<=r.status<300 and r.headers.get("Content-Type","").lower().startswith("image/"):state="ok"
        except HTTPError as e:
            if e.code in (404,410):state="failed"
        except Exception:pass
        return url,{"status":state,"checked_at":time.time()}
    with ThreadPoolExecutor(max_workers=2) as ex:
        for u,v in ex.map(probe,pending):cache[u]=v
    return cache
@lru_cache(maxsize=16384)
def fmt(t):return datetime.fromtimestamp(t,TZ).strftime("%Y%m%d%H%M%S %z")
def channel_meta(path,valid,allowed,strict_base=None):
    """Second bounded Expat pass collects channel display-name aliases and declared icon URLs only."""
    stack=[];identifier=None;capturing=False;buf=[];names=C.defaultdict(list);icons={};hosts=C.Counter()
    first_name=None;first_icon=None;seen={};conflicts=set();identity_fail=set();records=0
    x=expat.ParserCreate()
    def dtd(n,s,p,i):
        if n!="tv" or i or p or s not in ("xmltv.dtd","http://xmltv.org/dtd/xmltv.dtd","https://xmltv.org/dtd/xmltv.dtd","https://epgx.net/xmltv.dtd","http://epg.it999.ru/xmltv.dtd"):raise ValueError("DTD rejected")
    def deny(*a):raise ValueError("entity forbidden")
    x.StartDoctypeDeclHandler=dtd;x.EntityDeclHandler=deny;x.ExternalEntityRefHandler=deny;x.SetParamEntityParsing(expat.XML_PARAM_ENTITY_PARSING_NEVER)
    def start(tag,a):
        nonlocal identifier,capturing,buf,first_name,first_icon,records
        stack.append(tag)
        if len(stack)>48 or len(a)>64:raise ValueError("XML metadata bounds")
        if stack==["tv","channel"]:
            identifier=a.get("id");first_name=None;first_icon=None;records+=1
        if stack==["tv","channel","display-name"] and identifier in valid:capturing=True;buf=[]
        if stack==["tv","channel","icon"] and identifier in valid:
            url=a.get("src","");v=safe_icon(url,allowed)
            try:hosts[(urlsplit(url).scheme,urlsplit(url).hostname or "")]+=1
            except ValueError:pass
            if v and identifier not in icons:icons[identifier]=v
            if first_icon is None and v:first_icon=v
    def chars(s):
        if capturing:
            if sum(len(v) for v in buf)+len(s)>4096:raise ValueError("display name cap")
            buf.append(s)
    def end(tag):
        nonlocal identifier,capturing,first_name
        if stack==["tv","channel","display-name"] and capturing:
            n="".join(buf).strip()
            if first_name is None:first_name=n
            if n and n not in names[identifier] and len(names[identifier])<32:names[identifier].append(n)
            capturing=False
        if stack==["tv","channel"]:
            if strict_base is not None and identifier in valid:
                sig=(normal(first_name),first_icon)
                if sig[0]!=normal(strict_base[identifier]):identity_fail.add(identifier)
                if identifier in seen and seen[identifier]!=sig:conflicts.add(identifier)
                else:seen[identifier]=sig
            identifier=None
        stack.pop()
    x.StartElementHandler=start;x.EndElementHandler=end;x.CharacterDataHandler=chars;total=0
    with path.open("rb") as f:
        magic=f.read(2);f.seek(0)
        with (gzip.GzipFile(fileobj=f) if magic==b"\x1f\x8b" else f) as g:
            while data:=g.read(65536):
                total+=len(data)
                if total>MAX_XML:raise ValueError("metadata XML cap")
                x.Parse(data,False)
            x.Parse(b"",True)
    histogram={scheme+"://"+host:n for (scheme,host),n in hosts.items()}
    if strict_base is not None:
        for i in conflicts|identity_fail:icons.pop(i,None)
        return names,icons,histogram,{"records":records,"known_ids":len(seen),"identity_mismatch_ids":len(identity_fail),"duplicate_conflict_ids":len(conflicts),"accepted_icon_ids":len(icons),"decoded_bytes":total}
    return names,icons,histogram
def match_requests(raw,meta,requests):
    idx=C.defaultdict(set);alias_idx=C.defaultdict(set)
    for i,n in raw.items():
        idx[normal(n)].add(i)
        for v in meta.get(i,[]):alias_idx[normal(v)].add(i)
    matched=C.defaultdict(set);ambiguous=set()
    for j,r in enumerate(requests):
        keys={normal(r.get("name")),normal(r.get("display"))}-{""}
        exact=r.get("id")
        if exact in raw and (not keys or normal(raw[exact]) in keys):
            matched[exact].add(j);continue
        cand=set().union(*(idx.get(k,set()) for k in keys)) if keys else set()
        if len(cand)==1:matched[next(iter(cand))].add(j)
        elif len(cand)>1 or (keys and any(alias_idx.get(k,set()) for k in keys)):ambiguous.add(j)
    return matched,ambiguous
def prepare(db):
    db.executescript("DROP TABLE rows; CREATE TABLE rows(id TEXT,start INTEGER,stop INTEGER,full TEXT,lite TEXT,source TEXT); CREATE INDEX row_intervals ON rows(id,start,stop);")
def insert_primary(db,n):
    count=dups=0
    for i,a,b,full,lite in db.execute("SELECT id,start,stop,full,lite FROM raw_rows ORDER BY id,start,stop,rowid"):
        if db.execute("SELECT 1 FROM rows WHERE id=? AND start=? AND stop=? AND lite=? LIMIT 1",(i,a,b,lite)).fetchone():dups+=1;continue
        db.execute("INSERT INTO rows VALUES(?,?,?,?,?,?)",(i,a,b,full,lite,n));count+=1
    db.commit();return count,dups
def insert_gaps(db,n,chosen):
    added=C.Counter();excluded=overlap=0
    for i,a,b,full,lite in db.execute("SELECT id,start,stop,full,lite FROM raw_rows ORDER BY id,start,stop,rowid"):
        c=chosen.get(i)
        if c is None:excluded+=1;continue
        if db.execute("SELECT 1 FROM rows WHERE id=? AND start<? AND stop>? LIMIT 1",(c,b,a)).fetchone():overlap+=1;continue
        db.execute("INSERT INTO rows VALUES(?,?,?,?,?,?)",(c,a,b,full,lite,n));added[c]+=1
    db.commit();return added,excluded,overlap
def measure(db,channels,aliases,icons,bounds,kind,period,variant,path=None):
    lo,today,tomorrow,hi=bounds;a,b=(today,tomorrow) if period=="day" else (lo,hi)
    raw=packed=rows=0;z=zlib.compressobj(level=6,wbits=31);f=path.open("wb") if path else None
    def put(v):
        nonlocal raw,packed
        data=v.encode("utf-8");raw+=len(data);out=z.compress(data);packed+=len(out)
        if f:f.write(out)
    try:
        put('<?xml version="1.0" encoding="UTF-8"?><tv>')
        for i,n in sorted(channels.items()):
            put("<channel id="+quoteattr(i)+"><display-name>"+escape(n)+"</display-name>")
            for v in sorted(aliases.get(i,set())-{n}):put("<display-name>"+escape(v)+"</display-name>")
            icon=icons.get(i,{}).get(kind)
            if icon:put("<icon src="+quoteattr(icon)+"/>")
            put("</channel>")
        col="lite" if variant=="lite" else "full"
        for i,s,t,body in db.execute("SELECT id,start,stop,"+col+" FROM rows WHERE start<? AND stop>? ORDER BY id,start,stop,rowid",(b,a)):
            put("<programme channel="+quoteattr(i)+" start="+quoteattr(fmt(s))+" stop="+quoteattr(fmt(t))+">"+body+"</programme>");rows+=1
        put("</tv>");out=z.flush();packed+=len(out)
        if f:f.write(out)
    finally:
        if f:f.close()
    return {"xml":raw,"gzip":packed,"rows":rows,"hard_cap_pass":raw<=MAX_XML and packed<=MAX_GZ,"target_pass":packed<=50*1024**2}
def _run(cfg,out=None,cap_gz=MAX_GZ):
    sources=cfg["sources"];requests=cfg["requests"];bounds=day_bounds(cfg["day"])
    if not sources or not sources[0].get("base") or sum(bool(s.get("base")) for s in sources)!=1:raise ValueError("one primary required")
    if len(requests)>20000:raise ValueError("playlist scope cap")
    if out and any(s.get("permission") not in ("synthetic","authorized") or (s["permission"]=="authorized" and not s.get("rights_note")) for s in sources+cfg.get("logo_sources",[])):raise ValueError("private audit cannot emit Full files")
    if out and cfg.get("logo_mode","verified_only")!="verified_only" and not (cfg.get("allow_source_declared_links") is True and cfg.get("logo_mode")=="source_declared"):raise ValueError("only verified or explicitly authorized source-declared logo links in exported files")
    primary={};channels={};aliases=C.defaultdict(set);logos=C.defaultdict(list);icons={};source_map={};request_map=C.defaultdict(set);ambiguous=set();report={"sources":[],"sizes":{}};fam=set()
    with tempfile.TemporaryDirectory(prefix="televa-scoped-") as d:
        db=setup(Path(d)/"scope.sqlite");prepare(db)
        try:
            for priority,src in enumerate(sources):
                n=src["name"];f=src.get("family",n)
                if f in fam:raise ValueError("selected mirror family duplicated")
                fam.add(f);path=Path(src["path"])
                st=read_source(db,path,bounds,False);db.commit()
                raw=dict(db.execute("SELECT id,name FROM raw_channels"));meta,ico,hosts=channel_meta(path,set(raw),set(src.get("icon_hosts",[])))
                match,amb=match_requests(raw,meta,requests);ambiguous|=amb
                def add_logo(c,i):
                    if i in ico:
                        v=(priority,src.get("icon_shape","unknown"),ico[i])
                        if v not in logos[c]:logos[c].append(v)
                if src.get("base"):
                    primary.update(raw);channels.update(raw)
                    for i,v in raw.items():
                        aliases[i].update([v]+meta.get(i,[]));source_map[n+":"+i]=i;add_logo(i,i)
                        for j in match.get(i,set()):request_map[j].add(i)
                    added,dup=insert_primary(db,n)
                    report["sources"].append({"name":n,"base":True,**st,"primary_rows_kept":added,"exact_duplicate_rows":dup,"icon_hosts":hosts,"requested_matches":sum(map(len,match.values()))});continue
                idx=C.defaultdict(set)
                for c,v in channels.items():idx[normal(v)].add(c)
                selected={};new=set();mapped=set();amb_count=0;requested_canonical={c for vs in request_map.values() for c in vs}
                for i,v in raw.items():
                    js=match.get(i,set())
                    explicit=cfg.get("approved_aliases",{}).get(n+":"+i)
                    if explicit is not None and explicit not in channels:raise ValueError("approved alias target missing")
                    cand={explicit} if explicit is not None else idx.get(normal(v),set())
                    if len(cand)>1:
                        if js:amb_count+=1;ambiguous|=js
                        continue
                    if len(cand)==1:
                        c=next(iter(cand));source_map[n+":"+i]=c;aliases[c].update(a for a in [v]+meta.get(i,[]) if normal(a)==normal(channels[c]));add_logo(c,i)
                        if not js and c not in requested_canonical:continue
                        selected[i]=c;mapped.add(i)
                    elif js:
                        alt=set().union(*(idx.get(normal(a),set()) for a in meta.get(i,[])))
                        if alt:amb_count+=1;ambiguous|=js;continue
                        c=i if i not in channels else n+":"+i
                        while c in channels:c=n+":"+c
                        channels[c]=v;idx[normal(v)].add(c);new.add(c);selected[i]=c
                    else:continue
                    source_map[n+":"+i]=c;aliases[c].update(a for a in [v]+meta.get(i,[]) if normal(a)==normal(channels[c]));add_logo(c,i)
                    for j in js:request_map[j].add(c)
                counts,excluded,overlap=insert_gaps(db,n,selected)
                report["sources"].append({"name":n,**st,"selected_channels":len(selected),"matched_existing":len(mapped),"new_channels":len(new),"new_rows":sum(counts[i] for i in new),"gap_rows":sum(v for i,v in counts.items() if i not in new),"excluded_unrequested_rows":excluded,"excluded_overlap_rows":overlap,"ambiguous_requested_channels":amb_count,"icon_hosts":hosts})
            report["logo_sources"]=[]
            for src in cfg.get("logo_sources",[]):
                if src.get("icon_shape") not in ("square","rect"):raise ValueError("logo-only input shape required")
                t=time.monotonic()
                _,ico,hosts,st=channel_meta(Path(src["path"]),set(primary),set(src.get("icon_hosts",[])),strict_base=primary)
                for i,url in ico.items():logos[i].append((0,src["icon_shape"],url))
                report["logo_sources"].append({"name":src["name"],"shape":src["icon_shape"],"icon_hosts":hosts,**st,"parse_seconds":round(time.monotonic()-t,3)})
            report["channels"]=len(channels);report["channels_with_rows"]=db.execute("SELECT COUNT(DISTINCT id) FROM rows").fetchone()[0]
            report["primary_kept"]=report["sources"][0]["primary_rows_kept"]
            report["requests"]={"entries":len(requests),"unique_resolved":sum(len(v)==1 for v in request_map.values()),"conflict":sum(len(v)>1 for v in request_map.values()),"ambiguous_unresolved":len(ambiguous-set(request_map)),"unmatched":len(requests)-len(set(request_map)|ambiguous)}
            ids=C.defaultdict(set)
            for j,vs in request_map.items():
                if len(vs)==1 and requests[j].get("id"):ids[requests[j]["id"]]|=vs
            sidecar={"source_ids":source_map,"playlist_ids":{k:next(iter(v)) for k,v in ids.items() if len(v)==1}}
            report["alias_counts"]={"source_ids":len(source_map),"playlist_ids":len(sidecar["playlist_ids"]),"playlist_conflicts":sum(len(v)>1 for v in ids.values())}
            status=C.Counter();cache=dict(cfg.get("logo_cache",{}))
            if cfg.get("probe_logo_sample"):
                groups=C.defaultdict(list)
                for c,choices in sorted(logos.items()):
                    for priority,shape,url in choices:groups[(priority,shape)].append(url)
                sample=[];sample_groups={}
                for k,urls in sorted(groups.items()):
                    uniques=sorted(set(urls));limit=min(len(uniques),max(1,24//max(1,len(groups))))
                    chosen=[uniques[i*len(uniques)//limit] for i in range(limit)]
                    sample.extend(chosen);sample_groups[k]=chosen
                sample=list(dict.fromkeys(sample))[:24];t=time.monotonic()
                hosts={urlsplit(u).hostname for u in sample}
                probe_logos(sample,cache,hosts,limit=24)
                probes={}
                for k,us in sample_groups.items():
                    selected=[u for u in us if u in sample]
                    probes[str(k[0])+":"+k[1]]=dict(C.Counter(cache.get(u,{}).get("status","unknown") for u in selected))
                report["logo_head_sample"]={"count":len(sample),"seconds":round(time.monotonic()-t,3),"by_priority_shape":probes}

            for c,choices in logos.items():
                for kind in ("square","rect"):
                    url,state=select_logo(choices,kind,cache,cfg.get("logo_mode","verified_only"))
                    if url:icons.setdefault(c,{})[kind]=url
                    status[state]+=1
            report["icon_links"]={"channels":len(icons),"shape_pairs_same":sum(v.get("square")==v.get("rect") for v in icons.values()),"shape_pairs_distinct":sum(bool(v.get("square") and v.get("rect") and v["square"]!=v["rect"]) for v in icons.values()),"status":dict(status)}
            if out and cfg.get("public_sanitize_links"):
                from release_publication import sanitize_full
                removed=0
                cursor=db.execute("SELECT rowid,full FROM rows WHERE instr(full,'<icon') OR instr(full,'<url') ORDER BY rowid")
                while batch:=cursor.fetchmany(500):
                    for rowid,body in batch:
                        cleaned,n=sanitize_full(body)
                        if n:db.execute("UPDATE rows SET full=? WHERE rowid=?",(cleaned,rowid));removed+=n
                db.commit();report["unsafe_programme_links_removed"]=removed
            stage=None
            if out:out.mkdir(parents=True,exist_ok=True);stage=Path(tempfile.mkdtemp(prefix="generation-",dir=out))
            try:
                for period in ("day","week"):
                    for kind in ("square","rect"):
                        for variant in ("full","lite"):
                            key=f"{period}-{kind}"+("-lite" if variant=="lite" else "")+".xml.gz"
                            v=measure(db,channels,aliases,icons,bounds,kind,period,variant,stage/key if stage else None)
                            v["hard_cap_pass"]=v["hard_cap_pass"] and v["gzip"]<=cap_gz;report["sizes"][key]=v
                report["all_variants_within_caps"]=all(v["hard_cap_pass"] for v in report["sizes"].values())
                if stage:
                    if not report["all_variants_within_caps"]:raise ValueError("hard cap; prior output unchanged")
                    (stage/"aliases.json").write_text(json.dumps(sidecar,ensure_ascii=False,sort_keys=True))
                    (stage/"report.json").write_text(json.dumps(report,ensure_ascii=False,indent=2))
                    atom(out/"current.json",json.dumps({"generation":stage.name}).encode())
            except BaseException:
                if stage:shutil.rmtree(stage)
                raise
            report["sidecar"]=sidecar
        finally:db.close()
    return report
def run(cfg,out=None,cap_gz=MAX_GZ):
    if out is None:return _run(cfg,out,cap_gz)
    out.mkdir(parents=True,exist_ok=True)
    lock=out/".scoped.lock"
    try:fd=os.open(lock,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600)
    except FileExistsError:raise ValueError("another scoped run holds the lock") from None
    try:
        with os.fdopen(fd,"w") as f:f.write(str(os.getpid()))
        return _run(cfg,out,cap_gz)
    finally:lock.unlink()
if __name__=="__main__":
    import argparse
    ap=argparse.ArgumentParser();ap.add_argument("config",type=Path);ap.add_argument("--output",type=Path);a=ap.parse_args()
    r=run(json.loads(a.config.read_text()),a.output);r.pop("sidecar",None);print(json.dumps(r,ensure_ascii=False,indent=2))
