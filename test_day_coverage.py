import gzip,json,tempfile,unittest
from pathlib import Path
from xml.etree import ElementTree as ET
from pipeline import day_bounds,output_bounds,ts
from scoped import run
import release_publication as R
class DayCoverage(unittest.TestCase):
 def test_boundaries(self):
    day="2026-12-26"
    a,b=output_bounds(day_bounds(day),"day")
    self.assertEqual((a,b),(ts("20261225210000 +0000"),ts("20261227090000 +0000")))
    self.assertEqual(b-a,36*3600)
    lo,hi=output_bounds(day_bounds(day),"week")
    self.assertEqual((lo,hi),(ts("20261219000000 +0300"),ts("20270103000000 +0300")))
    self.assertEqual(R.coverage_window(day,"day"),{"start_msk":"2026-12-26T00:00:00+03:00","end_exclusive_msk":"2026-12-27T12:00:00+03:00","start_utc":"2026-12-25T21:00:00+00:00","end_exclusive_utc":"2026-12-27T09:00:00+00:00"})
 def test_production_scoped_and_publication(self):
    with tempfile.TemporaryDirectory() as d:
      p=Path(d);src=p/"fixture.xml";tv=ET.Element("tv");c=ET.SubElement(tv,"channel",id="x");ET.SubElement(c,"display-name").text="Synthetic"
      rows=[("20261218230000","20261219000000","week-excluded-before"),("20261218235900","20261219000100","week-cross-start"),("20261225230000","20261226000000","day-excluded-before"),("20261225235900","20261226000100","day-cross-start"),("20261226000000","20261226000100","day-start"),("20261227091500","20261227093000","next-run"),("20261227115900","20261227120100","day-cross-end"),("20261227120000","20261227130000","day-excluded-after"),("20270102235900","20270103000100","week-cross-end"),("20270103000000","20270103010000","week-excluded-after")]
      for a,b,title in rows:
       q=ET.SubElement(tv,"programme",channel="x",start=a+" +0300",stop=b+" +0300");ET.SubElement(q,"title").text=title;ET.SubElement(q,"desc").text="Synthetic"
      src.write_bytes(ET.tostring(tv))
      cfg={"day":"2026-12-26","sources":[{"name":"fixture","base":True,"permission":"synthetic","path":str(src)}],"requests":[]}
      out=p/"out";r=run(cfg,out);ready=R.prepare(out,cfg["day"],{"result":r})
      m=json.loads((ready/"manifest.json").read_text());self.assertEqual(m["coverage"]["day"],R.coverage_window(cfg["day"],"day"))
      expected={"day-cross-start","day-start","next-run","day-cross-end"}
      for period,expected_titles in (("day",expected),("week",{v[2] for v in rows if not v[2].startswith("week-excluded")})):
       names=[n for n in R.FILES if n.startswith(period+"-")];self.assertEqual(len({m["sizes"][n]["schedule_sha256"] for n in names}),1)
       for n in names:
        actual=ET.fromstring(gzip.decompress((ready/n).read_bytes()));self.assertEqual({q.findtext("title") for q in actual.findall("programme")},expected_titles)
      # A previously published pointer remains intact after a failed source parse.
      old=(out/"current.json").read_bytes();src.write_bytes(b"invalid")
      with self.assertRaises(Exception):run(cfg,out)
      self.assertEqual((out/"current.json").read_bytes(),old)
      # Validator independently rejects a week file disguised as Day.
      bad=p/"day-rect.xml.gz";bad.write_bytes((ready/"week-rect.xml.gz").read_bytes())
      with self.assertRaisesRegex(ValueError,"window"):R.validate(bad,cfg["day"])
