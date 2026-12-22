import sys
from pathlib import Path
from datetime import date
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import v334_checks as C, v3_pipeline as P, v3_rules as R, deliver_v3 as D

def test_m1_contact_coverage_needs_exact_verified_value():
    rows=[{'Premise ID':'P000001','Phone':'Not found after checking','Email':'Not listed'}, {'Premise ID':'P000002','Phone':'+60 3 1234 5678','Email':'hello@example.com'}]
    records=[{'premise_id':'P000002','source_records':[{'field':'phone','value':'+60 3 1234 5678','source_url':'https://company.example/contact'},{'field':'email','value':'Not found','source_url':'https://company.example/contact'}]}]
    assert C.contact_counts(rows,records)=={'Phone':1,'Email':0}

def test_m2_building_not_postcode_and_q_sentral():
    assert P._building('Level 23-7 West Wing, Q Sentral, 2A Jalan Stesen Sentral 2, 50470 Kuala Lumpur',country='MY')=='Q Sentral'
    assert P._building('50470 Kuala Lumpur',country='MY')=='Building not established'

def test_m6_visit_hold_not_priority():
    row={'Grade':'A','Check status':'Deep-checked','Visit hold':'Office closure announced; verify first','Visit reason':'Local office confirmed'}
    assert D.priority_rows([row])==[]

def test_l2_l3_specific_exclusion_without_substring_false_hit():
    assert P.exclusion_reason('government agency')=='Government office'
    assert P.exclusion_reason('coworking_space')=='Coworking or shared registration address'
    assert not P.exclusion_reason('aerospace manufacturing')
    assert not P.exclusion_reason('workshop')

def test_l4_mixed_type_window():
    facts=[{'signal':'new_branch','date':date(2025,1,15),'customer_type':'Travel agencies and groups'}]
    assert R.dated_demand(facts,date(2026,12,15),customer_types=('Corporate accounts','Travel agencies and groups'))[0]=='Unknown'
    facts[0]['customer_type']='Corporate accounts'
    assert R.dated_demand(facts,date(2026,12,15),customer_types=('Corporate accounts','Travel agencies and groups'))[0]=='Possible'
