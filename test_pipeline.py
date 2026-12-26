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
        self.assertEqual([v.findtext("title") for v in day.findall("programme")],["today","fill"])
        self.assertEqual(len(lite.findall("programme")),2);self.assertFalse(lite.findall("programme/desc"));self.assertFalse(lite.findall("programme/icon"))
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
if __name__=="__main__":unittest.main()
