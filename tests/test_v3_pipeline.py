"""v3.2 integration acceptance checks (offline, no network).

Each test states one behaviour that the integrated pipeline must keep. Network paths
(locate/Wikidata/official page) are exercised with stubbed responses; the real
end-to-end runs are recorded separately in the acceptance report.
"""
import io
import json
import math
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))

import country_profiles
import deliver_v3
import locate as locate_mod
import premise_fields as F
import v3_pipeline
import v3_rules as V


TODAY = date(2026, 12, 13)


def row(**kw):
    base = dict(hotel={'name': 'Test Hotel', 'country': 'SG', 'address': '1 Test Road',
                       'band_label': '0-1 km'},
                profile=country_profiles.channel_plan('SG'), rows=[], excluded=[], pending=[],
                evidence=[], constants={}, notes={}, limits=[],
                recall={'channel': 'test', 'release': 'test'},
                location={'status': 'Located', 'source': 'test', 'evidence_url': 'https://example.test'},
                run_id='TEST-1', generated='2026-12-13T00:00:00')
    base.update(kw)
    return base


def prospect(i, grade='C', phone='Unknown'):
    return {'Premise ID': f'P{i:06d}', 'Company': f'Company {i}', 'Customer type(s)': 'Corporate accounts',
            'Grade': grade, 'Score': 2 if grade == 'B' else 1, 'Check status': 'Provisional',
            'Grade reasons': 'Within 500 m', 'Visit reason': 'None established', 'Distance (m)': 100 + i,
            'Building group': 'Test Tower', 'Operating address': f'{i} Test Road, Singapore 018956',
            'District': 'Singapore', 'Preferred contact route': 'Reception / manual verification',
            'Phone': phone, 'Business messaging': 'Unknown', 'Email': 'Unknown', 'Website': 'Unknown',
            'Public enquiry form': 'Unknown', 'Contact or department': 'Unknown', 'Contact source': 'Unknown',
            'Industry': 'Other', 'Main business': 'Unknown', 'Other-city/overseas offices or clients': 'Unknown',
            'Demand signals': 'Unknown', 'Scale clue': 'Unknown', 'Verification': 'Needs verification',
            'Lead source': 'test', 'Collected on': '2026-12-13',
            'Coordinates': '1.0, 103.0', 'Coordinate source': 'test', 'Identity status': 'Unverified',
            'Evidence': 'test'}


def clue(name='Example Office', lat=1.2825, lon=103.8600, sid='s1', category='professional_service'):
    return {'source_id': sid, 'name': name, 'point': [lat, lon],
            'addresses': [{'freeform': '1 Example Road, Singapore 018956', 'locality': 'Singapore'}],
            'basic_category': category, 'taxonomy': {}, 'release': 'test-release', 'confidence': 0.8}


# --------------------------------------------------------------------- scope
class ScopeTests(unittest.TestCase):
    def test_default_band_is_one_kilometre(self):
        self.assertEqual(V.Scope(), V.Scope(0, 1000))

    def test_upper_endpoint_inclusive_and_rounding(self):
        self.assertTrue(V.Scope(0, 1000).contains(1000))
        self.assertFalse(V.Scope(0, 1000).contains(1000.001))
        self.assertEqual(V.display_distance(499.6), 500)
        self.assertIsNone(V.display_distance(None))

    def test_invalid_band_rejected(self):
        for lower, upper in ((10, 5), (-1, 5)):
            with self.subTest(lower=lower, upper=upper), self.assertRaises(ValueError):
                V.Scope(lower, upper)

    def test_distance_no_guess(self):
        self.assertIsNone(V.distance_m((1.0, 103.0), None))
        self.assertIsNone(V.distance_m(None, (1.0, 103.0)))
        self.assertAlmostEqual(V.distance_m((1.0, 103.0), (1.0, 103.0)), 0.0, places=6)

    def test_domestic_scope_parsing(self):
        self.assertEqual(v3_pipeline.parse_scope('6-10 km'),V.Scope(6000,10000))
        self.assertEqual(v3_pipeline.parse_scope('500 m to 1 km'),V.Scope(500,1000))
        self.assertEqual(v3_pipeline.parse_scope('over 5 to 10 km'),V.Scope(5000,10000,False))
        with self.assertRaises(SystemExit):v3_pipeline.parse_scope('6 km to 100 m')
        self.assertFalse(v3_pipeline.parse_scope('over 5 to 10 km').contains(5000))
    def test_domestic_industries_by_type(self):
        self.assertFalse(v3_pipeline.is_target_industry('Travel/events',['Corporate accounts']))
        self.assertTrue(v3_pipeline.is_target_industry('Education/training',['Meetings and exhibitions']))
        self.assertTrue(v3_pipeline.is_target_industry('Finance',['Corporate accounts']))
        self.assertFalse(v3_pipeline.is_target_industry('Other',['Meetings and exhibitions']))
    def test_band_parser(self):
        self.assertEqual(v3_pipeline.parse_band('1 km'), 1000)
        self.assertEqual(v3_pipeline.parse_band('500 m'), 500)
        with self.assertRaises(SystemExit):
            v3_pipeline.parse_band('zero')


