import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
from v3_rules import *
from math import degrees
import unittest
import tempfile
from dataclasses import replace
from datetime import date


def row(n=1, **kw):
    if kw.get('scale') in {'Medium','Large'} or kw.get('provisional_scale_clue'):
        kw.setdefault('scale_basis','local_workforce')
    return RatingInput(f'P{n:06d}',kw.pop('distance',900),**kw)


class RulesTests(unittest.TestCase):
    def test_default(self):
        self.assertEqual(plan_scope(),(Scope(0,1000),None))
    def test_one_km_raw(self):
        for value,accepted in [(999.9,True),(1000,True),(1000.4,False)]:
            with self.subTest(value=value): self.assertEqual(Scope().contains(value),accepted)
        self.assertEqual(display_distance(1000.4),1000)
    def test_band(self):
        a,b=plan_scope(Scope(0,10000))
        self.assertTrue(a.contains(5000));self.assertFalse(b.contains(5000));self.assertTrue(b.contains(5000.0001))
        self.assertFalse(Scope(6000,10000).contains(5500));self.assertTrue(Scope(6000,10000).contains(6000))
        self.assertTrue(b.contains(10000));self.assertFalse(b.contains(10000.1))
    def test_explicit_and_whole(self):
        self.assertEqual(plan_scope(Scope(6000,10000)),(Scope(6000,10000),None))
        self.assertEqual(plan_scope(Scope(0,10000),True),(Scope(0,10000),None))
    def test_bad_scope(self):
        for args in [(-1,1000),(1000,999),(float('nan'),1000),(1,1,False),(0,float('inf'))]:
            with self.subTest(args=args),self.assertRaises(ValueError): Scope(*args)
    def test_haversine(self):
        for meters in [499.9,500.4,999.9,1000.4,5000.0001]:
            with self.subTest(meters=meters): self.assertAlmostEqual(distance_m((0,0),(degrees(meters/R),0)),meters,places=8)
        self.assertAlmostEqual(distance_m((0,179.999),(0,-179.999)),222.389853,places=4)
    def test_computed_endpoint_membership(self):
        for bound in (500, 1000, 5000, 10000):
            actual = distance_m((0,0),(degrees(bound/R),0))
            with self.subTest(bound=bound):
                self.assertTrue(Scope(0,bound).contains(actual))
                self.assertFalse(Scope(bound,bound+1000,False).contains(actual))
                self.assertTrue(Scope(bound,bound+1000,True).contains(actual))
                self.assertFalse(Scope(0,bound).contains(bound+0.00001))
                self.assertTrue(Scope(bound,bound+1000,False).contains(bound+0.00001))
        self.assertFalse(Scope().contains(-1e-10))
        self.assertEqual(rate(row(distance=500+1e-12)).score,1)
        self.assertEqual(rate(row(distance=500+0.00001)).score,0)
    def test_unknown_points(self):
        for point in [None,(91,0),(0,181),(float('nan'),0),('0',1),(False,0)]:
            with self.subTest(point=point): self.assertIsNone(distance_m((0,0),point))
    def test_raw_scoring_distance(self):
        self.assertEqual(rate(row(distance=500)).score,1)
        self.assertEqual(rate(row(distance=500.4)).score,0)
        self.assertEqual(display_distance(500.4),500)
        self.assertIsNone(rate(row(distance=1000.4)))
    def test_no_rating_pending_or_excluded(self):
        self.assertIsNone(rate(row(distance_verified=False)))
        self.assertIsNone(rate(row(eligible=False)))
        self.assertIsNone(rate(row(distance=None,distance_verified=False)))
    def test_demand_and_grade(self):
        explicit=row(demand='Explicit',check_status='Deep-checked',target_industry=True)
        self.assertEqual(rate(explicit).grade,'A');self.assertEqual(rate(explicit).score,4)
        self.assertEqual(rate(replace(explicit,demand='Possible')).score,2)
        self.assertEqual(rate(replace(explicit,demand='Possible')).grade,'B')
        self.assertEqual(rate(replace(explicit,demand='Unknown')).grade,'C')
    def test_a_without_demand_is_valid(self):
        a = row(distance=300, target_industry=True, scale='Medium', public_contact_verified=True)
        self.assertEqual((rate(a).score, rate(a).grade), (4, 'A'))
    def test_branch_only_is_context(self):
        for items in [('branch_only',),('foreign_registration_only','new_registration_only'),('generic_hiring','outbound_only')]:
            with self.subTest(items=items):
                self.assertEqual(classify_demand(items, True),'No signal')
                self.assertEqual(classify_demand(items),'Unknown')
        self.assertEqual(classify_demand(['branch_only','documented_cross_region_local_opportunity']), 'Possible')
        self.assertEqual(classify_demand(['documented_cross_region_local_opportunity','documented_inbound_visit']), 'Explicit')
        self.assertEqual(classify_demand(['unknown'], True), 'Unknown')
    def test_domestic_signal_windows_and_current_external_branch(self):
        as_of=date(2026,12,15)
        self.assertEqual(dated_demand([{'signal':'new_branch','date':date(2025,1,1)}],as_of,True)[0],'Possible')
        self.assertEqual(dated_demand([{'signal':'new_branch','date':date(2025,1,1)}],as_of,True,['Travel agencies and groups'])[0],'No signal')
        self.assertEqual(dated_demand([{'signal':'relocation','date':date(2025,1,1)}],as_of,True)[0],'No signal')
        self.assertEqual(dated_demand([{'signal':'other_city_branch','date':None,'documented_current':True}],as_of,True)[0],'Possible')
        self.assertEqual(dated_demand([{'signal':'foreign_registration_only','date':as_of}],as_of,True)[0],'No signal')
    def test_equal_markets(self):
        # No country/registry parameter, identical validated inputs always produce identical rating.
        a=row(demand='Explicit',check_status='Deep-checked',public_contact_verified=True)
        self.assertEqual(rate(a),rate(replace(a,premise_id='P000002')))
    def test_contact_and_verification(self):
        self.assertEqual(rate(row(public_contact_verified=True)).score,1)
        self.assertEqual(rate(row(verification='Two sources agree')).score,1)
        self.assertEqual(rate(row(verification='Needs verification')).score,0)
    def test_internal_account_scoring_not_supported(self):
        self.assertEqual(rate(row()).grade,'C')
        with self.assertRaises(TypeError): row(confirmed_old=True)
        with self.assertRaises(TypeError): row(historical_room_nights=4)
    def test_provisional_guard(self):
        with self.assertRaises(ValueError):row(demand='Explicit')
        with self.assertRaises(ValueError):row(check_status='Deep-checked',provisional_scale_clue=True)
        with self.assertRaises(ValueError):row(public_contact_verified='yes')
        self.assertEqual(rate(row(provisional_scale_clue=True)).score,1)
    def test_cap_after_scope(self):
        r=[row(1,distance=1000.4),row(2,distance=20,eligible=False),row(3,distance=30),row(4,distance=20),row(5,distance=30)]
        keep,capped=retain_candidates(r,cap=2)
        self.assertEqual([i.premise_id for i in keep],['P000004','P000003'])
        self.assertEqual([i.premise_id for i in capped],['P000005'])
        with self.assertRaises(ValueError):retain_candidates([row(),row()])
    def test_default_candidate_cap(self):
        keep,capped=retain_candidates([row(n,distance=n) for n in range(1,202)])
        self.assertEqual((len(keep),len(capped)),(200,1))
    def test_rank(self):
        rows=[row(1,distance=300),row(2,distance=400,scale='Large'),row(3,distance=200,scale='Medium'),row(4,distance=700,target_industry=True,public_contact_verified=True,verification='Two sources agree',scale='Large')]
        self.assertEqual([r.premise_id for r,_ in rank_candidates(rows)],['P000004','P000002','P000003','P000001'])
    def test_deep_cap_and_resume(self):
        rows=[row(1),row(2,target_industry=True),row(3,check_status='Deep-checked')]
        self.assertEqual(pick_deepchecks(rows,ordinary_cap=1),['P000002'])
        self.assertEqual(pick_deepchecks(rows,ordinary_cap=1,used_ordinary=['P999999']),[])
    def test_shared_caps(self):
        rows=[row(i) for i in range(1,145)]
        new=pick_deepchecks(rows)
        self.assertEqual(len(new),100); self.assertEqual(len(set(new)),100)
    def test_blocked_retry_and_true_zero(self):
        ledger=RecallLedger(3);ledger.record('office|A','Blocked');ledger.record('office|A','Completed',0);ledger.record('company|B','Truncated',50)
        self.assertEqual(ledger.summary(['office|A','company|B','company|C']),{'office|A':('Completed',0),'company|B':('Truncated',50),'company|C':('Not attempted',None)})
        self.assertFalse(ledger.can_query('company|C'))
        self.assertEqual(RecallLedger(3,ledger.attempts).latest(),ledger.latest())
    def test_invalid_ledger(self):
        ledger=RecallLedger(4)
        for args in [('a','Blocked',0),('a','Completed',None),('a','Completed',-1),('a','Unknown',None)]:
            with self.subTest(args=args),self.assertRaises(ValueError): ledger.record(*args)
        ledger.record('a','Completed',0)
        with self.assertRaises(ValueError):ledger.record('a','Completed',0)
        self.assertEqual(len(ledger.attempts),1)
    def test_run_directory(self):
        with tempfile.TemporaryDirectory() as root:
            a=make_run_directory(root,'Hotel_Corporate_Default_20261213');(a/'marker').write_text('keep')
            b=make_run_directory(root,'Hotel_Corporate_Default_20261213')
            self.assertEqual(b.name,a.name+'_2');self.assertEqual((a/'marker').read_text(),'keep')
            for bad in ['../a','CON','a/b','a\\b','a:','a.']:
                with self.subTest(bad=bad),self.assertRaises(ValueError):make_run_directory(root,bad)


class MutantRegressionTests(unittest.TestCase):
    def test_stem_over_80_utf16_units_refused(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(ValueError):
                make_run_directory(Path(d), 'x' * 100)

    def test_signal_in_window_leap_day_clip(self):
        self.assertFalse(signal_in_window(date(2023, 2, 27), date(2024, 2, 29)))
        self.assertTrue(signal_in_window(date(2023, 2, 28), date(2024, 2, 29)))

    def test_recall_ledger_key_nfkc(self):
        self.assertEqual(RecallLedger.normalize_key('office|１２'), RecallLedger.normalize_key('office|12'))


if __name__=='__main__':unittest.main(verbosity=2)
