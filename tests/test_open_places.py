import sys, json, tempfile, unittest, contextlib, io, random, math
from pathlib import Path
from unittest.mock import patch
from argparse import Namespace
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import open_places as op
from v3_rules import Scope, distance_m, R


def feature(sid='a', lat=1.3, lon=103.8, name='Example Office', address=None, **extra):
    p={'id':sid,'names':{'primary':name},'basic_category':'professional_services',
       'taxonomy':{'primary':'consulting','hierarchy':['professional_services','consulting']},
       'confidence':0.8,'addresses':[address or {'country':'SG','freeform':'Example Street #12-01','postcode':'123456'}],
       'sources':[{'dataset':'example','license':'CC0-1.0','record_id':'a'}],
       'phones':['PRIVATE'], 'emails':['PERSONAL'], **extra}
    return {'type':'Feature','properties':p,'geometry':{'type':'Point','coordinates':[lon,lat]}}


def write_fixture(path, rows):
    path.write_text(json.dumps({'type':'FeatureCollection','features':rows}),encoding='utf-8')


def args(out,**kw):
    return Namespace(**({'lat':1.3,'lon':103.8,'lower_m':0,'upper_m':1000,'lower_exclusive':False,
       'output_dir':str(out),'fixture':None,'query_cap':80,'remaining_queries':100,
       'resume':False,'retry_incomplete':False}|kw))