# ------------------------------------------------------------------- demand
class DemandTests(unittest.TestCase):
    def test_expired_event_cannot_score(self):
        demand, expired = V.dated_demand(
            [{'signal': 'documented_inbound_visit', 'date': date(2024, 1, 1)}], TODAY)
        self.assertEqual(demand, 'Unknown')
        self.assertEqual(expired, ['documented_inbound_visit'])

    def test_window_edge_is_inclusive(self):
        demand, expired = V.dated_demand(
            [{'signal': 'documented_inbound_visit', 'date': date(2025, 12, 13)}], TODAY)
        self.assertEqual(demand, 'Explicit')
        self.assertEqual(expired, [])

    def test_announced_future_and_current_are_kept(self):
        self.assertEqual(V.dated_demand([{'signal': 'documented_inbound_visit', 'date': date(2027, 3, 1),
                                          'announced_future': True}], TODAY)[0], 'Explicit')
        self.assertEqual(V.dated_demand([{'signal': 'documented_local_project_with_travel_context',
                                          'documented_current': True}], TODAY)[0], 'Possible')

    def test_branch_only_is_context(self):
        self.assertEqual(V.classify_demand({'branch_only'}), 'Unknown')
        self.assertEqual(V.classify_demand({'branch_only'}, completed=True), 'No signal')

    def test_unknown_signal_class_rejected(self):
        with self.assertRaises(ValueError):
            V.classify_demand({'invented_signal'})


# ------------------------------------------------------------------- rating
class RatingTests(unittest.TestCase):
    def test_four_states(self):
        self.assertEqual(V.classify_rating(V.RatingInput('P000001', 900)).status, 'Eligible')
        self.assertEqual(V.classify_rating(V.RatingInput('P000001', 900, eligible=False)).status, 'Excluded')
        self.assertEqual(V.classify_rating(V.RatingInput('P000001', 1200)).status, 'Outside scope')
        self.assertEqual(V.classify_rating(V.RatingInput('P000001', None, distance_verified=False)).status,
                         'Pending location')

    def test_pending_location_is_not_rated(self):
        decision = V.classify_rating(V.RatingInput('P000001', None, distance_verified=False))
        self.assertIsNone(decision.rating)

    def test_a_threshold_is_four_points(self):
        four = V.RatingInput('P000001', 300, target_industry=True, scale='Medium',
                             scale_basis='local_workforce', public_contact_verified=True)
        self.assertEqual((V.rate(four).grade, V.rate(four).score), ('A', 4))
        three = V.RatingInput('P000001', 300, target_industry=True,
                              public_contact_verified=True)
        self.assertEqual((V.rate(three).grade, V.rate(three).score), ('B', 3))

    def test_small_with_scale_clue_is_rejected(self):
        with self.assertRaises(ValueError):
            V.RatingInput('P000001', 300, scale='Small', provisional_scale_clue=True)

    def test_scale_requires_substantive_basis(self):
        with self.assertRaises(ValueError):
            V.RatingInput('P000001', 300, scale='Large', scale_basis='branch_only')

    def test_duplicate_ids_stop_the_run(self):
        rows = [V.RatingInput('P000001', 300), V.RatingInput('P000001', 400)]
        with self.assertRaises(ValueError):
            V.retain_candidates(rows)


