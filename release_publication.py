"""Validated local generation and explicit draft→latest publication. Never uploads raw source inputs."""
import base64, concurrent.futures, gzip, hashlib, ipaddress, json, os, re, shutil, subprocess, tempfile, time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit,parse_qsl
from xml.parsers import expat
from xml.etree import ElementTree as ET
from pipeline import day_bounds,output_bounds,TZ,ts,MAX_GZ,MAX_XML
REPO="jeronimo701/Televa-EPG"
FILES=tuple(f"{p}-{s}{'-lite' if k=='lite' else ''}.xml.gz" for p in ("day","week") for s in ("square","rect") for k in ("full","lite"))
EXTRA=("aliases.json","manifest.json")
HOSTS={"epg.one","cdn.epg.one","ru.epg.one","epg.it999.ru","it999.ru","abc.doas.top","veranzo.ru"}
def sha(path):
    h=hashlib.sha256()
    with path.open("rb") as f:
        for b in iter(lambda:f.read(1024**2),b""):h.update(b)
    return h.hexdigest()
def public_url(v,channel=False):
    try:
        u=urlsplit(v);host=u.hostname or ""
        if len(v)>4096 or u.scheme not in ("http","https") or not host or u.username or u.password or u.port not in (None,80,443) or u.fragment:return False
        if host in ("localhost",) or host.endswith((".local",".internal",".localhost")) or "." not in host:return False
        try:
            if not ipaddress.ip_address(host).is_global:return False
        except ValueError:pass
        if re.search(r"(?i)(token|secret|password|api[_-]?key|access[_-]?key)",u.path):return False
        if any(re.search(r"(?i)(token|secret|password|api[_-]?key|access[_-]?key|signature|auth|session)",k) for k,_ in parse_qsl(u.query,keep_blank_values=True)):return False
        return not channel or (host in HOSTS and not u.query)
    except ValueError:return False
def sanitize_full(body):
    if "<icon" not in body and "<url" not in body:return body,0
    root=ET.fromstring("<p>"+body+"</p>")
    removed=0
    for parent in root.iter():
        for child in list(parent):
            if (child.tag=="icon" and not public_url(child.get("src",""))) or (child.tag=="url" and not public_url("".join(child.itertext()).strip())):
                parent.remove(child);removed+=1
    if not removed:return body,0
    return (ET.tostring(root,encoding="unicode")[3:-4]),removed

