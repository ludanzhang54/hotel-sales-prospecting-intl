"""Round-3 regression tests pinned from the third-round review (R3-9 survivors).

Covers the three surviving mutations (A-grade threshold, total run-path limit,
ledger version on resume), the expired demand event, the Small + scale-clue
contradiction, and NaN/blank column handling in premise_fields.
"""
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))

import premise_fields as F
import v3_rules as V

TODAY = date(2026, 12, 13)


class AThresholdTests(unittest.TestCase):
    def test_three_points_is_b_not_a(self):
        row = V.RatingInput('P000001', 300, target_industry=True, public_contact_verified=True)
        rating = V.rate(row)
        self.assertEqual((rating.grade, rating.score), ('B', 3))
        self.assertNotIn('A', (rating.grade,))

    def test_four_points_is_a(self):
        row = V.RatingInput('P000001', 300, target_industry=True, public_contact_verified=True,
                            scale='Medium', scale_basis='local_workforce')
        rating = V.rate(row)
        self.assertEqual((rating.grade, rating.score), ('A', 4))

    def test_a_allows_no_demand_signal(self):
        row = V.RatingInput('P000001', 300, target_industry=True, public_contact_verified=True,
                            scale='Medium', scale_basis='local_workforce')
        self.assertEqual(V.classify_rating(row).status, 'Eligible')


class PathTotalTests(unittest.TestCase):
    def test_run_dir_path_over_180_utf16_units_is_refused(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d) / ('p' * 200)
            with self.assertRaises(ValueError):
                V.make_run_directory(root, 'hotel')

    def test_short_stem_is_accepted(self):
        with tempfile.TemporaryDirectory() as d:
            path = V.make_run_directory(d, 'hotel')
            self.assertTrue(path.is_dir())

    def test_final_path_limit_is_full_path_260(self):
        root = Path(tempfile.mkdtemp())
        long_name = 'x' * 300
        p = root / long_name
        bad = V.check_final_paths([p])
        self.assertEqual(bad, [str(p.resolve())])


class LedgerVersionTests(unittest.TestCase):
    def test_load_ledger_refuses_version_change(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / 'ledger.json'
            led = V.RecallLedger(10)
            led.record('office|one', 'Completed', 5)
            V.save_ledger(led, path)
            import json
            data = json.loads(path.read_text(encoding='utf-8'))
            data['version'] = 999
            path.write_text(json.dumps(data), encoding='utf-8')
            with self.assertRaises(ValueError):
                V.load_ledger(path)

    def test_load_ledger_refuses_digest_change(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / 'ledger.json'
            led = V.RecallLedger(10)
            led.record('office|one', 'Completed', 5)
            V.save_ledger(led, path)
            import json
            data = json.loads(path.read_text(encoding='utf-8'))
            data['attempts'][0][2] = 99
            path.write_text(json.dumps(data), encoding='utf-8')
            with self.assertRaises(ValueError):
                V.load_ledger(path)

    def test_load_ledger_refuses_cap_change(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / 'ledger.json'
            led = V.RecallLedger(10)
            led.record('office|one', 'Completed', 5)
            V.save_ledger(led, path)
            with self.assertRaises(ValueError):
                V.load_ledger(path, cap=90)


class ExpiredEventTests(unittest.TestCase):
    def test_expired_event_is_dropped_and_reported(self):
        facts = [{'signal': 'documented_inbound_visit', 'date': date(2024, 1, 1)}]
        demand, expired = V.dated_demand(facts, TODAY)
        self.assertEqual(demand, 'Unknown')
        self.assertEqual(expired, ['documented_inbound_visit'])

    def test_current_event_still_scores(self):
        facts = [{'signal': 'documented_inbound_visit', 'date': date(2026, 1, 1)}]
        demand, expired = V.dated_demand(facts, TODAY)
        self.assertEqual(demand, 'Explicit')
        self.assertEqual(expired, [])


class SmallScaleClueTests(unittest.TestCase):
    def test_small_with_scale_clue_is_rejected(self):
        with self.assertRaises(ValueError):
            V.RatingInput('P000001', 300, scale='Small', provisional_scale_clue=True)

    def test_medium_with_scale_clue_is_accepted(self):
        row = V.RatingInput('P000001', 300, scale='Medium', scale_basis='local_workforce',
                            provisional_scale_clue=True, check_status='Provisional')
        self.assertIn('Scale: Medium', V.rate(row).reasons)


class NaNColumnTests(unittest.TestCase):
    def test_is_blank_treats_nan_as_blank(self):
        self.assertTrue(F.is_blank(float('nan')))
        self.assertTrue(F.is_blank(float('inf')))
        self.assertTrue(F.is_blank('nan'))
        self.assertFalse(F.is_blank('value'))

    def test_all_nan_column_is_dropped_without_disclosure(self):
        headers = ['A', 'B']
        rows = [{'A': 'x', 'B': float('nan')}, {'A': 'y', 'B': float('nan')}]
        keep, dropped = F.visible_columns(headers, rows)
        self.assertIn('A', keep)
        self.assertNotIn('B', keep)
        self.assertNotIn('B', dropped)

    def test_all_blank_column_is_dropped_without_disclosure(self):
        headers = ['A', 'B']
        rows = [{'A': 'x', 'B': None}, {'A': 'y', 'B': ''}]
        keep, dropped = F.visible_columns(headers, rows)
        self.assertIn('A', keep)
        self.assertNotIn('B', keep)
        self.assertNotIn('B', dropped)


if __name__ == '__main__':
    unittest.main()
