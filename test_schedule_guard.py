import copy, hashlib, json, unittest
from datetime import datetime, timezone
from pathlib import Path
import schedule_guard as G


def fixture(when='2026-12-27T06:15:40.750+00:00', run_id=123):
    day='2026-12-27'; gen=when; now=datetime.fromisoformat('2026-12-27T08:30:00+00:00')
    tg=datetime.fromisoformat(gen).strftime('%Y%m%dT%H%M%SZ')
    release={'draft':False,'prerelease':False,'published_at':datetime.fromisoformat(gen).replace(microsecond=0).isoformat(),'tag_name':f'epg-{tg}-{run_id}'}
    # Published after generation, with realistic subsecond-vs-tag floor.
    from datetime import timedelta
    release['published_at']=(datetime.fromisoformat(gen)+timedelta(seconds=3)).isoformat()
    m={'day_msk':day,'generated_at_utc':gen,'coverage':{p:G.coverage_window(day,p) for p in ('day','week')},'source_count':2,'sources':[{},{}],'aliases_sha256':'a'*64,'sizes':{}}
    assets=[]
    for n in G.FILES:
        m['sizes'][n]={'gzip':100,'xml':1000,'rows':10,'channels':2,'channels_with_rows':2,'sha256':'b'*64,'schedule_sha256':'c'*64}
        assets.append({'name':n,'size':100,'digest':'sha256:'+'b'*64,'state':'uploaded'})
    raw=json.dumps(m).encode(); assets.extend([{'name':'manifest.json','size':len(raw),'digest':'sha256:'+hashlib.sha256(raw).hexdigest(),'state':'uploaded'},{'name':'aliases.json','size':10,'digest':'sha256:'+'a'*64,'state':'uploaded'}]); release['assets']=assets
    run={'id':run_id,'status':'completed','conclusion':'success','path':'.github/workflows/publish-epg.yml','head_branch':'main','event':'schedule','repository':{'full_name':G.REPO},'created_at':(datetime.fromisoformat(gen)-timedelta(minutes=1)).isoformat(),'updated_at':(datetime.fromisoformat(gen)+timedelta(minutes=3)).isoformat()}
    return release,m,run,now,raw


class Guard(unittest.TestCase):
    def check(self, mutation=None, **kwargs):
        r,m,run,now,raw=fixture(**kwargs)
        if mutation: mutation(r,m,run)
        return G.decide(r,m,run,now)
    def test_primary_success_and_later_success(self):
        self.assertTrue(self.check()); self.assertTrue(self.check(when='2026-12-27T07:17:40+00:00'))
        self.assertTrue(self.check(when='2026-12-27T08:17:40+00:00'))
    def test_early_manual_not_fresh(self):
        with self.assertRaises(ValueError): self.check(when='2026-12-27T02:30:39.635830+00:00')
    def test_failed_or_in_progress_or_wrong_workflow(self):
        for value in ('failure','cancelled',None):
            with self.assertRaises(ValueError): self.check(lambda r,m,run:run.update(conclusion=value))
        with self.assertRaises(ValueError): self.check(lambda r,m,run:run.update(status='in_progress'))
        with self.assertRaises(ValueError): self.check(lambda r,m,run:run.update(path='.github/workflows/ci.yml'))
    def test_partial_missing_digest_and_conflict(self):
        for mutate in (lambda r,m,run:r['assets'].pop(),lambda r,m,run:r['assets'][0].update(digest=None),lambda r,m,run:r['assets'][0].update(size=123),lambda r,m,run:m['sizes'][G.FILES[0]].update(schedule_sha256='d'*64),lambda r,m,run:m.update(coverage={}),lambda r,m,run:m.update(source_count=0)):
            with self.assertRaises(ValueError): self.check(mutate)
    def test_wrong_day_and_timezone(self):
        with self.assertRaises(ValueError): self.check(lambda r,m,run:m.update(day_msk='2026-12-26'))
        with self.assertRaises(ValueError): self.check(lambda r,m,run:m.update(generated_at_utc='2026-12-27T09:16:00'))
        self.assertTrue(self.check(lambda r,m,run:m.update(generated_at_utc='2026-12-27T06:15:40.750Z')))
    def test_manual_and_delayed_midnight_without_network(self):
        def bomb(*a,**kw): self.fail('network')
        now=datetime.fromisoformat('2026-12-27T21:30:00+00:00') # 00:30 next MSK day
        self.assertTrue(G.should_build('workflow_dispatch',now,bomb,bomb)[0]);self.assertFalse(G.should_build('schedule',now,bomb,bomb)[0])
    def test_end_to_end_only_manifest_and_metadata(self):
        r,m,run,now,raw=fixture(); calls=[]
        def api(path):
            calls.append(path)
            return r if path.endswith('/latest') else run
        def download(args,seconds):
            self.assertEqual(args[args.index('--pattern')+1],'manifest.json');self.assertEqual(seconds,30);calls.append('manifest');Path(args[-1],'manifest.json').write_bytes(raw)
        self.assertFalse(G.should_build('schedule',now,api,download)[0]); self.assertEqual(len(calls),3)
        def invalid(args,seconds): Path(args[-1],'manifest.json').write_bytes(b'bad')
        self.assertTrue(G.should_build('schedule',now,api,invalid)[0])
        self.assertTrue(G.should_build('schedule',now,lambda _: (_ for _ in ()).throw(RuntimeError()),download)[0])
    def test_early_latest_does_not_download_manifest(self):
        r,m,run,now,raw=fixture(when='2026-12-27T02:30:39.635830+00:00')
        self.assertTrue(G.should_build('schedule',now,lambda _:r,lambda *a,**kw:self.fail('download'))[0])

if __name__=='__main__':unittest.main()
