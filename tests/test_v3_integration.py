import csv
import json
import shutil
import tempfile
import unittest
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import sys
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))

import v3_pipeline
import v3_deepcheck
import validate_run


class BuildingGroupTests(unittest.TestCase):
    def test_singapore_mbfc_tower_numbers_are_preserved(self):
        self.assertEqual(v3_pipeline._building('12 Marina Boulevard, Level 3, Marina Bay Financial Centre Tower 3, Singapore 018982'),
                         'Marina Bay Financial Centre Tower 3')
        self.assertEqual(v3_pipeline._building('8 Marina Boulevard #27-01, Marina Bay Financial Centre Tower 1, Singapore 018981'),
                         'Marina Bay Financial Centre Tower 1')
        self.assertEqual(v3_pipeline._building('10 Marina Boulevard #25-01, Marina Bay Financial Centre Tower 2, Singapore 018983'),
                         'Marina Bay Financial Centre Tower 2')

    def test_one_marina_boulevard_keeps_named_building(self):
        self.assertEqual(v3_pipeline._building('1 Marina Boulevard #22-00, One Marina Boulevard, Singapore 018989'),
                         'One Marina Boulevard')


class IntegratedRunTests(unittest.TestCase):
    def setUp(self):
        self.root = ROOT / '_data' / 'test-integration'
        if self.root.exists():
            shutil.rmtree(self.root)
        self.root.mkdir(parents=True)
        self.anchor = (1.2825, 103.86)
        self.today = date.today().isoformat()
        self.premises = self.root / 'premises.csv'
        with self.premises.open('w', encoding='utf-8', newline='') as f:
            w = csv.DictWriter(f, fieldnames=['source_id', 'name', 'lat', 'lon', 'address', 'category',
                                              'source_url', 'provider', 'collected_on'])
            w.writeheader()
            for name, distance in [('Near Firm', 50), ('Middle Firm', 600), ('Far Firm', 950)]:
                w.writerow({'source_id': name.replace(' ', '-'), 'name': name,
                             'lat': self.anchor[0] + distance / 111320, 'lon': self.anchor[1],
                             'address': f'{distance} Example Road, Singapore', 'category': 'professional_service',
                             'source_url': f'https://directory.example/{name.replace(" ", "-")}',
                             'provider': 'Local Business Directory', 'collected_on': self.today})

    def tearDown(self):
        if self.root.exists():
            shutil.rmtree(self.root)

    def _run(self, band="1 km", cap=1, deepcheck_cap=100, whole_range=False):
        class FakeLocation:
            def as_dict(inner):
                return {'status': 'Located', 'name': 'Test Hotel', 'country': 'SG', 'lat': self.anchor[0],
                        'lon': self.anchor[1], 'source': 'Test verified property point',
                        'evidence_url': 'https://hotel.example/location', 'precision_m': 5,
                        'address': '1 Hotel Road, Singapore', 'website': 'https://hotel.example', 'reason': ''}
        plan = self.root / 'preplan.csv'
        with plan.open('w', encoding='utf-8', newline='') as f:
            w = csv.DictWriter(f, fieldnames=v3_deepcheck.RECALL_PLAN_FIELDS); w.writeheader()
            for purpose, provider in [('discovery','Local Business Directory'),('premises','Verified building tenant directory')]:
                w.writerow(dict(purpose=purpose, provider=provider, query='Test Hotel nearby business premises', required='Yes', rationale='Synthetic test plan'))
        with patch.object(v3_pipeline.locate_mod, 'locate', return_value=FakeLocation()):
            data, out = v3_pipeline.run('Test Hotel', '', 'Singapore', None,
                                        str(self.root / 'runs'), band, cap, 'csv', str(self.premises), recall_plan=plan, deepcheck_cap=deepcheck_cap, whole_range=whole_range)
        run = Path(out['run_dir'])
        (run / 'recall_coverage.json').write_text(json.dumps(dict(searched_areas=['Example Road'], keywords=['business premises'], unsearched_areas=['Other streets not searched'], stop_reason='Synthetic test plan completed')))
        return run, data, out

    def _channel(self, run, purpose, provider, url):
        if not any(r['purpose']==purpose and r['provider']==provider for r in v3_deepcheck._read_csv(run / 'recall_plan.csv')):
            v3_deepcheck.plan_recall(SimpleNamespace(run=str(run), purpose=purpose, provider=provider,
                                                     query='Test Hotel nearby business premises',
                                                     rationale='Synthetic test plan', required=True))
        v3_deepcheck.log_channel(SimpleNamespace(
            run=str(run), phase='recall', premise_id=None, purpose=purpose, provider=provider, query='Test Hotel nearby business premises',
            status='Completed', source_url=url, result_count=3, pages_read=0, collected_on=self.today, note='Synthetic test evidence'))

    def _result_json(self, run):
        with (run / 'deepcheck_queue.csv').open(encoding='utf-8-sig', newline='') as f:
            queue = list(csv.DictReader(f))
        q = queue[0]
        records = []
        fields = {
            'identity_status': ('Confirmed local operating company', 'https://registry.example/company'),
            'operating_address': ('50 Example Road, Singapore', 'https://tenant.example/office'),
            'industry': ('Professional services', 'https://company.example/about'),
            'main_business': ('Corporate advisory services', 'https://company.example/about'),
            'scale': ('Medium', 'https://company.example/about'),
            'phone': ('+65 6000 0000', 'https://company.example/contact'),
            'business_messaging': ('Not found after checking the official contact page', 'https://company.example/contact'),
            'email': ('enquiries@company.example', 'https://company.example/contact'),
            'contact_or_department': ('Business enquiries team', 'https://company.example/contact'),
            'website': ('https://company.example', 'https://company.example'),
            'public_enquiry_form': ('https://company.example/contact','https://company.example/contact'),
            'demand_signals': ('Documented inbound local project with visiting project team', 'https://company.example/news'),
            'verification': ('Two independent sources agree on the local operating premise', 'https://tenant.example/office'),
            'visit_reason': ('Verified local professional-services office within 50 m of the hotel', 'https://tenant.example/office'),
        }
        for field, (value, url) in fields.items():
            records.append({'field': field, 'value': value, 'source_url': url,
                            'collected_on': self.today, 'source_type': 'public source', 'note': 'Synthetic fixture'})
        for record in records:
            if record['field']=='demand_signals': record.update(signal='documented_inbound_local_project', event_date=self.today)
        manifest = json.loads((run / 'run_manifest.json').read_text(encoding='utf-8'))
        return {
            'run_id': manifest['run_id'], 'premise_id': q['Premise ID'], 'company': q['Company'], 'status': 'Completed',
            'collected_on': self.today, 'identity_status': 'Confirmed',
            'operating_address': '50 Example Road, Singapore', 'industry': 'Professional services',
            'main_business': 'Corporate advisory services', 'scale': 'Medium', 'scale_basis': 'local_workforce',
            'provisional_scale_clue': False, 'public_contact_verified': True,
            'verification': 'Two sources agree', 'phone': '+65 6000 0000',
            'business_messaging': 'Not found', 'email': 'enquiries@company.example',
            'contact_or_department': 'Business enquiries team', 'contact_source': 'https://company.example/contact',
            'website': 'https://company.example', 'website_verified': True,
            'public_enquiry_form': 'https://company.example/contact', 'preferred_contact_route': 'Verified company phone',
            'other_city_offices': 'Not established', 'visit_reason': 'Verified local professional-services office within 50 m of the hotel',
            'demand_facts': [{'signal': 'documented_inbound_local_project', 'date': self.today,
                              'documented_current': False, 'announced_future': False,
                              'source_url': 'https://company.example/news'}],
            'source_records': records,
            'channel_attempts': [
                {'purpose':'demand','provider':'Company news','query':'Local openings, relocation, visiting projects, tenders, meetings and training','status':'Completed','source_url':'https://company.example/news','result_count':1,'collected_on':self.today,'pages_read':1,'demand_checks':['cross_region','new_branch','relocation','new_opening','tender','meeting_training']},
                {'purpose':'demand','provider':'Local trade news','query':'Local openings, relocation, visiting projects, tenders, meetings and training','status':'No result','source_url':'https://trade.example/search','result_count':0,'collected_on':self.today,'pages_read':1,'demand_checks':['cross_region','new_branch','relocation','new_opening','tender','meeting_training']},
                {'purpose': 'operating_evidence', 'provider': 'Official business registry', 'query': 'company legal identity',
                 'status': 'Completed', 'source_url': 'https://registry.example/company', 'result_count': 1,
                 'collected_on': self.today, 'pages_read': 1, 'note': 'Synthetic test evidence'},
                {'purpose': 'contact', 'provider': 'Company official website', 'query': 'company contact page',
                 'status': 'Completed', 'source_url': 'https://company.example/contact', 'result_count': 1,
                 'collected_on': self.today, 'pages_read': 1, 'note': 'Synthetic test evidence'},
            ],
        }

    def test_candidate_cap_retains_nearest_before_grade_sort(self):
        run, data, out = self._run()
        self.assertEqual(data['candidate_count_before_cap'], 3)
        self.assertEqual(len(data['rows']), 1)
        self.assertEqual(data['rows'][0]['Company'], 'Near Firm')
        self.assertEqual(len(data['capped']), 2)
        with (run / 'candidate_selection.csv').open(encoding='utf-8-sig', newline='') as f:
            selection = list(csv.DictReader(f))
        selected = [r['Company'] for r in selection if r['Selected'] == 'Yes']
        self.assertEqual(selected, ['Near Firm'])
        self.assertFalse(list(run.glob('*.xlsx')))
        self.assertFalse(list(run.glob('*.docx')))

    def test_hotel_name_can_resolve_country_without_country_argument(self):
        run, data, out = self._run()
        self.assertEqual(data['hotel']['country'], 'SG')
        self.assertEqual(data['location']['status'], 'Located')

    def test_deepcheck_writeback_finalize_and_current_run_validator(self):
        run, data, out = self._run()
        self._channel(run, 'discovery', 'Local Business Directory', 'https://directory.example/search')
        self._channel(run, 'premises', 'Verified building tenant directory', 'https://tenant.example/building')
        result_path = run / 'deepcheck.json'
        result_path.write_text(json.dumps(self._result_json(run), ensure_ascii=False, indent=2), encoding='utf-8')
        v3_deepcheck.add_result(SimpleNamespace(run=str(run), input=str(result_path)))
        v3_deepcheck.finalize(SimpleNamespace(run=str(run), as_of=self.today, allow_partial=False))
        result = validate_run.validate_run(run)
        self.assertEqual(result['status'], 'COMPLETE', result)
        self.assertEqual(result['counts']['deepcheck_completed'], 1)
        self.assertTrue((run / 'acceptance_result.json').exists() is False)  # CLI, not library, writes the report
        self.assertTrue((run / 'run_manifest.json').exists())

    def _complete_run_for_validator_tamper(self):
        run, data, out = self._run()
        self._channel(run, 'discovery', 'Local Business Directory', 'https://directory.example/search')
        self._channel(run, 'premises', 'Verified building tenant directory', 'https://tenant.example/building')
        result_path = run / 'deepcheck.json'
        result_path.write_text(json.dumps(self._result_json(run), ensure_ascii=False, indent=2), encoding='utf-8')
        v3_deepcheck.add_result(SimpleNamespace(run=str(run), input=str(result_path)))
        v3_deepcheck.finalize(SimpleNamespace(run=str(run), as_of=self.today, allow_partial=False))
        return run

    def test_author_nearest_200_of_205_reverse_input_and_name_only(self):
        with self.premises.open('w', encoding='utf-8', newline='') as f:
            w = csv.DictWriter(f, fieldnames=['source_id','name','lat','lon','address','category','source_url','provider','collected_on']); w.writeheader()
            for i in reversed(range(1, 206)):
                w.writerow(dict(source_id=f'firm-{i}', name=f'Distinct Firm {i:03}', lat=self.anchor[0]+i*4/111320, lon=self.anchor[1], address=f'{i} Example Road, Singapore', category='professional_service', source_url=f'https://directory.example/{i}',provider='Local Business Directory',collected_on=self.today))
        ev=self.root/'hotel.json'
        ev.write_text(json.dumps(dict(hotel_name='Test Hotel',name='Test Hotel',country='SG',lat=self.anchor[0],lon=self.anchor[1],address='1 Hotel Road, Singapore',property_url='https://hotel.example/property',coordinate_url='https://map.example/property',collected_on=self.today,note='Synthetic test property evidence')))
        data,out=v3_pipeline.run('Test Hotel',root=self.root/'runs',premises=self.premises,location_evidence=ev)
        self.assertEqual(data['hotel']['country'],'SG')
        self.assertEqual(len(data['rows']),200)
        self.assertEqual({r['Company'] for r in data['rows']},{f'Distinct Firm {i:03}' for i in range(1,201)})
        self.assertEqual(len(data['deepcheck_queue']),100)
        self.assertFalse(list(Path(out['run_dir']).glob('*.xlsx')))
        self.assertFalse(list(Path(out['run_dir']).glob('*.docx')))

    def test_author_billing_is_rejected_before_file_access(self):
        with self.assertRaises(TypeError):
            v3_pipeline.run('Test Hotel',root=self.root/'runs',billing=self.root/'nonexistent.csv')
        self.assertFalse((self.root/'runs').exists())

    def test_author_finalizer_auto_gate_and_limited_pilot(self):
        import subprocess
        run=self._complete_run_for_validator_tamper()
        argv=[sys.executable,str(ROOT/'scripts/v3_deepcheck.py'),'finalize','--run',str(run)]
        done=subprocess.run(argv,capture_output=True,text=True)
        self.assertEqual(done.returncode,0,done.stdout+done.stderr)
        self.assertEqual(json.loads((run/'acceptance_result.json').read_text())['status'],'COMPLETE')
        p=run/'run_manifest.json';m=json.loads(p.read_text());m['coverage_mode']='limited_pilot';p.write_text(json.dumps(m))
        done=subprocess.run(argv,capture_output=True,text=True)
        self.assertNotEqual(done.returncode,0,done.stdout+done.stderr)
        self.assertEqual(json.loads((run/'acceptance_result.json').read_text())['status'],'FAILED')
        (run/'recall_plan_input.csv').unlink()
        self.assertEqual(validate_run.validate_run(run)['status'],'FAILED')

    def test_validator_rejects_tampered_excel_company_cell(self):
        from openpyxl import load_workbook
        run = self._complete_run_for_validator_tamper()
        manifest = json.loads((run / 'run_manifest.json').read_text(encoding='utf-8'))
        path = run / manifest['final_files']['xlsx']
        wb = load_workbook(path)
        ws = wb['Prospects']
        headers = [c.value for c in ws[1]]
        ws.cell(row=2, column=headers.index('Company') + 1).value = 'Tampered Company'
        wb.save(path)
        result = validate_run.validate_run(run)
        self.assertEqual(result['status'], 'FAILED')
        self.assertTrue(any('Prospects value mismatch' in x for x in result['errors']))

    def test_validator_rejects_tampered_word_company(self):
        from docx import Document
        run = self._complete_run_for_validator_tamper()
        manifest = json.loads((run / 'run_manifest.json').read_text(encoding='utf-8'))
        path = run / manifest['final_files']['docx']
        doc = Document(path)
        for paragraph in doc.paragraphs:
            for run_item in paragraph.runs:
                run_item.text = run_item.text.replace('Near Firm', 'Tampered Firm')
        for table in doc.tables:
            for row in table.rows:
                for cell in row.cells:
                    for paragraph in cell.paragraphs:
                        for run_item in paragraph.runs:
                            run_item.text = run_item.text.replace('Near Firm', 'Tampered Firm')
        doc.save(path)
        result = validate_run.validate_run(run)
        self.assertEqual(result['status'], 'FAILED')
        self.assertTrue(any('Word guide missing current-run Company' in x for x in result['errors']))

    def test_validator_rejects_final_file_path_outside_run(self):
        run = self._complete_run_for_validator_tamper()
        manifest_path = run / 'run_manifest.json'
        manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
        manifest['final_files']['xlsx'] = '../../outside.xlsx'
        manifest_path.write_text(json.dumps(manifest, ensure_ascii=False), encoding='utf-8')
        result = validate_run.validate_run(run)
        self.assertEqual(result['status'], 'FAILED')
        self.assertTrue(any('path escapes the current run directory' in x for x in result['errors']))

    def test_validator_rejects_tampered_evidence_sheet(self):
        from openpyxl import load_workbook
        run = self._complete_run_for_validator_tamper()
        manifest = json.loads((run / 'run_manifest.json').read_text(encoding='utf-8'))
        path = run / manifest['final_files']['xlsx']
        wb = load_workbook(path)
        ws = wb['Evidence']
        ws.cell(row=2, column=4).value = 'Tampered evidence'
        wb.save(path)
        result = validate_run.validate_run(run)
        self.assertEqual(result['status'], 'FAILED')
        self.assertTrue(any('Evidence sheet does not match' in x for x in result['errors']))

    def test_missing_current_run_channel_evidence_fails(self):
        run, data, out = self._run()
        broken = self.root / 'broken-run'
        shutil.copytree(run, broken)
        (broken / 'channel_attempts.csv').unlink()
        result = validate_run.validate_run(broken)
        self.assertEqual(result['status'], 'FAILED')
        self.assertTrue(any('channel_attempts' in x for x in result['errors']))



    def test_all_requested_types_share_one_premise_record(self):
        from v3_pipeline import rows_from_clues
        clues = [
            {'source_id': 'multi-1', 'name': 'Corporate Travel and Events Ltd', 'point': [self.anchor[0] + 30 / 111320, self.anchor[1]],
             'addresses': [{'freeform': '30 Example Road, Singapore'}], 'basic_category': 'travel_agency',
             'taxonomy': {}, 'source_url': 'https://travel.example', 'provider': 'Local directory'},
            {'source_id': 'multi-2', 'name': 'Conference Planner Ltd', 'point': [self.anchor[0] + 40 / 111320, self.anchor[1]],
             'addresses': [{'freeform': '40 Example Road, Singapore'}], 'basic_category': 'event_management',
             'taxonomy': {}, 'source_url': 'https://events.example', 'provider': 'Local directory'},
            {'source_id': 'multi-3', 'name': 'Wedding Planner Ltd', 'point': [self.anchor[0] + 45 / 111320, self.anchor[1]],
             'addresses': [{'freeform': '45 Example Road, Singapore'}], 'basic_category': 'wedding_planner',
             'taxonomy': {}, 'source_url': 'https://wedding.example', 'provider': 'Local directory'},
            {'source_id': 'multi-4', 'name': 'Trade Association Ltd', 'point': [self.anchor[0] + 55 / 111320, self.anchor[1]],
             'addresses': [{'freeform': '55 Example Road, Singapore'}], 'basic_category': 'chamber_of_commerce',
             'taxonomy': {}, 'source_url': 'https://trade.example', 'provider': 'Local directory'},
            {'source_id': 'multi-5', 'name': 'Accounting Firm Ltd', 'point': [self.anchor[0] + 65 / 111320, self.anchor[1]],
             'addresses': [{'freeform': '65 Example Road, Singapore'}], 'basic_category': 'professional_service',
             'taxonomy': {}, 'source_url': 'https://accounting.example', 'provider': 'Local directory'},
        ]
        types = ['Corporate accounts', 'Travel agencies and groups', 'Meetings and exhibitions', 'Weddings', 'Chambers and associations']
        rows, excluded, pending = rows_from_clues(clues, self.anchor, 'SG', date.today(), 1000, types)
        self.assertEqual(len(rows), 5)
        self.assertEqual(len({r['Premise ID'] for r in rows}), 5)
        self.assertTrue(all(set(r['Customer type(s)'].split('; ')).issubset(set(types)) for r in rows))
        self.assertTrue(any('Travel agencies and groups' in r['Customer type(s)'] for r in rows))

    def test_recall_and_per_premise_search_caps_are_enforced(self):
        run, data, out = self._run()
        self._channel(run, 'discovery', 'Local Business Directory', 'https://directory.example/search')
        self._channel(run, 'premises', 'Verified building tenant directory', 'https://tenant.example/building')
        for i in range(98):
            v3_deepcheck.plan_recall(SimpleNamespace(run=str(run), purpose='discovery', provider='Test directory',
                                                     query=f'recall query {i}', rationale='Synthetic cap test', required=True))
            v3_deepcheck.log_channel(SimpleNamespace(
                run=str(run), phase='recall', premise_id=None, purpose='discovery', provider='Test directory',
                query=f'recall query {i}', status='Completed', source_url=f'https://directory.example/q{i}',
                result_count=0, pages_read=0, collected_on=self.today, note='Synthetic cap test'))
        with self.assertRaises(SystemExit):
            v3_deepcheck.plan_recall(SimpleNamespace(run=str(run), purpose='discovery', provider='Test directory',
                                                     query='recall query overflow', rationale='Synthetic cap test', required=True))
        pid = data['rows'][0]['Premise ID']
        for i in range(7):
            v3_deepcheck.log_channel(SimpleNamespace(
                run=str(run), phase='deepcheck', premise_id=pid, purpose='operating_evidence', provider='Test registry',
                query=f'deep query {i}', status='Completed', source_url=f'https://registry.example/q{i}',
                result_count=1, pages_read=0, collected_on=self.today, note='Synthetic cap test'))
        with self.assertRaises(SystemExit):
            v3_deepcheck.log_channel(SimpleNamespace(
                run=str(run), phase='deepcheck', premise_id=pid, purpose='contact', provider='Test website',
                query='deep query overflow', status='Completed', source_url='https://registry.example/overflow',
                result_count=1, pages_read=0, collected_on=self.today, note='Synthetic cap test'))

    def test_missing_deepcheck_result_blocks_finalization(self):
        run, data, out = self._run()
        with self.assertRaises(SystemExit):
            v3_deepcheck.finalize(SimpleNamespace(run=str(run), as_of=self.today, allow_partial=False))
        self.assertFalse(list(run.glob('*.xlsx')))
        self.assertFalse(list(run.glob('*.docx')))

    def test_candidate_cap_mutation_is_detected_by_current_run_checker(self):
        run, data, out = self._run()
        path = run / 'candidate_selection.csv'
        with path.open(encoding='utf-8-sig', newline='') as f:
            rows = list(csv.DictReader(f))
        # Corrupt the selected flag so a farther candidate is retained.
        rows[0]['Selected'] = 'No'
        rows[-1]['Selected'] = 'Yes'
        with path.open('w', encoding='utf-8-sig', newline='') as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0]))
            w.writeheader()
            w.writerows(rows)
        result = validate_run.validate_run(run)
        self.assertEqual(result['status'], 'FAILED')
        self.assertTrue(any('nearest eligible candidates' in x for x in result['errors']))

    def test_partial_deepcheck_cannot_be_called_complete(self):
        run, data, out = self._run()
        self._channel(run, 'discovery', 'Local Business Directory', 'https://directory.example/search')
        self._channel(run, 'premises', 'Verified building tenant directory', 'https://tenant.example/building')
        result = self._result_json(run)
        result['status'] = 'Partial'
        result['identity_status'] = 'Needs verification'
        result['verification'] = 'Needs verification'
        result_path = run / 'deepcheck.json'
        result_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
        v3_deepcheck.add_result(SimpleNamespace(run=str(run), input=str(result_path)))
        v3_deepcheck.finalize(SimpleNamespace(run=str(run), as_of=self.today, allow_partial=True))
        checked = validate_run.validate_run(run)
        self.assertEqual(checked['status'], 'PARTIAL')


    def test_log_channel_cli_accepts_phase_premise_and_pages_read(self):
        import subprocess
        run, data, out = self._run()
        v3_deepcheck.plan_recall(SimpleNamespace(run=str(run), purpose='discovery', provider='Local directory',
                                                 query='Test Hotel nearby business premises',
                                                 rationale='Synthetic CLI parser test', required=True))
        cmd = [sys.executable, str(ROOT / 'scripts' / 'v3_deepcheck.py'), 'log-channel',
               '--run', str(run), '--phase', 'recall', '--purpose', 'discovery',
               '--provider', 'Local directory', '--query', 'Test Hotel nearby business premises',
               '--status', 'Completed', '--source-url', 'https://directory.example/search',
               '--result-count', '3', '--pages-read', '2', '--collected-on', self.today]
        proc = subprocess.run(cmd, capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        with (run / 'channel_attempts.csv').open(encoding='utf-8-sig', newline='') as f:
            rows = list(csv.DictReader(f))
        self.assertEqual(rows[-1]['phase'], 'recall')
        self.assertEqual(rows[-1]['pages_read'], '2')
        bad = cmd.copy(); bad[bad.index('2', bad.index('--pages-read') + 1)] = '11'
        rejected = subprocess.run(bad, capture_output=True, text=True)
        self.assertNotEqual(rejected.returncode, 0)
        self.assertIn('pages_read must be an integer between 0 and 10', rejected.stderr)

    def test_recall_plan_is_required_before_attempt(self):
        run, data, out = self._run()
        with self.assertRaises(SystemExit):
            v3_deepcheck.log_channel(SimpleNamespace(
                run=str(run), phase='recall', premise_id=None, purpose='discovery', provider='Unplanned source',
                query='unplanned query', status='Completed', source_url='https://directory.example/search',
                result_count=1, pages_read=0, collected_on=self.today, note=''))

    def test_selected_internal_rows_must_match_selection_and_recall_clues(self):
        run, data, out = self._run()
        path = run / 'prospects_internal.csv'
        with path.open(encoding='utf-8-sig', newline='') as f:
            rows = list(csv.DictReader(f))
        rows[0]['Source ID'] = 'tampered-source-id'
        with path.open('w', encoding='utf-8-sig', newline='') as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0])); w.writeheader(); w.writerows(rows)
        result = validate_run.validate_run(run)
        self.assertEqual(result['status'], 'FAILED')
        self.assertTrue(any('recall clue' in x or 'source row' in x for x in result['errors']))

    def test_blocked_recall_attempts_are_partial_not_complete(self):
        empty = self.root / 'empty.csv'
        with empty.open('w', encoding='utf-8', newline='') as f:
            w = csv.DictWriter(f, fieldnames=['source_id', 'name', 'lat', 'lon', 'address', 'category', 'source_url', 'provider', 'collected_on'])
            w.writeheader()
        class FakeLocation:
            def as_dict(inner):
                return {'status': 'Located', 'name': 'Test Hotel', 'country': 'SG', 'lat': self.anchor[0], 'lon': self.anchor[1],
                        'source': 'Test verified property point', 'evidence_url': 'https://hotel.example/location', 'precision_m': 5,
                        'address': '1 Hotel Road, Singapore', 'website': 'https://hotel.example', 'reason': ''}
        with patch.object(v3_pipeline.locate_mod, 'locate', return_value=FakeLocation()):
            data, out = v3_pipeline.run('Test Hotel', '', 'Singapore', None, str(self.root / 'blocked-runs'),
                                        '1 km', 200, 'csv', str(empty))
        run = Path(out['run_dir'])
        for purpose, provider, url in [('discovery', 'Local directory', 'https://directory.example/search'),
                                       ('premises', 'Tenant list', 'https://tenant.example/list')]:
            query = f'{provider} search'
            v3_deepcheck.plan_recall(SimpleNamespace(run=str(run), purpose=purpose, provider=provider,
                                                     query=query, rationale='Synthetic blocked-path test', required=True))
            v3_deepcheck.log_channel(SimpleNamespace(run=str(run), phase='recall', premise_id=None,
                purpose=purpose, provider=provider, query=query, status='Blocked', source_url=url,
                result_count=0, pages_read=0, collected_on=self.today, note='Blocked in fixture'))
        v3_deepcheck.finalize(SimpleNamespace(run=str(run), as_of=self.today, allow_partial=False))
        checked = validate_run.validate_run(run)
        self.assertEqual(checked['status'], 'PARTIAL')
        self.assertTrue(any('blocked' in x for x in checked['partial']))

    def test_premises_input_is_copied_and_hashed_in_run(self):
        run, data, out = self._run()
        copied = run / 'premises_input.csv'
        self.assertTrue(copied.is_file())
        manifest = json.loads((run / 'run_manifest.json').read_text(encoding='utf-8'))
        self.assertEqual(manifest['premises_input']['file'], 'premises_input.csv')
        import hashlib
        self.assertEqual(hashlib.sha256(copied.read_bytes()).hexdigest(), manifest['premises_input']['sha256'])

    def test_domestic_distance_bands_and_smaller_deepcheck_cap(self):
        with self.premises.open('a', encoding='utf-8', newline='') as f:
            w=csv.writer(f)
            for dist in (4000,5500,6500,9500,10500):
                w.writerow([f'firm-{dist}',f'Firm {dist}',self.anchor[0]+dist/111195,self.anchor[1],f'{dist} Example Road, Singapore','professional_service',f'https://directory.example/{dist}','Local Business Directory',self.today])
        run,data,_=self._run('10 km',200,2)
        self.assertEqual(data['hotel']['band_upper_m'],5000)
        self.assertEqual(data['hotel']['unsearched_remainder']['lower_m'],5000)
        self.assertEqual(len(data['rows']),4)
        self.assertEqual(len(data['deepcheck_queue']),2)
        run,data,_=self._run('6-10 km',200,1)
        self.assertEqual({r['Company'] for r in data['rows']},{'Firm 6500','Firm 9500'})
        self.assertTrue(all(r['Grade']!='Not graded' for r in data['rows']))
        self.assertEqual(len(data['deepcheck_queue']),1)
        run,data,_=self._run('over 5 to 10 km',200)
        self.assertEqual({r['Company'] for r in data['rows']},{'Firm 5500','Firm 6500','Firm 9500'})
        run,data,_=self._run('10 km',200,100,True)
        self.assertEqual(len(data['rows']),7)
        self.assertIsNone(data['hotel']['unsearched_remainder'])

    def test_domestic_optional_registry_block_does_not_fail_completed_run(self):
        run=self._complete_run_for_validator_tamper()
        v3_deepcheck.plan_recall(SimpleNamespace(run=str(run),purpose='registry',provider='Optional registry',query='identity',rationale='Alternative evidence sufficient',required=False))
        v3_deepcheck.log_channel(SimpleNamespace(run=str(run),phase='recall',premise_id=None,purpose='registry',provider='Optional registry',query='identity',status='Blocked',source_url='https://registry.example/',result_count=0,pages_read=0,collected_on=self.today,note='Not accessible; company and tenant sources checked'))
        v3_deepcheck.finalize(SimpleNamespace(run=str(run),as_of=self.today,allow_partial=False))
        self.assertEqual(validate_run.validate_run(run)['status'],'COMPLETE')

    def test_domestic_confirmed_exclusion_is_not_grade_c_or_extra_slot(self):
        run,_,_=self._run()
        self._channel(run,'discovery','Local Business Directory','https://directory.example/search')
        self._channel(run,'premises','Verified building tenant directory','https://tenant.example/building')
        result=self._result_json(run)
        basis='Synthetic fixture: the same local office ceased operations; official local closure notice.'
        result['exclusion']={'reason':'Ceased operations','former_address':'50 Example Road, Singapore','effective_date':self.today,'same_entity_and_local_premise':True,'conflicting_evidence':False,'basis':basis,'source_url':'https://company.example/closure'}
        result['source_records'].append(dict(field='exclusion',value=basis,source_url='https://company.example/closure',collected_on=self.today,source_type='public source'))
        result_path=run/'deepcheck.json';result_path.write_text(json.dumps(result))
        v3_deepcheck.add_result(SimpleNamespace(run=str(run),input=str(result_path)))
        for _ in range(2):
            v3_deepcheck.finalize(SimpleNamespace(run=str(run),as_of=self.today,allow_partial=False))
            checked=validate_run.validate_run(run)
            self.assertEqual(checked['status'],'COMPLETE',checked)
            self.assertFalse(v3_deepcheck._read_csv(run/'prospects_internal.csv'))
            self.assertEqual(len(v3_deepcheck._read_csv(run/'post_deepcheck_excluded.csv')),1)
            self.assertEqual(checked['counts']['deepcheck_completed'],1)
        (run/'post_deepcheck_excluded.csv').unlink()
        self.assertEqual(validate_run.validate_run(run)['status'],'FAILED')

    def test_domestic_unconfirmed_exclusion_is_rejected(self):
        run,_,_=self._run();result=self._result_json(run)
        result['exclusion']={'reason':'Moved away','former_address':'50 Example Road','new_address':'another building','effective_date':self.today,'same_entity_and_local_premise':True,'conflicting_evidence':True,'basis':'Conflicting fixture','source_url':'https://company.example/closure'}
        q=v3_deepcheck._read_csv(run/'deepcheck_queue.csv')[0]
        m=json.loads((run/'run_manifest.json').read_text())
        self.assertTrue(any('conflicting evidence' in x for x in v3_deepcheck._validate_result(result,q,m)))

    def test_domestic_department_and_failed_search_are_not_contact(self):
        run,_,_=self._run();result=self._result_json(run)
        result.update(phone='Not found',email='Not found',business_messaging='Not found after searching the company',public_enquiry_form='Not found')
        q=v3_deepcheck._read_csv(run/'deepcheck_queue.csv')[0];m=json.loads((run/'run_manifest.json').read_text())
        self.assertTrue(any('no public business contact' in x for x in v3_deepcheck._validate_result(result,q,m)))

    def test_h1_queue_shortening_even_with_count_and_hash(self):
        import hashlib
        run,_,_=self._run(cap=3, deepcheck_cap=2)
        path=run/'deepcheck_queue.csv'; rows=v3_deepcheck._read_csv(path)
        with path.open('w',encoding='utf-8-sig',newline='') as f:
            w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerow(rows[0])
        mp=run/'run_manifest.json';m=json.loads(mp.read_text());m['counts']['deepcheck_planned']=1;m['deepcheck_queue_sha256']=hashlib.sha256(path.read_bytes()).hexdigest();mp.write_text(json.dumps(m))
        with self.assertRaisesRegex(SystemExit,'queue'):
            v3_deepcheck.finalize(SimpleNamespace(run=str(run),as_of=self.today,allow_partial=True))
        self.assertEqual(validate_run.validate_run(run)['status'],'FAILED')

    def test_h2_scale_evidence_mismatch_rejected_before_writeback(self):
        run,_,_=self._run();r=self._result_json(run);r.update(scale='Large',scale_basis='listed_entity_verified')
        m=json.loads((run/'run_manifest.json').read_text());q=v3_deepcheck._read_csv(run/'deepcheck_queue.csv')[0]
        self.assertTrue(any('scale asserted' in x for x in v3_deepcheck._validate_result(r,q,m)))

    def test_h2_h3_positive_demand_requires_matching_fact_and_attempt(self):
        run=self._complete_run_for_validator_tamper();p=run/'deepcheck_results.jsonl';r=json.loads(p.read_text());r['demand_facts'][0]['signal']='documented_inbound_visit';p.write_text(json.dumps(r)+'\n')
        self.assertEqual(validate_run.validate_run(run)['status'],'FAILED')

    def test_h3_unchecked_demand_never_no_signal(self):
        run,_,_=self._run();self._channel(run,'discovery','Local Business Directory','https://directory.example/search');self._channel(run,'premises','Verified building tenant directory','https://tenant.example/building')
        r=self._result_json(run);r['demand_facts']=[];r['channel_attempts']=[a for a in r['channel_attempts'] if a['purpose']!='demand'];p=run/'deepcheck.json';p.write_text(json.dumps(r));v3_deepcheck.add_result(SimpleNamespace(run=str(run),input=str(p)));v3_deepcheck.finalize(SimpleNamespace(run=str(run),as_of=self.today,allow_partial=False));self.assertEqual(v3_deepcheck._read_csv(run/'prospects_internal.csv')[0]['Demand signals'],'Unknown');self.assertEqual(validate_run.validate_run(run)['status'],'PARTIAL')

    def test_m4_completed_name_clue_rejected(self):
        run,_,_=self._run();r=self._result_json(run);r['provisional_scale_clue']=True;m=json.loads((run/'run_manifest.json').read_text());q=v3_deepcheck._read_csv(run/'deepcheck_queue.csv')[0]
        self.assertTrue(any('provisional name' in x for x in v3_deepcheck._validate_result(r,q,m)))

    def test_m5_missing_scope_is_partial(self):
        run=self._complete_run_for_validator_tamper();(run/'recall_coverage.json').unlink();v3_deepcheck.finalize(SimpleNamespace(run=str(run),as_of=self.today,allow_partial=False));self.assertEqual(validate_run.validate_run(run)['status'],'PARTIAL')

    def test_h2_edit_final_rating_detected(self):
        run=self._complete_run_for_validator_tamper();p=run/'prospects_internal.csv';rows=v3_deepcheck._read_csv(p);rows[0]['Score']='99';v3_deepcheck._write_csv(p,rows,list(rows[0]));self.assertTrue(any('independently rebuilt' in x for x in validate_run.validate_run(run)['errors']))

    def test_m3_new_point_outside_scope_excluded(self):
        run,_,_=self._run();self._channel(run,'discovery','Local Business Directory','https://directory.example/search');self._channel(run,'premises','Verified building tenant directory','https://tenant.example/building');r=self._result_json(run);r['operating_address']='2000 Another Road, Singapore';r['operating_point']={'address':r['operating_address'],'lat':self.anchor[0]+2000/111320,'lon':self.anchor[1],'source_url':'https://map.example/new','precision':'building point'};r['source_records'] += [{'field':'operating_address','value':r['operating_address'],'source_url':'https://company.example/contact','collected_on':self.today},{'field':'operating_point','value':'Verified new building coordinates','normalized_value':[r['operating_point']['lat'],r['operating_point']['lon']],'source_url':'https://map.example/new','collected_on':self.today}];p=run/'deepcheck.json';p.write_text(json.dumps(r));v3_deepcheck.add_result(SimpleNamespace(run=str(run),input=str(p)));v3_deepcheck.finalize(SimpleNamespace(run=str(run),as_of=self.today,allow_partial=False));self.assertFalse(v3_deepcheck._read_csv(run/'prospects_internal.csv'));self.assertIn('Moved outside',v3_deepcheck._read_csv(run/'post_deepcheck_excluded.csv')[0]['Reason']);self.assertEqual(validate_run.validate_run(run)['status'],'COMPLETE')

if __name__ == '__main__':
    unittest.main(verbosity=2)
