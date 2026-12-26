"""Synthetic scale QA, no external data."""
import gzip,json,random,sys,tempfile,time,resource
from pathlib import Path
from datetime import datetime,timedelta
from xml.sax.saxutils import escape
from pipeline import main,TZ
def benchmark(channels=4000):
    t=time.monotonic()
    with tempfile.TemporaryDirectory(prefix="televa-bench-") as d:
        p=Path(d);feed=p/"synthetic.gz";out=p/"out"
        base=datetime(2026,12,18,tzinfo=TZ)
        stamps=[(base+timedelta(hours=3*i)).strftime("%Y%m%d%H%M%S %z") for i in range(121)]
        rng=random.Random(1234)
        words=["mountain","river","travel","science","history","night","bright","forest","aerial","ocean","city","design","garden","fiction","culture","winter","novel","music","wild","journey","classic","studio","pattern","signal","world","document","news","episode"]
        with gzip.open(feed,"wt",compresslevel=6) as f:
            f.write('<tv>')
            for i in range(channels):f.write(f'<channel id="{i}"><display-name>Synthetic {i}</display-name></channel>')
            for i in range(channels):
                for j in range(120):
                    title="Synthetic "+" ".join(rng.choices(words,k=4))
                    desc=" ".join(rng.choices(words,k=40))
                    f.write(f'<programme channel="{i}" start="{stamps[j]}" stop="{stamps[j+1]}"><title>{title}</title><desc>{desc}</desc><icon src="https://example.invalid/photos/{i}/{j}.jpg"/></programme>')
            f.write('</tv>')
        gen=time.monotonic();cfg={"required_families":["synthetic"],"sources":[{"name":"synthetic","family":"synthetic","base":True,"permission":"synthetic","path":str(feed)}],"logo_links":{str(i):{"square":f"https://example.invalid/s/{i}.png","rect":f"https://example.invalid/r/{i}.png"} for i in range(channels)}}
        r=main(cfg,out,"2026-12-25")
        print(json.dumps({"channels":channels,"rows":channels*120,"input_gzip":feed.stat().st_size,"generation_seconds":round(gen-t,2),"pipeline_seconds":round(time.monotonic()-gen,2),"peak_rss_kib":resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,"sizes":r["sizes"]},indent=2))
if __name__=="__main__":benchmark(int(sys.argv[1]) if len(sys.argv)>1 else 4000)
