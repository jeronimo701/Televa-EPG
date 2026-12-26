import gzip,json,tempfile,unittest,time,os
from pathlib import Path
from unittest.mock import patch
from xml.etree import ElementTree as E
from scoped import run
import release_publication as R
class T(unittest.TestCase):
 def test_generation(self):
    with tempfile.TemporaryDirectory() as d:
      p=Path(d);src=p/"source.gz";host="http://epg.one/img/"
      tv=E.Element("tv");c=E.SubElement(tv,"channel",id="1");E.SubElement(c,"display-name").text="Test";E.SubElement(c,"icon",src=host+"a.png")
      q=E.SubElement(tv,"programme",channel="1",start="20261226090000 +0300",stop="20261226100000 +0300");E.SubElement(q,"title").text="Title";E.SubElement(q,"desc").text="Description";E.SubElement(q,"icon",src="https://example.invalid/p.png?token=private");E.SubElement(q,"url").text="https://example.invalid/public"
      src.write_bytes(gzip.compress(E.tostring(tv)))
      cfg={"day":"2026-12-26","sources":[{"name":"fixture","base":True,"permission":"synthetic","path":str(src),"icon_hosts":["epg.one"],"icon_shape":"rect"}],"requests":[],"logo_mode":"source_declared","allow_source_declared_links":True,"public_sanitize_links":True}
      out=p/"out";r=run(cfg,out);self.assertEqual(r["unsafe_programme_links_removed"],1)
      ready=R.prepare(out,cfg["day"],{"result":r});m=json.loads((ready/"manifest.json").read_text())
      self.assertEqual(len(m["sizes"]),8);self.assertEqual(len({a["schedule_sha256"] for a in m["sizes"].values()}),1)
      full=gzip.decompress((ready/"day-rect.xml.gz").read_bytes());self.assertIn(b"Description",full);self.assertNotIn(b"token",full);self.assertIn(b"https://example.invalid/public",full)
      lite=gzip.decompress((ready/"day-rect-lite.xml.gz").read_bytes());self.assertNotIn(b"Description",lite)
      block=R.readme_block(m,"epg-20261226T151000Z-1");self.assertEqual(block.count("releases/latest/download/day-"),4);self.assertEqual(block.count("releases/latest/download/week-"),4);self.assertEqual(R.replace_block(R.replace_block("README",block),block).count("televa-epg-status:start"),1)
      bad=p/"day-rect-lite.xml.gz";bad.write_bytes(gzip.compress(full))
      with self.assertRaises(ValueError):R.validate(bad,cfg["day"])
      bad.write_bytes((ready/"day-rect.xml.gz").read_bytes()[:-4])
      with self.assertRaises((ValueError,EOFError)):R.validate(bad,cfg["day"])
      cfg["allow_source_declared_links"]=False
      with self.assertRaises(ValueError):run(cfg,p/"bad")
 def test_url_rejection(self):
    self.assertFalse(R.public_url("http://user:pw@example.invalid/a"))
    self.assertFalse(R.public_url("https://example.invalid/a?signature=secret"))
    self.assertFalse(R.public_url("https://127.0.0.1/a"))
    self.assertTrue(R.public_url("https://example.invalid/a.jpg"))
 def test_draft_digest_guard(self):
    expected={"week.xml.gz":(3,"a"*64)}
    R.check_assets([{"name":"week.xml.gz","state":"uploaded","size":3,"digest":"sha256:"+"a"*64}],expected)
    with self.assertRaises(ValueError):R.check_assets([{"name":"week.xml.gz","state":"uploaded","size":3,"digest":"sha256:"+"b"*64}],expected)
    with self.assertRaises(ValueError):R.check_assets([],expected)
if __name__=="__main__":unittest.main()