# --------------------------------------------------------------- selection
class SelectionTests(unittest.TestCase):
    def test_deepcheck_ties_ignore_size(self):
        rows = [V.RatingInput('P000001', 900, scale='Large', scale_basis='local_workforce'),
                V.RatingInput('P000002', 200)]
        new = V.pick_deepchecks(rows, ordinary_cap=10)
        self.assertEqual(new, ['P000002', 'P000001'])

    def test_deepcheck_orders_by_score_first(self):
        rows = [V.RatingInput('P000001', 100, target_industry=True, public_contact_verified=True),
                V.RatingInput('P000002', 900)]
        new = V.pick_deepchecks(rows, ordinary_cap=10)
        self.assertEqual(new, ['P000001', 'P000002'])

    def test_used_slots_are_not_reselected(self):
        rows = [V.RatingInput('P000001', 100), V.RatingInput('P000002', 200)]
        new = V.pick_deepchecks(rows, ordinary_cap=10, used_ordinary={'P000002'})
        self.assertEqual(new, ['P000001'])

    def test_retain_keeps_nearest_and_reports_rest(self):
        rows = [V.RatingInput(f'P{i:06d}', 100 + i) for i in range(1, 201)]
        kept, rest = V.retain_candidates(rows, cap=5)
        self.assertEqual(len(kept), 5)
        self.assertEqual(len(rest), 195)
        self.assertEqual([r.distance for r in kept], [101, 102, 103, 104, 105])


# ------------------------------------------------------------------- ledger
class LedgerTests(unittest.TestCase):
    def test_ledger_roundtrip(self):
        with tempfile.TemporaryDirectory() as d:
            led = V.RecallLedger(100)
            led.record('office|one', 'Completed', 12)
            path = V.save_ledger(led, Path(d) / 'ledger.json')
            self.assertEqual(V.load_ledger(path).attempts, led.attempts)

    def test_ledger_tamper_is_refused(self):
        with tempfile.TemporaryDirectory() as d:
            led = V.RecallLedger(100)
            led.record('office|one', 'Completed', 12)
            path = V.save_ledger(led, Path(d) / 'ledger.json')
            data = json.loads(path.read_text(encoding='utf-8'))
            data['attempts'][0][2] = 99
            path.write_text(json.dumps(data), encoding='utf-8')
            with self.assertRaises(ValueError):
                V.load_ledger(path)

    def test_ledger_cap_change_is_refused(self):
        with tempfile.TemporaryDirectory() as d:
            led = V.RecallLedger(100)
            led.record('office|one', 'Completed', 12)
            path = V.save_ledger(led, Path(d) / 'ledger.json')
            with self.assertRaises(ValueError):
                V.load_ledger(path, cap=90)

    def test_opaque_key_hides_case_sensitive_value(self):
        a, b = V.opaque_key('AbC'), V.opaque_key('abc')
        self.assertNotEqual(a, b)
        self.assertTrue(a.startswith('sha256:'))
        with self.assertRaises(ValueError):
            V.opaque_key('')