def validate(path,day):
    n=path.stat().st_size
    if not 0<n<MAX_GZ:raise ValueError("gzip hard limit")
    is_lite="-lite" in path.name;a,b=output_bounds(day_bounds(day),"day" if path.name.startswith("day-") else "week")
    stack=[];ids=set();channels_with_rows=set();rows=0;raw=0;current=None;titlebuf=None;titles=[];linkbuf=None;h=hashlib.sha256();channel_icons=0;bad_links=0;observed_start=None;observed_stop=None
    x=expat.ParserCreate()
    def deny(*args):raise ValueError("forbidden DTD/entity")
    x.StartDoctypeDeclHandler=deny;x.EntityDeclHandler=deny;x.ExternalEntityRefHandler=deny
    x.SetParamEntityParsing(expat.XML_PARAM_ENTITY_PARSING_NEVER)
    def start(tag,attrs):
        nonlocal current,titlebuf,titles,linkbuf,channel_icons,bad_links
        stack.append(tag)
        if len(stack)>48 or len(attrs)>64:raise ValueError("XML cap")
        if len(stack)==1 and tag!="tv":raise ValueError("not XMLTV")
        if len(stack)==2:
            if tag=="channel":
                i=attrs.get("id","")
                if not i or i in ids or len(ids)>=50000:raise ValueError("bad/duplicate channel")
                ids.add(i)
            elif tag=="programme":
                i=attrs.get("channel","");st=ts(attrs.get("start"));en=ts(attrs.get("stop"))
                if i not in ids or en<=st or not(st<b and en>a):raise ValueError("bad schedule reference/window")
                current=(i,st,en);titles=[]
            else:raise ValueError("unexpected root child")
        if stack[:2]==["tv","programme"] and len(stack)>=3:
            if is_lite and len(stack)==3 and tag!="title":raise ValueError("Lite leaked non-title field")
            if len(stack)==3 and tag=="title":titlebuf=[]
            if len(stack)==3 and tag=="url":linkbuf=[]
            if tag=="icon" and not public_url(attrs.get("src","")):bad_links+=1
        if stack==["tv","channel","icon"]:
            if not public_url(attrs.get("src",""),True):raise ValueError("unsafe channel icon URL")
            channel_icons+=1
    def chars(v):
        if titlebuf is not None:
            if sum(len(a) for a in titlebuf)+len(v)>2*1024**2:raise ValueError("title cap")
            titlebuf.append(v)
        if linkbuf is not None:
            if sum(len(a) for a in linkbuf)+len(v)>4096:raise ValueError("URL cap")
            linkbuf.append(v)
    def end(tag):
        nonlocal titlebuf,linkbuf,rows,bad_links,observed_start,observed_stop
        if len(stack)==3 and stack[:2]==["tv","programme"] and tag=="title":
            titles.append("".join(titlebuf));titlebuf=None
        if len(stack)==3 and stack[:2]==["tv","programme"] and tag=="url":
            if not public_url("".join(linkbuf).strip()):bad_links+=1
            linkbuf=None
        if stack==["tv","programme"]:
            if not any(t.strip() for t in titles):raise ValueError("missing title")
            h.update(json.dumps([*current,titles],ensure_ascii=False,separators=(",",":")).encode()+b"\n")
            channels_with_rows.add(current[0]);rows+=1
            observed_start=current[1] if observed_start is None else min(observed_start,current[1])
            observed_stop=current[2] if observed_stop is None else max(observed_stop,current[2])
        stack.pop()
    x.StartElementHandler=start;x.EndElementHandler=end;x.CharacterDataHandler=chars
    with gzip.open(path,"rb") as f:
        while data:=f.read(65536):
            raw+=len(data)
            if raw>MAX_XML:raise ValueError("XML hard limit")
            x.Parse(data,False)
        x.Parse(b"",True)
    if not ids or not rows:raise ValueError("empty coverage")
    if bad_links:raise ValueError("unsafe programme URL(s); publication blocked")
    return {"gzip":n,"xml":raw,"rows":rows,"channels":len(ids),"channels_with_rows":len(channels_with_rows),"channel_icon_count":channel_icons,"sha256":sha(path),"schedule_sha256":h.hexdigest(),"observed_start_msk":datetime.fromtimestamp(observed_start,TZ).isoformat(),"observed_stop_msk":datetime.fromtimestamp(observed_stop,TZ).isoformat()}
def coverage_window(day,period):
    a,b=output_bounds(day_bounds(day),period)
    return {f"{label}_{zone}":datetime.fromtimestamp(value,tz).isoformat() for label,value in (("start",a),("end_exclusive",b)) for zone,tz in (("msk",TZ),("utc",timezone.utc))}
def prepare(out,day,report):
    t=time.monotonic()
    pointer=json.loads((out/"current.json").read_text());generation=pointer["generation"]
    if not re.fullmatch(r"generation-[\w-]+",generation):raise ValueError("generation path")
    src=out/generation
    if not src.is_dir() or src.is_symlink():raise ValueError("bad stage")
    validated={}
    for name in FILES:
        validated[name]=validate(src/name,day)
        old=report["result"]["sizes"][name]
        if any(validated[name][key]!=old[key] for key in ("gzip","xml","rows")):raise ValueError("size/row mismatch")
    for period in ("day","week"):
        if len({validated[name]["schedule_sha256"] for name in FILES if name.startswith(period+"-")})!=1:raise ValueError("variant programme mismatch")
    ready=out/"ready"
    if ready.exists():raise ValueError("ready stage exists")
    ready.mkdir()
    for name in FILES+("aliases.json",):shutil.copyfile(src/name,ready/name)
    if (ready/"aliases.json").stat().st_size>5*1024**2:raise ValueError("alias cap")
    manifest={"day_msk":day,"coverage":{period:coverage_window(day,period) for period in ("day","week")},"generated_at_utc":datetime.now(timezone.utc).isoformat(),"source_count":len(report["result"]["sources"]),"sources":report["result"]["sources"],"logo_sources":report["result"]["logo_sources"],"icon_links":report["result"]["icon_links"],"logo_head_sample":report["result"].get("logo_head_sample",{}),"requests":report["result"]["requests"],"sizes":validated,"aliases_sha256":sha(ready/"aliases.json"),"unsafe_programme_links_removed":report["result"].get("unsafe_programme_links_removed",0),"validation_seconds":round(time.monotonic()-t,3),"notes":"All 8 gzip CRC and XML parsed, channel references/windows and schedule hashes matched. Source-declared icon links are not individually response-verified; only bounded HEAD sample checked. No images copied. Source programme URLs checked for unsafe credential-bearing patterns."}
    (ready/"manifest.json").write_text(json.dumps(manifest,ensure_ascii=False,indent=2))
    report["publication_validation"]={"seconds":manifest["validation_seconds"],"assets":validated}
    return ready
