import sys, tempfile, unittest
from pathlib import Path
from datetime import date
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
from v3_rules import *

class V32RulesTests(unittest.TestCase):
    def test_date_window(self):
        today=date(2026,12,13)
        self.assertTrue(signal_in_window(date(2025,12,13),today))
        self.assertFalse(signal_in_window(date(2025,12,12),today))
        self.assertFalse(signal_in_window(None,today))
        self.assertFalse(signal_in_window(date(2027,1,1),today))
        self.assertTrue(signal_in_window(date(2027,1,1),today,announced_future=True))
        self.assertTrue(signal_in_window(None,today,documented_current=True))
        self.assertTrue(signal_in_window(date(2023,2,28),date(2024,2,29)))
        with self.assertRaises(ValueError): signal_in_window('2026-12-13',today)
    def test_reason_and_bad_input(self):
        for v in (True,'500',float('nan'),float('inf'),-1,None):
            with self.subTest(v=v),self.assertRaises(ValueError): RatingInput('P000001',v)
        self.assertEqual(classify_rating(RatingInput('P000001',900,eligible=False)).status,'Excluded')
        self.assertEqual(classify_rating(RatingInput('P000001',None,distance_verified=False)).status,'Pending location')
        self.assertEqual(classify_rating(RatingInput('P000001',1000.4)).status,'Outside scope')
        self.assertEqual(classify_rating(RatingInput('P000001',900)).status,'Eligible')
    def test_inconsistent_status(self):
        for kw in ({'check_status':'Deep-checked','demand':'Not deep-checked'}, {'check_status':'Deep-checked','scale':'Not deep-checked'}, {'check_status':'Partial deep-check (provisional)','demand':'No signal'}):
            with self.subTest(kw=kw),self.assertRaises(ValueError): RatingInput('P000001',300,**kw)
    def test_scale_evidence(self):
        for basis in ('unknown','branch_only','foreign_registration_only','new_registration_only','group_affiliation_only'):
            with self.subTest(basis=basis),self.assertRaises(ValueError): RatingInput('P000001',300,scale='Large',scale_basis=basis)
        a=RatingInput('P000001',300,scale='Medium',scale_basis='local_workforce',public_contact_verified=True,target_industry=True)
        self.assertEqual((rate(a).grade,rate(a).score),('A',4))
    def test_ledger_normalization_truncation(self):
        l=RecallLedger(100); l.record(' Law  firm | A ','Completed',1)
        self.assertFalse(l.can_query('law firm|a '))
        l.record('office|tile1','Truncated',50)
        self.assertFalse(l.can_query(' OFFICE | TILE1 '))
        self.assertTrue(l.can_query('office|tile2'))
    def test_ledger_retry_limit_resume(self):
        l=RecallLedger(100); l.record('Office|A','Failed'); l.record('office|a','Interrupted')
        self.assertFalse(l.can_query('office|a'))
        self.assertFalse(RecallLedger(100,l.attempts).can_query(' Office |A '))
    def test_long_path(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(ValueError): make_run_directory(d,'x'*300)
            with self.assertRaises(ValueError): make_run_directory(Path(d)/('a'*100)/('b'*100),'hotel')
            self.assertTrue(make_run_directory(d,'hotel').is_dir())

if __name__=='__main__': unittest.main()