# --------------------------------------------------------------- addresses
class AddressTests(unittest.TestCase):
    def test_hk_has_no_postcode(self):
        self.assertIsNone(F.postal('HK', '999077'))
        self.assertEqual(F.postal('SG', '018956'), '018956')

    def test_address_postcode_extraction(self):
        self.assertEqual(F.postal_from_address('10 Bayfront Avenue, Singapore 018956', 'SG'), '018956')
        self.assertEqual(F.postal_from_address('8 Finance Street, Central, Hong Kong', 'HK'), None)

    def test_different_buildings_are_not_the_same(self):
        self.assertFalse(F.same_premise('1 Alpha Tower, 1 Alpha Road, Singapore 111111',
                                        '2 Beta Tower, 1 Alpha Road, Singapore 111111', 'SG'))

    def test_shared_postcode_survives_merge(self):
        self.assertTrue(F.same_premise('1 Alpha Road, Singapore 111111',
                                       'Unit 2, 1 Alpha Rd, Singapore 111111', 'SG'))

    def test_all_blank_column_dropped(self):
        keep, dropped = F.visible_columns(['A', 'B', 'C'],
                                          [{'A': 'x', 'B': None, 'C': '1'}, {'A': 'y', 'B': float('nan'), 'C': '2'}])
        self.assertIn('A', keep)
        self.assertNotIn('B', keep)
        self.assertNotIn('B', dropped)

    def test_constant_missing_value_disclosed(self):
        keep, dropped = F.visible_columns(['A', 'B'], [{'A': 'x', 'B': 'Unknown'}, {'A': 'y', 'B': 'Unknown'}])
        self.assertNotIn('B', keep)
        self.assertEqual(dropped['B'], 'Unknown')


# --------------------------------------------------------- country profiles
class CountryTests(unittest.TestCase):
    def test_singapore_is_configured(self):
        plan = country_profiles.channel_plan('SG')
        self.assertTrue(plan['configured'])
        self.assertEqual(plan['registry']['authority'], 'ACRA')
        self.assertEqual(len(plan['groups']), 4)

    def test_unknown_country_gets_generic_and_reports_gap(self):
        plan = country_profiles.channel_plan('ZZ')
        self.assertFalse(plan['configured'])
        self.assertTrue(plan['gaps'])
        self.assertEqual(plan['country'], 'ZZ')

    def test_alias_resolves(self):
        self.assertEqual(country_profiles.channel_plan('UK')['country'], 'GB')
        self.assertEqual(country_profiles.channel_plan('hk')['country'], 'HK')


# ------------------------------------------------------------------- locate
def fake_fetch(pages):
    def _fetch(url, limit=locate_mod.MAX_BYTES, timeout=20):
        for key, body in pages.items():
            if key in url:
                return body.encode('utf-8') if isinstance(body, str) else body
        raise RuntimeError('unexpected URL ' + url)
    return _fetch


