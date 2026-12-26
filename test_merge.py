import gzip,json, tempfile, unittest, subprocess,sys
from pathlib import Path
from datetime import date
from xml.etree import ElementTree as E
from merge import run
class T(unittest.TestCase):
 def test_cli(self):
    with tempfile.TemporaryDirectory() as d:
      p=Path(d);out=p/"out"
      def feed(n,channels,rows):
        t=E.Element("tv")
        for i,title in channels:
          E.SubElement(E.SubElement(t,"channel",id=i),"display-name").text=title
        for i,a,b,title in rows:
          row=E.SubElement(t,"programme",channel=i,start=a+" +0300",stop=b+" +0300");E.SubElement(row,"title").text=title;E.SubElement(row,"desc").text="Synthetic descriptive text "+title;E.SubElement(row,"icon",src="https://example.invalid/programme.png")
        f=p/n;f.write_bytes(gzip.compress(E.tostring(t)));return str(f)
      base=feed("base.gz",[("1","Test"),("shift","Test +2")],[("1","20261225090000","20261225100000","base"),("1","20261218080000","20261218090000","archive"),("shift","20261225110000","20261225120000","shift")])
      alt=feed("alt.gz",[("x","Test"),("1","Other")],[("x","20261225093000","20261225103000","collision"),("x","20261225100000","20261225110000","hole"),("1","20261225100000","20261225110000","other")])
      mirror=feed("mirror.gz",[("y","Mirror only")],[("y","20261225100000","20261225110000","mirror")])
      png=p/"test.png";png.write_bytes(__import__("base64").b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aK4sAAAAASUVORK5CYII="))
      cfg={"required_families":["one"],"sources":[{"name":n,"family":family,"base":n=="one","permission":"synthetic","path":file} for n,family,file in [("one","one",base),("x","second",alt),("mirror","second",mirror)]],"approved":{"x:x":"1"},"logos":{"1":{"square":str(png),"rect":str(png)}},"logo_base":"https://example.invalid/logo"}
      cf=p/"cfg.json";cf.write_text(json.dumps(cfg)); subprocess.run([sys.executable,"merge.py",str(cf),str(out),"--day","2026-12-25"],check=True,capture_output=True)
      def generation():return out/json.loads((out/"current.json").read_text())["generation"]
      g=generation();a=json.loads((g/"aliases.json").read_text());self.assertEqual(a["x:x"],"1");self.assertNotIn("1",a);self.assertEqual(a["one:1"],"1")
      for kind in ["square","rect"]:
        day=E.fromstring(gzip.decompress((g/f"day-{kind}.xml.gz").read_bytes())); week=E.fromstring(gzip.decompress((g/f"week-{kind}.xml.gz").read_bytes()))
        lite=E.fromstring(gzip.decompress((g/f"day-{kind}-lite.xml.gz").read_bytes()));self.assertEqual(len(lite.findall("programme")),len(day.findall("programme")));self.assertFalse(lite.findall("programme/desc"));self.assertFalse(lite.findall("programme/icon"));self.assertEqual(len(lite.findall("channel/icon")),1);self.assertEqual(len(day.findall("channel")),3);self.assertEqual(len(week.findall("programme")),5)
        self.assertEqual({p.findtext("title") for p in day.findall("programme")},{"base","shift","hole","other"})
      self.assertEqual(len(list((g/"logos").glob("*.png"))),1)
      print(json.dumps(json.loads((g/"report.json").read_text())["sizes"],indent=2))
      Path(base).write_bytes(b"broken"); report=run(cfg,out,date(2026,12,25));self.assertEqual(report["sources"][0]["status"],"last-good")
      prev=generation()
      with self.assertRaises(ValueError):run(cfg,out,date(2026,12,25),cap=1)
      self.assertEqual(generation(),prev)
      cfg["sources"][0]["permission"]="unknown"
      with self.assertRaises(ValueError):run(cfg,out,date(2026,12,25))
if __name__=="__main__":unittest.main()
