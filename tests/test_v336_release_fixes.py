"""Regression for the two release blockers identified in independent review v3.3.5."""
import json
import re
import sys
from pathlib import Path
from types import SimpleNamespace
import pytest
from docx import Document
sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'scripts'))
import v3_deepcheck as DC
import validate_run as V
import test_v3_integration as I


def test_f1_long_word_fields_survive_and_validator_remains_strict():
    t=I.IntegratedRunTests(); t.setUp()
    try:
        run,_,_=t._run()
        t._channel(run,'discovery','Local Business Directory','https://directory.example/search')
        t._channel(run,'premises','Verified building tenant directory','https://tenant.example/building')
        r=t._result_json(run)
        r['visit_reason']='Verified local professional-services office with a regional team. '+('Ask the verified business team about inbound colleague visits, planned meetings and booking requirements. '*2)
        r['preferred_contact_route']='Official company enquiry form: https://company.example/contact?'+('business_enquiry=regional_accommodation&'*5)+'source=company'
        # The long address is an extension of the same premise, verified by a matching point.
        r['operating_address']='50 Example Road, Singapore, '+('Official premises directory lists this local business and reception desk. '*3)
        for field in ('visit_reason','operating_address'):
            next(e for e in r['source_records'] if e['field']==field)['value']=r[field]
        d=t.anchor[0]+50/111320
        r['operating_point']={'address':r['operating_address'],'lat':d,'lon':t.anchor[1],'source_url':'https://tenant.example/office','precision':'Synthetic building point'}
        r['source_records'].append(dict(field='operating_point',value='Confirmed local building point',normalized_value=[d,t.anchor[1]],source_url='https://tenant.example/office',collected_on=t.today,source_type='public source'))
        f=run/'result.json';f.write_text(json.dumps(r));DC.add_result(SimpleNamespace(run=str(run),input=str(f)));DC.finalize(SimpleNamespace(run=str(run),as_of=t.today,allow_partial=False))
        result=V.validate_run(run);assert result['status']=='COMPLETE',result
        manifest=json.loads((run/'run_manifest.json').read_text());path=run/manifest['final_files']['docx'];doc=Document(path);text='\n'.join(p.text for p in doc.paragraphs)
        for k in ('operating_address','visit_reason','preferred_contact_route'):
            assert len(r[k])>160; assert r[k].strip() in text
        # Full-text check must still fail if the output is tampered with.
        for p in doc.paragraphs:
            if p.text.startswith('Why: '): p.text=p.text[:160]+'…'
        doc.save(path);bad=V.validate_run(run);assert bad['status']=='FAILED';assert any('Word priority section missing Visit reason' in x for x in bad['errors'])
    finally:t.tearDown()


def test_f2_documented_minimal_exclusion_rejected_early_when_one_record_and_passes_with_two():
    t=I.IntegratedRunTests();t.setUp()
    try:
        run,_,_=t._run();t._channel(run,'discovery','Local Business Directory','https://directory.example/search');t._channel(run,'premises','Verified building tenant directory','https://tenant.example/building')
        # Execute the actual JSON sample in the reference file, substituting only fixture identifiers/date.
        doc=(Path(__file__).resolve().parents[1]/'references'/'deepcheck-evidence-schema.md').read_text();sample=json.loads(re.search(r'Minimal illustrative move result.*?```json\s*(.*?)\s*```',doc,re.S).group(1))
        q=DC._read_csv(run/'deepcheck_queue.csv')[0];m=json.loads((run/'run_manifest.json').read_text())
        sample.update(run_id=m['run_id'],premise_id=q['Premise ID'],company=q['Company'],collected_on=t.today)
        sample['exclusion']['former_address']=next(r['Operating address'] for r in DC._read_csv(run/'selected_initial.csv') if r['Premise ID']==q['Premise ID']);sample['exclusion']['effective_date']=t.today
        for e in sample['source_records']+sample['channel_attempts']:e['collected_on']=t.today
        good=json.loads(json.dumps(sample));sample['source_records']=sample['source_records'][:1]
        p=run/'minimal.json';p.write_text(json.dumps(sample))
        with pytest.raises(SystemExit,match='at least two field-level source records'):DC.add_result(SimpleNamespace(run=str(run),input=str(p)))
        assert not (run/'deepcheck_results.jsonl').exists()
        p.write_text(json.dumps(good));DC.add_result(SimpleNamespace(run=str(run),input=str(p)));DC.finalize(SimpleNamespace(run=str(run),as_of=t.today,allow_partial=False))
        result=V.validate_run(run);assert result['status']=='COMPLETE',result
        assert not DC._read_csv(run/'prospects_internal.csv');assert len(DC._read_csv(run/'post_deepcheck_excluded.csv'))==1
        assert all(a['purpose']!='contact' for a in DC._read_csv(run/'channel_attempts.csv'))
    finally:t.tearDown()