def gh(args,seconds=120):
    r=subprocess.run(["gh",*args],capture_output=True,text=True,timeout=seconds)
    if r.returncode:raise RuntimeError("GitHub operation failed: "+args[0]+" "+args[1])
    return r.stdout
def api(path):return json.loads(gh(["api",path]))
def check_assets(remote,local,allow_missing_digest=False):
    if set(a["name"] for a in remote)!=set(local) or len(remote)!=len(local):raise ValueError("asset set mismatch")
    for a in remote:
        size,digest=local[a["name"]]
        if a["state"]!="uploaded" or a["size"]!=size or (a.get("digest") and a["digest"]!="sha256:"+digest):raise ValueError("remote digest/size mismatch")
        if not a.get("digest") and not allow_missing_digest:raise ValueError("missing remote digest")

def readme_block(manifest,tag):
    result=["<!-- televa-epg-status:start -->","## Последняя проверенная телепрограмма",f"Дата сетки: **{manifest['day_msk']}** · сформировано {manifest['generated_at_utc']} UTC · источников расписания: **{manifest['source_count']}**.",f"[Состав и SHA-256](https://github.com/{REPO}/releases/download/{tag}/manifest.json) · [Сопоставления ID](https://github.com/{REPO}/releases/latest/download/aliases.json).","","| Период | Логотипы | Full | Lite |","|---|---|---:|---:|"]
    if manifest.get("coverage"):
        c=manifest["coverage"]["day"]
        result[3:3]=[f"Day: {c['start_msk']} — {c['end_exclusive_msk']} (MSK, end exclusive)."]
    for p,ln in (("day","Сегодня"),("week","7 дней назад + сегодня + 7 вперёд")):
      for s,ls in (("rect","Прямоугольные"),("square","Квадратные")):
        cells=[]
        for k in ("full","lite"):
            name=f"{p}-{s}{'-lite' if k=='lite' else ''}.xml.gz";v=manifest["sizes"][name]
            cells.append(f"[{v['gzip']/1e6:.2f} МБ](https://github.com/{REPO}/releases/latest/download/{name})")
        result.append(f"| {ln} | {ls} | {cells[0]} | {cells[1]} |")
    status=manifest["icon_links"].get("status",{});sample=manifest["logo_head_sample"]
    result+=["",f"Логотипы: ссылки источников, не копии изображений. Проверка HEAD выборочная ({sample.get('count',0)} URL); verified {status.get('verified',0)}, source-declared {status.get('source_declared',0)}, missing {status.get('missing',0)}. Различные пары: {manifest['icon_links'].get('shape_pairs_distinct',0)}, одинаковый fallback: {manifest['icon_links'].get('shape_pairs_same',0)}.","",f"[Неизменяемая генерация {tag}](https://github.com/{REPO}/releases/tag/{tag}). При сбое обновления последняя успешная генерация сохраняется.","<!-- televa-epg-status:end -->"]
    return "\n".join(result)
def replace_block(readme,block):
    pat=r"<!-- televa-epg-status:start -->.*?<!-- televa-epg-status:end -->"
    matches=re.findall(pat,readme,re.S)
    if len(matches)>1:raise ValueError("ambiguous README markers")
    if matches:return re.sub(pat,lambda _:block,readme,flags=re.S)
    if "televa-epg-status:" in readme:raise ValueError("incomplete README markers")
    return readme.rstrip()+"\n\n"+block+"\n"
def public_probe(tag,name):
    # One bounded range GET; no full redownload or signed URL printed.
    with tempfile.TemporaryDirectory() as d:
        p=Path(d)/"magic"
        url=f"https://github.com/{REPO}/releases/{tag}/download/{name}" if tag=="latest" else f"https://github.com/{REPO}/releases/download/{tag}/{name}"
        r=subprocess.run(["curl","-fsS","-L","--proto","=https","--proto-redir","=https","--max-redirs","4","--connect-timeout","10","--max-time","30","--max-filesize","1024","--range","0-1","-o",str(p),"--write-out","%{http_code}",url],capture_output=True,text=True,timeout=35)
        if r.returncode or r.stdout.strip()!="206" or p.read_bytes()!=b"\x1f\x8b":raise ValueError("direct URL range validation failed")