class OpenPlacesTest(unittest.TestCase):
    def test_geojson_order_and_scope(self):
        s,r=op.normalize_feature(feature(lat=1.3+math.degrees(900/R)),(1.3,103.8),Scope(),'fixture')
        self.assertEqual(s,'candidate');self.assertAlmostEqual(r['distance_m'],900,places=6)
        self.assertEqual(r['point'][1],103.8); self.assertNotIn('phones',r);self.assertNotIn('emails',r)
        self.assertEqual(r['identity_status'],'Unverified recall clue');self.assertEqual(r['coordinate_status'],'Unverified provider point')
        self.assertEqual(op.normalize_feature(feature(lat=1.3+math.degrees(1000.4/R)),(1.3,103.8),Scope(),'fixture'),('outside',None))
    def test_hk_no_postcode(self):
        a=op.structured_address({'country':'HK','freeform':'Example Tower, 23/F Unit 123456','postcode':'123456'})
        self.assertIsNone(a['postcode']);self.assertIn('123456',a['freeform'])
        self.assertIsNone(op.structured_address({'country':'SG','freeform':'Unit 123456'})['postcode'])
        self.assertEqual(op.structured_address({'country':'SG','postcode':'123456'})['postcode'],'123456')
        self.assertIsNone(op.structured_address({'country':'SG','postcode':'12-34'})['postcode'])
        self.assertEqual(op.structured_address({'country':'JP','postcode':'100-0001'})['postcode'],'100-0001')
    def test_source_and_schema(self):
        f=feature(names=json.dumps({'primary':'Example'}),taxonomy=json.dumps({'primary':'office'}),sources=json.dumps([{'dataset':'a','license':'CC0-1.0'}]))
        state,r=op.normalize_feature(f,(1.3,103.8),Scope(),'2026-11-18.0')
        self.assertEqual(state,'candidate');self.assertEqual(r['taxonomy']['primary'],'office');self.assertEqual(r['sources'][0]['license'],'CC0-1.0')
        self.assertEqual(op.normalize_feature({'type':'Feature'},(1.3,103.8),Scope(),'fixture'),('invalid',None))
    def test_dateline_and_pole(self):
        b=op.bounding_boxes((0,179.999),1000);self.assertEqual(len(b),2)
        self.assertTrue(any(x.west<=-179.999<=x.east for x in b))
        b=op.bounding_boxes((89.999,42),1000);self.assertEqual((b[0].west,b[0].east),(-180,180))
    def test_wide_band_coverage(self):
        b=op.plan_boxes((45,179.98),Scope(6000,30000))
        self.assertGreater(len(b),1)
        # Sample known in-range north/south points and dateline crossings.
        for lat,lon in [(45.1,179.98),(44.9,179.98),(45,-179.8),(45.15,179.95)]:
            self.assertTrue(Scope(6000,30000).contains(distance_m((45,179.98),(lat,lon))))
            self.assertTrue(any(x.south<=lat<=x.north and x.west<=lon<=x.east for x in b))
    def test_zero_vs_invalid(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'zero.json';write_fixture(p,[])
            self.assertEqual(op.read_feature_collection(p,(1.3,103.8),Scope(),'fixture')[0]['raw'],0)
            write_fixture(p,[{'invalid':1}])
            with self.assertRaises(ValueError):op.read_feature_collection(p,(1.3,103.8),Scope(),'fixture')
    def test_offline_cli_dedup_and_conflict(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d); fixture=p/'fixture.json';write_fixture(fixture,[feature(),feature(),feature('b'),feature('c'),feature('c',name='Different')])
            out=p/'new'
            with contextlib.redirect_stdout(io.StringIO()): self.assertEqual(op.run(args(out,fixture=str(fixture))),0)
            m=json.loads((out/'manifest.json').read_text());self.assertEqual(m['unique_candidate_count'],2);self.assertEqual(m['conflict_count'],1);self.assertEqual(m['coverage'],'Fixture only');self.assertEqual(m['logical_recall_calls'],0)
            with self.assertRaises(FileExistsError):op.run(args(out,fixture=str(fixture)))
    def test_missing_cli_is_not_zero(self):
        with tempfile.TemporaryDirectory() as d,patch.object(op.shutil,'which',return_value=None),contextlib.redirect_stdout(io.StringIO()):
            out=Path(d)/'out';self.assertEqual(op.run(args(out)),2)
            m=json.loads((out/'manifest.json').read_text());self.assertEqual(m['unattempted_boxes'],1);self.assertEqual(m['logical_recall_calls'],0);self.assertIn('not installed',m['setup_failure'])
    def test_resume_no_duplicate_calls(self):
        calls=[]
        def fetch(exe,b,dest,**kwargs):calls.append(b);write_fixture(dest,[])
        with tempfile.TemporaryDirectory() as d,patch.object(op.shutil,'which',return_value='fake_cli'),patch.object(op,'catalog_release',return_value='2026-11-18.0'),patch.object(op,'fetch_box',side_effect=fetch),contextlib.redirect_stdout(io.StringIO()):
            out=Path(d)/'out'; kw=dict(lat=0,lon=179.999,query_cap=2,remaining_queries=1)
            self.assertEqual(op.run(args(out,**kw)),2)
            self.assertEqual(op.run(args(out,resume=True,**kw)),0)
            self.assertEqual(op.run(args(out,resume=True,**kw)),0)
            self.assertEqual(len(calls),2)
            m=json.loads((out/'manifest.json').read_text());self.assertEqual(m['completed_boxes'],2);self.assertEqual(m['logical_recall_calls'],2)
            with self.assertRaises(ValueError):op.run(args(out,resume=True,lat=0,lon=179.999,query_cap=3))
    def test_failure_and_explicit_retry_budget(self):
        calls=[]
        def fetch(exe,b,dest,**kwargs):
            calls.append(b)
            if len(calls)==1:raise RuntimeError('blocked')
            write_fixture(dest,[feature()])
        with tempfile.TemporaryDirectory() as d,patch.object(op.shutil,'which',return_value='fake_cli'),patch.object(op,'catalog_release',return_value='2026-11-18.0'),patch.object(op,'fetch_box',side_effect=fetch),contextlib.redirect_stdout(io.StringIO()):
            out=Path(d)/'out';kw=dict(query_cap=2)
            self.assertEqual(op.run(args(out,**kw)),2);self.assertEqual(op.run(args(out,resume=True,**kw)),2);self.assertEqual(len(calls),1)
            self.assertEqual(op.run(args(out,resume=True,retry_incomplete=True,**kw)),0);self.assertEqual(len(calls),2)
            m=json.loads((out/'manifest.json').read_text());self.assertEqual(m['logical_recall_calls'],2);self.assertEqual(m['unique_candidate_count'],1)
    def test_release_pinned_and_resume(self):
        used=[]
        def fetch(exe,b,dest,**kwargs):
            used.append(kwargs['release']);write_fixture(dest,[])
        with tempfile.TemporaryDirectory() as d,patch.object(op.shutil,'which',return_value='fake_cli'),patch.object(op,'catalog_release',side_effect=['2026-11-18.0','2026-12-16.0']) as cat,patch.object(op,'fetch_box',side_effect=fetch),contextlib.redirect_stdout(io.StringIO()):
            out=Path(d)/'out';kw=dict(lat=0,lon=179.999,query_cap=2,remaining_queries=1)
            self.assertEqual(op.run(args(out,**kw)),2)
            self.assertEqual(op.run(args(out,resume=True,**kw)),0)
            self.assertEqual(used,['2026-11-18.0','2026-11-18.0']);self.assertEqual(cat.call_count,1)
    def test_website_clues_only(self):
        f=feature(websites=['https://example.com/contact','https://user:password@example.com','https://example.com/?token=abc','mailto:person@example.com','https://example.com/contact'])
        state,r=op.normalize_feature(f,(1.3,103.8),Scope(),'fixture')
        self.assertEqual(r['website_clues'],['https://example.com/contact']);self.assertNotIn('phones',r);self.assertNotIn('emails',r)
    def test_country_conflict(self):
        f=feature(address={'country':'ZM','freeform':'Example Road'})
        state,r=op.normalize_feature(f,(1.3,103.8),Scope(),'fixture','SG')
        self.assertEqual(state,'country_conflict');self.assertTrue(r['address_country_conflict'])
        with tempfile.TemporaryDirectory() as d:
            p=Path(d); fixture=p/'f.json';write_fixture(fixture,[f,feature('b')]);out=p/'out'
            with contextlib.redirect_stdout(io.StringIO()):self.assertEqual(op.run(args(out,fixture=str(fixture),country='SG')),0)
            m=json.loads((out/'manifest.json').read_text());self.assertEqual(m['unique_candidate_count'],1);self.assertEqual(m['country_conflict_count'],1)
    def test_expired_release_no_silent_switch(self):
        def fetch(exe,b,dest,**kwargs):raise RuntimeError('Release is no longer available')
        with tempfile.TemporaryDirectory() as d,patch.object(op.shutil,'which',return_value='fake_cli'),patch.object(op,'catalog_release',return_value='2026-11-18.0'),patch.object(op,'fetch_box',side_effect=fetch) as f,contextlib.redirect_stdout(io.StringIO()):
            out=Path(d)/'out';kw=dict(query_cap=3)
            self.assertEqual(op.run(args(out,**kw)),2)
            self.assertEqual(op.run(args(out,resume=True,retry_incomplete=True,**kw)),2)
            self.assertEqual(op.run(args(out,resume=True,retry_incomplete=True,**kw)),2)
            self.assertEqual(f.call_count,2)
            self.assertEqual(f.call_args.kwargs['release'],'2026-11-18.0')

    def test_endpoint_stress(self):
        rng=random.Random(20261213)
        maxerr=0
        for i in range(300000):
            lat=rng.uniform(-90,90);lon=rng.uniform(-180,180)
            if i%3000==0:lat=rng.choice([-89.9999999,89.9999999,90,-90]);lon=rng.choice([-180,180,179.99999,-179.99999])
            phi,lam=map(math.radians,(lat,lon));az=rng.random()*2*math.pi
            bound=rng.choice([500,1000,5000,10000]);sigma=bound/R
            # Independent 3D vector rotation, not the inverse Haversine implementation.
            u=(math.cos(phi)*math.cos(lam),math.cos(phi)*math.sin(lam),math.sin(phi));n=(-math.sin(phi)*math.cos(lam),-math.sin(phi)*math.sin(lam),math.cos(phi));e=(-math.sin(lam),math.cos(lam),0)
            v=tuple(u[j]*math.cos(sigma)+(n[j]*math.cos(az)+e[j]*math.sin(az))*math.sin(sigma) for j in range(3))
            dest=(math.degrees(math.atan2(v[2],math.hypot(v[0],v[1]))),math.degrees(math.atan2(v[1],v[0])))
            d=distance_m((lat,lon),dest);maxerr=max(maxerr,abs(d-bound))
            if not Scope(0,bound).contains(d) or Scope(bound,bound+1000,False).contains(d) or not Scope(bound,bound+1000).contains(d):self.fail(f'endpoint mismatch {i}: {bound} {d}')
            if i%100==0:
                bs=op.plan_boxes((lat,lon),Scope(0,bound))
                if not any(b.south-1e-9<=dest[0]<=b.north+1e-9 and b.west-1e-9<=dest[1]<=b.east+1e-9 for b in bs):self.fail('bbox missed exact boundary')
        print('300000 endpoint cases; maximum numerical error in metres:',maxerr)


class FetchBoxCliTests(unittest.TestCase):
    def _capture(self):
        captured = {}

        class FakeProc:
            returncode = 0

            def poll(self):
                return 0

        def fake_popen(cmd, stdout=None, stderr=None, env=None):
            captured['cmd'] = cmd
            captured['env'] = env
            return FakeProc()

        return captured, fake_popen

    def test_fetch_box_release_and_no_stac(self):
        with tempfile.TemporaryDirectory() as d:
            dest = Path(d) / 'out.json'
            dest.write_text('{}')
            box = op.plan_boxes((1.3, 103.8), Scope(0, 1000))[0]
            captured, fake_popen = self._capture()
            with patch.object(op.subprocess, 'Popen', fake_popen):
                op.fetch_box('fake_cli', box, dest, release='2026-11-18.0')
                self.assertIn('--release', captured['cmd'])
                self.assertIn('2026-11-18.0', captured['cmd'])
                op.fetch_box('fake_cli', box, dest, release='2026-11-18.0', no_stac=True)
                self.assertIn('--no-stac', captured['cmd'])

    def test_fetch_box_scrubs_cloud_env(self):
        import os
        with tempfile.TemporaryDirectory() as d:
            dest = Path(d) / 'out.json'
            dest.write_text('{}')
            box = op.plan_boxes((1.3, 103.8), Scope(0, 1000))[0]
            captured, fake_popen = self._capture()
            with patch.dict(os.environ, {'AWS_SECRET_ACCESS_KEY': 'x'}), patch.object(op.subprocess, 'Popen', fake_popen):
                op.fetch_box('fake_cli', box, dest, release='2026-11-18.0')
            self.assertNotIn('AWS_SECRET_ACCESS_KEY', captured['env'])


class QueryCapBoundTests(unittest.TestCase):
    def test_query_cap_above_80_refused(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(ValueError):
                op.run(args(Path(d), query_cap=81))


class ResumeMixedReleaseTests(unittest.TestCase):
    def test_resume_rejects_mixed_release(self):
        with tempfile.TemporaryDirectory() as d:
            out = Path(d) / 'out'
            with patch.object(op.shutil, 'which', return_value=None), contextlib.redirect_stdout(io.StringIO()):
                op.run(args(out))
            for name, release in [('attempt_0000_started.json', '2026-11-18.0'), ('attempt_0001_started.json', '2026-12-16.0')]:
                (out / name).write_text(json.dumps({'release': release, 'status': 'Interrupted', 'box_index': 0, 'box': {}}), encoding='utf-8')
            with self.assertRaises(ValueError):
                op.run(args(out, resume=True))


if __name__=='__main__':unittest.main(verbosity=2)
