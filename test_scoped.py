import gzip,json,tempfile,time,unittest
from pathlib import Path
from xml.etree import ElementTree as E
from scoped import run,normal,safe_icon,select_logo
class T(unittest.TestCase):
 def test_normal(self):
    self.assertEqual(normal("НТВ Краснодар (Full HD)"),normal("НТВ Краснодар Ориг"))
    self.assertNotEqual(normal("НТВ Амур HDR"),normal("НТВ Краснодар HDR"))
    self.assertNotEqual(normal("НТВ +2 HD"),normal("НТВ +4 HD"))
    self.assertEqual(normal("НТВ (Архив)"),normal("НТВ HDR"))
 def test_logo(self):
    a="https://example.invalid/s.png";b="https://example.invalid/r.png";t=time.time()
    self.assertIsNone(safe_icon(a+"?token=abc",{"example.invalid"}))
    self.assertIsNone(safe_icon("https://example.net/a",{"example.invalid"}))
    self.assertEqual(select_logo([(0,"square",a),(1,"rect",b)],"rect",{a:{"status":"ok","checked_at":t},b:{"status":"ok","checked_at":t}},"verified_only"),(b,"verified"))
    self.assertEqual(select_logo([(0,"square",a),(1,"rect",b)],"rect",{a:{"status":"ok","checked_at":t},b:{"status":"failed"}},"verified_only"),(a,"verified"))
    self.assertEqual(select_logo([(0,"square",a)],"square",{},"verified_only"),(None,"missing"))
 def test_geo_alias_conflict(self):
    from scoped import match_requests
    raw={"a":"НТВ Амур","b":"НТВ Краснодар"}
    meta={"b":["НТВ Амур","НТВ Краснодар HD"]}
    m,amb=match_requests(raw,meta,[{"id":"b","name":"НТВ Амур HDR"},{"name":"НТВ Северодвинск"}])
    self.assertEqual(m["a"],{0});self.assertNotIn("b",m)
    self.assertNotEqual(normal("НТВ +2 Архив"),normal("НТВ +4 Архив"))
 def test_scoped(self):
    with tempfile.TemporaryDirectory() as d:
      p=Path(d)
      def write(n,channels,rows):
        tv=E.Element("tv")
        for i,v in channels:
          c=E.SubElement(tv,"channel",id=i);E.SubElement(c,"display-name").text=v
        for i,a,b,v in rows:
          e=E.SubElement(tv,"programme",channel=i,start="20261225"+a+"00 +0300",stop="20261225"+b+"00 +0300");E.SubElement(e,"title").text=v;E.SubElement(e,"desc").text="Synthetic"
        f=p/n;f.write_bytes(gzip.compress(E.tostring(tv)));return f
      base=write("base.gz",[("1","НТВ Амур"),("2","НТВ Краснодар"),("3","Base Only")],[("1","0900","1000","Primary"),("1","0930","1030","Primary overlap"),("2","0900","1000","Region"),("3","0900","1000","Keep unrequested")])
      supp=write("supp.gz",[("a","НТВ Амур Ориг"),("b","НТВ Северодвинск"),("c","Missing HDR"),("d","Foreign")],[("a","0900","1000","Overlap"),("a","1030","1100","Gap"),("b","0900","1000","Other region"),("c","0900","1000","New"),("d","0900","1000","Do not add")])
      cfg={"day":"2026-12-25","sources":[{"name":"one","base":True,"path":str(base),"permission":"synthetic"},{"name":"x","path":str(supp),"permission":"synthetic"}],"requests":[{"id":"a","name":"НТВ Амур HDR"},{"id":"c","name":"Missing SD"}]}
      out=p/"out";r=run(cfg,out);self.assertEqual(r["primary_kept"],4);self.assertEqual(r["channels"],4);self.assertEqual(r["sources"][1]["new_channels"],1);self.assertEqual(r["sources"][1]["gap_rows"],1);self.assertEqual(r["sources"][1]["excluded_overlap_rows"],1);self.assertEqual(r["sources"][1]["excluded_unrequested_rows"],2)
      self.assertEqual(r["sidecar"]["playlist_ids"]["a"],"1");self.assertEqual(len(r["sizes"]),8)
      cur=(out/"current.json").read_bytes();g=out/json.loads(cur)["generation"]
      tv=E.fromstring(gzip.decompress((g/"day-rect-lite.xml.gz").read_bytes()))
      self.assertEqual(len(tv.findall("programme")),6);self.assertEqual(len(tv.findall("channel")),4);self.assertFalse(tv.findall("programme/desc"))
      with self.assertRaises(ValueError):run(cfg,out,cap_gz=1)
      self.assertEqual((out/"current.json").read_bytes(),cur)
      cfg["sources"][0]["permission"]="private_audit"
      with self.assertRaises(ValueError):run(cfg,out)
 def test_separate_shape_input(self):
    with tempfile.TemporaryDirectory() as d:
      p=Path(d); t=time.time()
      def write(n,records,rows):
        tv=E.Element("tv")
        for i,name,url in records:
          c=E.SubElement(tv,"channel",id=i);E.SubElement(c,"display-name").text=name
          E.SubElement(c,"icon",src=url)
        for i,title in rows:
          e=E.SubElement(tv,"programme",channel=i,start="20261225090000 +0300",stop="20261225100000 +0300");E.SubElement(e,"title").text=title
        f=p/n;f.write_bytes(gzip.compress(E.tostring(tv)));return f
      host="https://example.invalid/"
      base=write("rect.gz",[("a","НТВ Амур",host+"a-r.png"),("b","НТВ Краснодар",host+"b-r.png"),("c","НТВ +2",host+"c-r.png")],[("a","original")])
      square=write("square.gz",[("a","НТВ Амур HD",host+"a-s.png"),("b","НТВ Северодвинск",host+"b-s.png"),("c","НТВ +2",host+"c-s.png"),("c","НТВ +4",host+"wrong.png"),("other","Unrequested",host+"other.png")],[("a","NEVER MERGE"),("other","NEVER IMPORT")])
      cfg={"day":"2026-12-25","sources":[{"name":"base","base":True,"path":str(base),"permission":"synthetic","icon_hosts":["example.invalid"],"icon_shape":"rect"}],"logo_sources":[{"name":"square-only","path":str(square),"permission":"synthetic","icon_hosts":["example.invalid"],"icon_shape":"square"}],"requests":[],"logo_cache":{host+n:{"status":"ok","checked_at":t} for n in ("a-r.png","a-s.png","b-r.png","c-r.png")}}
      out=p/"out";r=run(cfg,out);self.assertEqual(r["primary_kept"],1);self.assertEqual(r["channels"],3);self.assertEqual(r["logo_sources"][0]["accepted_icon_ids"],1);self.assertEqual(r["logo_sources"][0]["duplicate_conflict_ids"],1);self.assertEqual(r["logo_sources"][0]["identity_mismatch_ids"],2);self.assertEqual(r["icon_links"]["shape_pairs_distinct"],1);self.assertEqual(r["icon_links"]["shape_pairs_same"],2)
      g=out/json.loads((out/"current.json").read_bytes())["generation"]
      sq=E.fromstring(gzip.decompress((g/"day-square.xml.gz").read_bytes()));rc=E.fromstring(gzip.decompress((g/"day-rect.xml.gz").read_bytes()))
      self.assertEqual(sq.find("channel[@id='a']/icon").get("src"),host+"a-s.png");self.assertEqual(rc.find("channel[@id='a']/icon").get("src"),host+"a-r.png")
      self.assertEqual(sq.find("channel[@id='b']/icon").get("src"),host+"b-r.png")
      self.assertEqual([x.find("title").text for x in sq.findall("programme")],["original"])
      cfg["logo_sources"][0]["permission"]="private_audit"
      with self.assertRaises(ValueError):run(cfg,out)
if __name__=="__main__":unittest.main()