class LocateTests(unittest.TestCase):
    def test_jsonld_hotel_is_located(self):
        html = ('<html><title>Test Hotel</title><script type="application/ld+json">'
                '{"@type":"Hotel","name":"Test Hotel","geo":{"latitude":1.2825,"longitude":103.86}}</script></html>')
        with patch.object(locate_mod, '_fetch', side_effect=fake_fetch({'example.test': html})):
            loc, reason = locate_mod.official_locate('https://example.test/hotel', 'Test Hotel', 'SG')
        self.assertIsNotNone(loc)
        self.assertAlmostEqual(loc['lat'], 1.2825)

    def test_unrelated_page_coordinates_are_refused(self):
        html = ('<html><title>Coffee Shop</title><meta property="place:location:latitude" content="1.30">'
                '<meta property="place:location:longitude" content="103.80"></html>')
        with patch.object(locate_mod, '_fetch', side_effect=fake_fetch({'example.test': html})):
            loc, reason = locate_mod.official_locate('https://example.test/shop', 'Test Hotel', 'SG')
        self.assertIsNone(loc)
        self.assertIn('does not identify', reason)

    def test_conflicting_official_points_are_refused(self):
        html = ('<html><title>Test Hotel</title><script type="application/ld+json">'
                '[{"@type":"Hotel","geo":{"latitude":1.2825,"longitude":103.86}},'
                '{"@type":"Hotel","geo":{"latitude":1.30,"longitude":103.90}}]</script></html>')
        with patch.object(locate_mod, '_fetch', side_effect=fake_fetch({'example.test': html})):
            loc, reason = locate_mod.official_locate('https://example.test/hotel', 'Test Hotel', 'SG')
        self.assertIsNone(loc)
        self.assertIn('Conflicting', reason)

    def test_coarse_wikidata_precision_is_pending(self):
        search = {'search': [{'id': 'Q1', 'label': 'Test Hotel', 'description': 'hotel in Singapore'}]}
        entity = {'entities': {'Q1': {'labels': {'en': {'value': 'Test Hotel'}},
                                      'claims': {'P625': [{'mainsnak': {'datavalue': {'value': {
                                          'latitude': 1.28, 'longitude': 103.86, 'precision': 0.01}}}}]}}}}
        pages = {'wbsearchentities': json.dumps(search), 'Special:EntityData/Q1': json.dumps(entity)}
        with patch.object(locate_mod, '_fetch', side_effect=fake_fetch(pages)):
            loc, alternatives, reason = locate_mod.wikidata_locate('Test Hotel', 'SG')
        self.assertIsNone(loc)
        self.assertIn('precision', reason)

    def test_wrong_country_entity_is_skipped(self):
        search = {'search': [{'id': 'Q9', 'label': 'Test Hotel', 'description': 'hotel in Ohio, United States'}]}
        with patch.object(locate_mod, '_fetch', side_effect=fake_fetch({'wbsearchentities': json.dumps(search)})):
            loc, alternatives, reason = locate_mod.wikidata_locate('Test Hotel', 'SG')
        self.assertIsNone(loc)
        self.assertEqual(alternatives, [])

    def test_disagreeing_sources_stay_unresolved(self):
        official = {'status': 'Located', 'name': 'Test Hotel', 'country': 'SG', 'lat': 1.20, 'lon': 103.70,
                    'source': 'official', 'evidence_url': 'https://example.test', 'precision_m': None,
                    'address': '', 'website': '', 'reason': 'ok'}
        wiki = {'status': 'Located', 'name': 'Test Hotel', 'country': 'SG', 'lat': 1.30, 'lon': 103.90,
                'source': 'wikidata', 'evidence_url': 'https://wikidata.test/Q1', 'precision_m': 10,
                'address': '', 'website': '', 'reason': 'ok'}
        with patch.object(locate_mod, 'official_locate', return_value=(official, '')), \
             patch.object(locate_mod, 'wikidata_locate', return_value=(wiki, [], '')):
            result = locate_mod.locate('Test Hotel', 'SG', 'https://example.test')
        self.assertEqual(result.status, 'Unresolved')
        self.assertIsNone(result.point)

    def test_no_evidence_is_pending_not_guessed(self):
        with patch.object(locate_mod, 'official_locate', return_value=(None, 'none')), \
             patch.object(locate_mod, 'wikidata_locate', return_value=(None, [], 'none')):
            result = locate_mod.locate('Test Hotel', 'SG')
        self.assertEqual(result.status, 'Pending location')
        self.assertIsNone(result.lat)


