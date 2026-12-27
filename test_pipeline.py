import tempfile,subprocess,sys,json,gzip,unittest
from pathlib import Path
from xml.etree import ElementTree as ET
from pipeline import main
class T(unittest.TestCase):
 def test_production_pipeline(self):
    with tempfile.TemporaryDirectory() as d:
      p=Path(d);out=p/"out"
      def feed(name,rows):
        path=p/name
        with gzip.open(path,"wt") as f:
          f.write('<?xml version="1.0"?><!DOCTYPE tv SYSTEM "xmltv.dtd"><tv><channel id="x"><display-name>Synthetic</display-name></channel>')
          for a,b,t in rows:f.write(f'<programme channel="x" start="{a} +0300" stop="{b} +0300"><title>{t}</title><desc>Original synthetic description</desc><icon src="https://example.invalid/image.png"/></programme>')
          f.write("</tv>")
        return path
      a=feed("base.gz",[("20261218090000","20261218100000","archive"),("20261225090000","20261225100000","today"),("20261226090000","20261226100000","tomorrow")])
      b=feed("mirror.gz",[("20261225090000","20261225100000","mirror"),("20261226090000","20261226100000","tomorrow")])
      c=feed("fallback.gz",[("20261225093000","20261225103000","collision"),("20261225100000","20261225110000","fill"),("20261226090000","20261226100000","collision2")])
      cfg={"required_families":["base","other"],"sources":[{"name":n,"family":f,"base":f=="base","path":str(path),"permission":"synthetic"} for n,f,path in [("base","base",a),("mirror","base",b),("other","other",c)]],"approved":{"other:x":"x"},"logo_links":{"x":{"square":"https://example.invalid/s.png","rect":"https://example.invalid/r.png"}}}
      conf=p/"config.json";conf.write_text(json.dumps(cfg))
      subprocess.run([sys.executable,"pipeline.py",str(conf),str(out),"--day","2026-12-25"],check=True,capture_output=True)
      def gen():return out/json.loads((out/"current.json").read_text())["generation"]
      g=gen();report=json.loads((g/"report.json").read_text());self.assertEqual(len(report["sizes"]),8);self.assertEqual(report["rejected"],2)
      self.assertTrue((g/"STATUS.md").exists())
      for k in ["rect","square"]:
        day=ET.fromstring(gzip.decompress((g/f"day-{k}.xml.gz").read_bytes()))
        lite=ET.fromstring(gzip.decompress((g/f"day-{k}-lite.xml.gz").read_bytes()))
        self.assertEqual([v.findtext("title") for v in day.findall("programme")],["today","fill","tomorrow"])
        self.assertEqual(len(lite.findall("programme")),3);self.assertFalse(lite.findall("programme/desc"));self.assertFalse(lite.findall("programme/icon"))
        self.assertEqual(len(lite.findall("channel/icon")),1)
      a.write_bytes(b"invalid")
      r=main(cfg,out,"2026-12-25");self.assertTrue(any(v["source"]=="mirror" and v["status"]=="fresh" for v in r["sources"]));self.assertEqual(r["restored_archive_rows"],1)
      b.write_bytes(b"invalid");r=main(cfg,out,"2026-12-26");self.assertTrue(any(v["status"]=="cached" for v in r["sources"]))
      old=gen()
      with self.assertRaises(ValueError):main(cfg,out,"2026-12-26",max_gz=1)
      self.assertEqual(old,gen())
      cfg["sources"][0]["permission"]="unknown"
      with self.assertRaises(ValueError):main(cfg,out,"2026-12-26")
      self.assertEqual(old,gen())
 def test_entity_rejected(self):
    from pipeline import setup,read_source,day_bounds
    with tempfile.TemporaryDirectory() as d:
      p=Path(d);f=p/"x.xml";f.write_text('<!DOCTYPE tv [<!ENTITY x "bad">]><tv>&x;</tv>')
      db=setup(p/"db")
      with self.assertRaises(ValueError):read_source(db,f,day_bounds("2026-12-25"))
      db.close()
 def test_quarantine_and_factual(self):
    from pipeline import setup,read_source,day_bounds
    with tempfile.TemporaryDirectory() as d:
      p=Path(d);f=p/"feed.xml"
      chans="".join(f'<channel id="{i}"><display-name>Synth {i}</display-name></channel>' for i in range(200))
      rows="".join(f'<programme channel="{i}" start="20261225090000 +0300" stop="20261225100000 +0300"><title>Test</title><desc>Private description</desc><icon src="https://example.invalid/art.png"/></programme>' for i in range(200))
      f.write_text('<!DOCTYPE tv SYSTEM "https://epgx.net/xmltv.dtd"><tv>'+chans+'<channel id="0"><display-name>Synth 0</display-name></channel><channel id="1"><display-name>Different</display-name></channel><channel><display-name>No ID</display-name></channel>'+rows+'</tv>')
      cfg={"required_families":["test"],"sources":[{"name":"test","family":"test","base":True,"path":str(f),"permission":"private_audit","rights_note":"synthetic test of private mode"}],"factual_only":True,"logo_links":{"0":{"square":"https://example.invalid/logo.png"}}}
      r=main(cfg,p/"out","2026-12-25")
      stats=next(v for v in r["sources"] if v["status"]=="fresh")
      self.assertEqual(stats["duplicate_same"],1);self.assertEqual(stats["duplicate_conflicting"],1);self.assertEqual(stats["missing_id"],1);self.assertEqual(stats["quarantined_ids"],1);self.assertEqual(stats["quarantined_rows"],1);self.assertEqual(r["channels"],199);self.assertEqual(len(r["sizes"]),4)
      g=p/"out"/json.loads((p/"out/current.json").read_text())["generation"]
      tv=ET.fromstring(gzip.decompress((g/"day-square-lite.xml.gz").read_bytes()));self.assertEqual(len(tv.findall("programme")),199);self.assertFalse(tv.findall("programme/desc"));self.assertFalse(tv.findall("programme/icon"));self.assertFalse(tv.findall("channel/icon"))
      old=(p/"out/current.json").read_bytes()
      f.write_text('<tv>'+chans+('<channel><display-name>Missing</display-name></channel>'*30)+rows+'</tv>')
      cfg["max_stale_hours"]=0
      with self.assertRaises(ValueError):main(cfg,p/"out","2026-12-25")
      self.assertEqual((p/"out/current.json").read_bytes(),old)
 def test_bounded_invalid_programmes(self):
    from pipeline import setup,read_source,day_bounds
    with tempfile.TemporaryDirectory() as d:
      p=Path(d);f=p/"feed.xml";db=setup(p/"test.sqlite")
      def write(bad):
        row='<programme channel="x" start="20261225090000 +0300" stop="20261225100000 +0300"><title>Valid</title></programme>'
        f.write_text('<!DOCTYPE tv SYSTEM "http://epg.it999.ru/xmltv.dtd"><tv><channel id="x"><display-name>Synthetic</display-name></channel>'+row*1000+row.replace("<title>Valid</title>","")*bad+'</tv>')
      write(3);r=read_source(db,f,day_bounds("2026-12-25"),True)
      self.assertEqual(r["invalid_programmes"],3);self.assertEqual(r["rows"],1000)
      write(10)
      with self.assertRaises(ValueError):read_source(db,f,day_bounds("2026-12-25"),True)
      db.close()
if __name__=="__main__":unittest.main()