def publish(ready):
    if os.environ.get("GITHUB_REPOSITORY")!=REPO or not re.fullmatch(r"[0-9a-f]{40}",os.environ.get("GITHUB_SHA","")):raise ValueError("wrong repo or source commit")
    if os.environ.get("TELEVA_PUBLICATION_AUTHORIZED")!="true":raise ValueError("release flag missing")
    manifest=json.loads((ready/"manifest.json").read_text())
    local={n:((ready/n).stat().st_size,sha(ready/n)) for n in FILES+EXTRA}
    for n in FILES:
        if local[n]!=(manifest["sizes"][n]["gzip"],manifest["sizes"][n]["sha256"]):raise ValueError("local manifest mismatch")
    if local["aliases.json"][1]!=manifest["aliases_sha256"]:raise ValueError("alias digest mismatch")
    tag="epg-"+datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")+"-"+os.environ["GITHUB_RUN_ID"]
    if not re.fullmatch(r"epg-[0-9]{8}T[0-9]{6}Z-[0-9]+",tag):raise ValueError("bad generation tag")
    # Draft is private until every asset is uploaded and its API digest matches. No clobber/delete.
    notes="Merged XMLTV Full/Lite. Source attribution: EPG.One (https://epg.one/), EPGX/Loganet mirror family (https://epgx.net/, https://iptvx.one/), AnZo (https://veranzo.ru/). External channel logo links only. See manifest.json for exact generation time, verified sizes, source coverage and logo sample."
    gh(["release","create",tag,"--repo",REPO,"--draft","--latest=false","--target",os.environ["GITHUB_SHA"],"--title","Televa EPG "+manifest["day_msk"],"--notes",notes])
    print("draft created",tag,flush=True)
    gh(["release","upload",tag,"--repo",REPO,*[str(ready/n) for n in FILES+EXTRA]],seconds=420)
    rid=json.loads(gh(["release","view",tag,"--repo",REPO,"--json","databaseId,isDraft"]))
    if not rid["isDraft"]:raise ValueError("expected draft")
    remote=api(f"repos/{REPO}/releases/{rid['databaseId']}/assets?per_page=100")
    check_assets(remote,local,allow_missing_digest=True)
    if any(not a.get("digest") for a in remote):
        with tempfile.TemporaryDirectory() as d:
            gh(["release","download",tag,"--repo",REPO,"--dir",d],seconds=420)
            if any(sha(Path(d)/n)!=digest for n,(_,digest) in local.items()):raise ValueError("authenticated draft asset hash mismatch")
    print("draft assets verified",len(local),flush=True)
    # Make the verified generation public without promoting stable links. Confirm direct immutable links first.
    gh(["release","edit",tag,"--repo",REPO,"--draft=false","--latest=false"])
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as ex:
        for f in concurrent.futures.as_completed([ex.submit(public_probe,tag,n) for n in FILES]):f.result()
    print("all eight generation-specific range URLs verified",flush=True)
    gh(["release","edit",tag,"--repo",REPO,"--latest"])
    latest=api(f"repos/{REPO}/releases/latest")
    if latest["tag_name"]!=tag or latest["draft"] or latest["prerelease"]:raise ValueError("latest mismatch")
    check_assets(latest["assets"],local,allow_missing_digest=True)
    print("published release",latest["html_url"],flush=True)
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as ex:
        for f in concurrent.futures.as_completed([ex.submit(public_probe,"latest",n) for n in FILES]):f.result()
    print("all eight stable range URLs verified",flush=True)
    old=api(f"repos/{REPO}/contents/README.md?ref=main")
    text=base64.b64decode(old["content"]).decode()
    new=replace_block(text,readme_block(manifest,tag))
    # Compare-and-swap README sha; no unrelated edits overwritten.
    payload={"message":"Update verified EPG release status "+tag,"content":base64.b64encode(new.encode()).decode(),"sha":old["sha"],"branch":"main"}
    with tempfile.TemporaryDirectory() as d:
        p=Path(d)/"readme.json";p.write_text(json.dumps(payload))
        gh(["api","--method","PUT",f"repos/{REPO}/contents/README.md","--input",str(p)])
    print("README updated",flush=True)
if __name__=="__main__":
    import argparse
    ap=argparse.ArgumentParser();ap.add_argument("ready",type=Path);ap.add_argument("--publish-authorized",action="store_true");a=ap.parse_args()
    if not a.publish_authorized:ap.error("explicit publication authorization is required")
    publish(a.ready)