# ---------------------------------------------------------------- pipeline
class PipelineRowsTests(unittest.TestCase):
    def test_professional_office_is_kept(self):
        rows, excluded, pending = v3_pipeline.rows_from_clues([clue()], (1.2825, 103.8600), 'SG', TODAY, 1000)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['Industry'], 'Consulting/legal/accounting')
        self.assertTrue(rows[0]['Target industry'])

    def test_missing_point_is_pending_not_zero(self):
        bad = clue()
        bad['point'] = None
        rows, excluded, pending = v3_pipeline.rows_from_clues([bad], (1.2825, 103.8600), 'SG', TODAY, 1000)
        self.assertEqual(rows, [])
        self.assertEqual(len(pending), 1)
        self.assertIn('No provider point', pending[0]['Reason'])

    def test_outside_band_is_excluded(self):
        far = clue(lat=1.30, lon=103.90)
        rows, excluded, pending = v3_pipeline.rows_from_clues([far], (1.2825, 103.8600), 'SG', TODAY, 1000)
        self.assertEqual(rows, [])
        self.assertTrue(any('Outside scope' in e['Reason'] for e in excluded))

    def test_cafe_is_excluded(self):
        rows, excluded, pending = v3_pipeline.rows_from_clues([clue(name='Sunrise Cafe', category='cafe')],
                                                              (1.2825, 103.8600), 'SG', TODAY, 1000)
        self.assertEqual(rows, [])
        self.assertTrue(excluded)

    def test_duplicate_rows_collapse(self):
        rows, excluded, pending = v3_pipeline.rows_from_clues([clue(), clue()], (1.2825, 103.8600), 'SG', TODAY, 1000)
        self.assertEqual(len(rows), 1)

    def test_ids_are_stable_across_runs(self):
        a = v3_pipeline.rows_from_clues([clue()], (1.2825, 103.8600), 'SG', TODAY, 1000)[0][0]
        b = v3_pipeline.rows_from_clues([clue()], (1.2825, 103.8600), 'SG', TODAY, 1000)[0][0]
        self.assertEqual(a['Premise ID'], b['Premise ID'])

    def test_provisional_rows_never_get_visit_reason(self):
        rows = v3_pipeline.rows_from_clues([clue()], (1.2825, 103.8600), 'SG', TODAY, 1000)[0]
        v3_pipeline.rate_rows(rows, TODAY)
        self.assertEqual(rows[0]['Check status'], 'Provisional')
        self.assertEqual(rows[0]['Visit reason'], 'None established')
        self.assertEqual(rows[0]['Grade'], 'B')

    def test_unknown_category_has_no_industry_point(self):
        rows = v3_pipeline.rows_from_clues([clue(category='corporate_or_business_office')],
                                           (1.2825, 103.8600), 'SG', TODAY, 1000)[0]
        self.assertEqual(rows[0]['Industry'], 'Other')
        self.assertFalse(rows[0]['Target industry'])

    def test_supplied_csv_roundtrip(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / 'premises.csv'
            path.write_text('name,lat,lon,address,category,source_url,provider,collected_on\n'
                            'Example Pte Ltd,1.2830,103.8605,1 Example Road,professional_service,'
                            'https://directory.example/example,Test Directory,2026-12-14\n', encoding='utf-8')
            rows = v3_pipeline.load_premises_csv(path)
            self.assertEqual(rows[0]['name'], 'Example Pte Ltd')
            self.assertEqual(rows[0]['point'], [1.283, 103.8605])


# ---------------------------------------------------------------- delivery
class DeliveryTests(unittest.TestCase):
    def _write(self, data):
        d = Path(tempfile.mkdtemp())
        xlsx, docx = d / 'a.xlsx', d / 'a.docx'
        info = deliver_v3.write_workbook(data, xlsx)
        deliver_v3.write_visit_guide(data, docx)
        return xlsx, docx, info

    def test_zero_rows_still_opens(self):
        from openpyxl import load_workbook
        from docx import Document
        xlsx, docx, info = self._write(row(rows=[], empty_reason='No eligible prospect.'))
        wb = load_workbook(xlsx)
        self.assertEqual(wb.sheetnames[:4], ['Overview', 'Prospects', 'Evidence', 'Excluded'])
        self.assertEqual(wb['Prospects'].max_row, 1)
        self.assertEqual(info['rows'], 0)
        self.assertTrue(docx.exists())
        text = '\n'.join(p.text for p in Document(docx).paragraphs)
        self.assertIn('Delivery note', text)
        self.assertIn('No eligible prospect.', text)
        for ws in wb.worksheets:
            self.assertEqual(ws.page_setup.orientation, 'landscape')
            self.assertEqual(ws.sheet_properties.pageSetUpPr.fitToPage, ws.title != "Prospects")

    def test_one_row_keeps_all_columns(self):
        from openpyxl import load_workbook
        from docx import Document
        xlsx, docx, info = self._write(row(rows=[prospect(1)]))
        ws = load_workbook(xlsx)['Prospects']
        expected_keep, expected_dropped = F.visible_columns(list(deliver_v3.PROSPECT_COLUMNS), [prospect(1)])
        self.assertEqual([c.value for c in ws[1]], expected_keep)
        self.assertEqual(info['constants'], expected_dropped)
        self.assertIn('No.', expected_keep)
        for core in deliver_v3.CORE:
            self.assertIn(core, expected_keep)
        text = '\n'.join(p.text for p in Document(docx).paragraphs)
        self.assertIn('Priority visits', text)

    def test_many_rows_prune_and_disclose_constants(self):
        from openpyxl import load_workbook
        xlsx, _, info = self._write(row(rows=[prospect(1), prospect(2)]))
        ws = load_workbook(xlsx)['Prospects']
        header = [c.value for c in ws[1]]
        self.assertNotIn('Phone', header)
        self.assertIn('Phone', info['constants'])
        self.assertEqual(info['constants']['Phone'], 'Unknown')
        self.assertIn('No.', header)
        overview = load_workbook(xlsx)['Overview']
        cells = {(r[0].value): str(r[1].value) for r in overview.iter_rows(min_row=2) if r[0].value}
        self.assertIn('Omitted constant - Phone', cells)
        self.assertEqual(cells['Omitted constant - Phone'], 'Unknown')

    def test_core_columns_are_never_pruned(self):
        xlsx, _, info = self._write(row(rows=[prospect(1), prospect(2)]))
        from openpyxl import load_workbook
        header = [c.value for c in load_workbook(xlsx)['Prospects'][1]]
        for core in deliver_v3.CORE:
            self.assertIn(core, header)

    def test_formula_text_is_neutralised(self):
        from openpyxl import load_workbook
        p = prospect(1)
        p['Company'] = '=HYPERLINK("http://bad")'
        xlsx, _, _ = self._write(row(rows=[p]))
        cell = load_workbook(xlsx)['Prospects']['C2']
        self.assertEqual(cell.value, '=HYPERLINK("http://bad")')
        self.assertTrue(cell.quotePrefix or cell.data_type == 's')

    def test_only_four_public_prospecting_sheets(self):
        from openpyxl import load_workbook
        xlsx, _, _ = self._write(row(rows=[prospect(1)]))
        wb=load_workbook(xlsx)
        self.assertEqual(wb.sheetnames,['Overview','Prospects','Evidence','Excluded'])
        self.assertNotIn('Historical room nights',[c.value for c in wb['Prospects'][1]])
        wb.close()

    def test_visit_guide_has_priority_and_questions(self):
        from docx import Document
        _, docx, _ = self._write(row(rows=[prospect(1, 'A'), prospect(2, 'B')]))
        text = '\n'.join(p.text for p in Document(docx).paragraphs)
        self.assertIn('Priority visits', text)
        self.assertIn('Questions for the meeting', text)
        self.assertIn('How to verify before a visit', text)

    def test_visit_guide_pending_note(self):
        from docx import Document
        data = row(rows=[], location={'status': 'Pending location', 'source': '', 'reason': 'no point'},
                   pending=[{'Company': 'Lead A', 'Operating address': '1 Road'}])
        _, docx, _ = self._write(data)
        text = '\n'.join(p.text for p in Document(docx).paragraphs)
        self.assertIn('Delivery note', text)
        self.assertIn('Lead A', text)

    def test_file_names_are_readable_and_short(self):
        xlsx, docx = deliver_v3.file_names('Marina Bay Sands', '0-1 km', '20261213', {})
        self.assertTrue(xlsx.startswith('Marina_Bay_Sands_Type_Corporate_accounts_20261213'))
        self.assertNotIn(' ', xlsx)
        self.assertTrue(docx.endswith('.docx'))

    def test_internal_csv_written(self):
        data = row(rows=[prospect(1)])
        d = Path(tempfile.mkdtemp())
        v3_pipeline.write_internal(d, data)
        self.assertTrue((d / 'prospects_internal.csv').is_file())
        self.assertTrue((d / 'run_manifest.json').is_file())
        with redirect_stdout(io.StringIO()):
            pass


if __name__ == '__main__':
    unittest.main()
