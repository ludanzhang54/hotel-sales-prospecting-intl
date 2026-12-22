#!/usr/bin/env python3
"""Per-run deep-check evidence intake and finalization for H06 international v3.3.4.

This module never performs web research. The executing AI uses permitted public sources,
then records field-level evidence here. All paths are scoped to one run directory.
"""
from __future__ import annotations
import argparse
import csv
import json
import re
import sys
from datetime import date, datetime
from pathlib import Path
from urllib.parse import urlparse

import deliver_v3
import v3_pipeline
import v3_rules
import v334_checks as checks
import hashlib

CHANNEL_FIELDS = ['phase', 'premise_id', 'purpose', 'provider', 'query', 'status', 'source_url', 'result_count', 'pages_read', 'collected_on', 'note', 'demand_checks']
RECALL_PLAN_FIELDS = ['purpose', 'provider', 'query', 'required', 'rationale']
ALLOWED_PURPOSES = {'discovery', 'premises', 'registry', 'operating_evidence', 'contact', 'demand'}
ALLOWED_CHANNEL_STATUS = {'Completed', 'No result', 'Blocked', 'Unavailable', 'Not authorized', 'Skipped'}
ALLOWED_RESULT_STATUS = {'Completed', 'Partial', 'Blocked'}
PLACEHOLDERS = {'', 'unknown', 'not found', 'none', 'not available', 'not published', 'not checked', 'not applicable'}


def _read_csv(path):
    p = Path(path)
    if not p.exists():
        return []
    with p.open(encoding='utf-8-sig', newline='') as f:
        return list(csv.DictReader(f))


def _write_csv(path, rows, fields):
    with Path(path).open('w', encoding='utf-8-sig', newline='') as f:
        w = csv.DictWriter(f, fieldnames=fields, extrasaction='ignore')
        w.writeheader()
        w.writerows(rows)


def _valid_url(value):
    try:
        u = urlparse(str(value or '').strip())
        return u.scheme in {'http', 'https'} and bool(u.netloc) and '.' in u.netloc
    except Exception:
        return False


def _as_bool(value):
    if isinstance(value, bool):
        return value
    return str(value or '').strip().casefold() in {'true', 'yes', '1'}


def _valid_date(value):
    try:
        date.fromisoformat(str(value)[:10])
        return True
    except Exception:
        return False


def _load_run(run_dir):
    run = Path(run_dir).resolve()
    base = Path(__file__).resolve().parents[1] / '_data'
    if not run.is_relative_to(base.resolve()):
        raise SystemExit('Run data must stay inside the skill _data folder')
    manifest_path = run / 'run_manifest.json'
    if not manifest_path.is_file():
        raise SystemExit(f'Missing run_manifest.json: {run}')
    manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
    if manifest.get('schema_version') != '3.3.4':
        raise SystemExit('Run schema is not v3.3.4; keep the original run and start a new run to avoid mixing rules.')
    return run, manifest


def plan_recall(args):
    run, manifest = _load_run(args.run)
    if args.purpose not in {'discovery', 'premises', 'registry'}:
        raise SystemExit('Recall plan purpose must be discovery, premises or registry')
    provider = str(args.provider or '').strip()
    query = str(args.query or '').strip()
    if not provider or not query:
        raise SystemExit('Recall plan needs a provider and an exact query/dataset operation')
    rationale = str(args.rationale or '').strip()
    if not rationale:
        raise SystemExit('Recall plan needs a short rationale')
    path = run / 'recall_plan.csv'
    rows = _read_csv(path)
    key = (args.purpose, provider.casefold(), query.casefold())
    if any((r.get('purpose'), str(r.get('provider') or '').casefold(), str(r.get('query') or '').casefold()) == key for r in rows):
        raise SystemExit('Duplicate recall plan item')
    if len(rows) >= 100:
        raise SystemExit('Recall plan cap of 100 logical operations has been reached')
    rows.append({'purpose': args.purpose, 'provider': provider, 'query': query,
                 'required': 'Yes' if args.required else 'No', 'rationale': rationale})
    _write_csv(path, rows, RECALL_PLAN_FIELDS)
    print(f"planned recall: {args.purpose} / {provider} / {query}")


def log_channel(args):
    run, manifest = _load_run(args.run)
    if args.purpose not in ALLOWED_PURPOSES:
        raise SystemExit('Invalid purpose')
    if args.status not in ALLOWED_CHANNEL_STATUS:
        raise SystemExit('Invalid status')
    if args.status in {'Completed', 'No result', 'Blocked'} and not _valid_url(args.source_url):
        raise SystemExit('A completed, no-result or blocked channel attempt needs its actual source URL')
    if not _valid_date(args.collected_on):
        raise SystemExit('collected_on must be YYYY-MM-DD')
    pages_read = getattr(args, 'pages_read', 0)
    if isinstance(pages_read, bool) or not isinstance(pages_read, int) or pages_read < 0 or pages_read > 10:
        raise SystemExit('pages_read must be an integer between 0 and 10')
    rows = _read_csv(run / 'channel_attempts.csv')
    phase = args.phase
    if phase not in {'recall', 'deepcheck'}:
        raise SystemExit('phase must be recall or deepcheck')
    if phase == 'deepcheck':
        if not args.premise_id or not any(q.get('Premise ID') == args.premise_id for q in _read_csv(run / 'deepcheck_queue.csv')):
            raise SystemExit('deepcheck phase requires a Premise ID in this run queue')
    else:
        plan = _read_csv(run / 'recall_plan.csv')
        planned = any(r.get('purpose') == args.purpose
                      and str(r.get('provider') or '').casefold() == str(args.provider or '').casefold()
                      and str(r.get('query') or '').casefold() == str(args.query or '').casefold()
                      for r in plan)
        if not planned:
            raise SystemExit('Recall attempt was not in this run recall_plan.csv; plan it before executing')
    row = {'phase': phase, 'premise_id': args.premise_id or '', 'purpose': args.purpose, 'provider': args.provider, 'query': args.query,
           'status': args.status, 'source_url': args.source_url or '',
           'result_count': args.result_count if args.result_count is not None else '',
           'pages_read': pages_read,
           'collected_on': args.collected_on, 'note': args.note or '', 'demand_checks': getattr(args,'demand_checks','') or ''}
    if checks.unknown_demand_checks(row): raise SystemExit('Unknown demand_checks: '+', '.join(checks.unknown_demand_checks(row)))
    key = (row['purpose'], row['provider'], row['query'], row['source_url'])
    if phase == 'recall' and sum(1 for r in rows if r.get('phase') == 'recall') >= 100:
        raise SystemExit('Recall operation cap of 100 has been reached; do not exceed it')
    if phase == 'deepcheck' and sum(1 for r in rows if r.get('phase') == 'deepcheck' and r.get('premise_id') == args.premise_id) >= 7:
        raise SystemExit('Deep-check budget is exhausted for this premise (initial search + up to 6 gap searches)')
    if any((r.get('phase'), r.get('premise_id'), r.get('purpose'), str(r.get('provider') or '').casefold(), str(r.get('query') or '').casefold())
           == (phase, row['premise_id'], row['purpose'], str(row['provider'] or '').casefold(), str(row['query'] or '').casefold())
           for r in rows):
        raise SystemExit('Duplicate channel attempt; do not log the same source/query twice')
    rows.append(row)
    _write_csv(run / 'channel_attempts.csv', rows, CHANNEL_FIELDS)
    print(f"logged channel attempt: {row['purpose']} / {row['provider']} / {row['status']}")


def exclusion_row(result, as_of):
    ex = result.get('exclusion')
    if not ex:
        return None
    if not isinstance(ex, dict) or ex.get('reason') not in {'Ceased operations','Deregistered','Moved away','Excluded customer type'}:
        raise ValueError('invalid exclusion reason')
    if result.get('status') != 'Completed' or ex.get('same_entity_and_local_premise') is not True or ex.get('conflicting_evidence') is not False:
        raise ValueError('exclusion requires confirmed same local premise with no conflicting evidence')
    if not all(str(ex.get(k) or '').strip() for k in ('former_address','basis','source_url')) or not _valid_url(ex.get('source_url')):
        raise ValueError('exclusion needs actual local address, basis and public/reusable source')
    if ex['reason']=='Moved away' and (not str(ex.get('new_address') or '').strip() or ex['new_address'].casefold().strip()==ex['former_address'].casefold().strip()):
        raise ValueError('move requires distinct confirmed former and new addresses')
    effective = ex.get('effective_date')
    if effective:
        if not _valid_date(effective) or date.fromisoformat(effective[:10]) > as_of:
            raise ValueError('exclusion must already be effective, not a future event')
    elif ex.get('confirmed_current') is not True:
        raise ValueError('unknown effective date requires independently confirmed current status')
    if not any(ev.get('field')=='exclusion' and ev.get('source_url')==ex['source_url'] and ev.get('value')==ex['basis'] for ev in result.get('source_records') or []):
        raise ValueError('exclusion must have matching field-level evidence')
    return {'Premise ID':result['premise_id'],'Company':result['company'],'Reason':ex['reason'],
            'Effective date':effective or 'Unknown','Collected on':result['collected_on'],'Evidence ID/source':ex['source_url']}


def _validate_result(result, queue_row, manifest):
    errors = []
    if {'historical_room_nights','last_stay','confirmed_old','billing','history'} & set(result):
        errors.append('Internal hotel account data is outside this prospecting workflow')
    if result.get('run_id') != manifest.get('run_id'):
        errors.append('run_id does not match this run manifest')
    if result.get('premise_id') != queue_row.get('Premise ID'):
        errors.append('premise_id does not match the selected queue row')
    if result.get('company') != queue_row.get('Company'):
        errors.append('company does not match the selected queue row')
    if result.get('status') not in ALLOWED_RESULT_STATUS:
        errors.append('status must be Completed, Partial or Blocked')
    if not _valid_date(result.get('collected_on')):
        errors.append('collected_on must be YYYY-MM-DD')
    if result.get('scale') not in {'Large', 'Medium', 'Small', 'Unknown'}:
        errors.append('scale must be Large, Medium, Small or Unknown')
    if result.get('scale_basis') not in (v3_rules.SCALE_BASES | {'unknown', 'branch_only',
            'foreign_registration_only', 'new_registration_only', 'group_affiliation_only'}):
        errors.append('invalid scale_basis')
    if result.get('verification') not in {'Two sources agree', 'Single source', 'Needs verification'}:
        errors.append('invalid verification')
    if type(result.get('public_contact_verified')) is not bool:
        errors.append('public_contact_verified must be boolean')
    if result.get('scale') in {'Large', 'Medium'} and result.get('scale_basis') not in (v3_rules.SCALE_BASES - {'recall_name_clue'}):
        errors.append('Large/Medium scale requires substantive local evidence basis')
    if result.get('scale') == 'Small' and result.get('provisional_scale_clue'):
        errors.append('Small cannot carry provisional scale clue')
    source_records = result.get('source_records')
    if not isinstance(source_records, list) or not source_records:
        errors.append('source_records must contain field-level source evidence')
        source_records = []
    valid_hosts = set()
    fields_with_source = set()
    for item in source_records:
        if not isinstance(item, dict):
            errors.append('source_records contains a non-object')
            continue
        field = str(item.get('field') or '').strip()
        value = str(item.get('value') or '').strip()
        url = item.get('source_url')
        collected = item.get('collected_on') or result.get('collected_on')
        if not field:
            errors.append('source record missing field')
        if not _valid_url(url):
            errors.append(f'source record for {field or "unknown field"} has no valid source_url')
        if not _valid_date(collected):
            errors.append(f'source record for {field or "unknown field"} has invalid collected_on')
        if field and _valid_url(url):
            fields_with_source.add(field.casefold())
            valid_hosts.add(urlparse(url).netloc.casefold().removeprefix('www.'))
        if not value:
            errors.append(f'source record for {field or "unknown field"} has no recorded value/result')
    for key in ('identity_status', 'operating_address', 'main_business', 'industry', 'scale'):
        value = str(result.get(key) or '').strip()
        if value and value.casefold() not in PLACEHOLDERS and key.casefold() not in fields_with_source:
            errors.append(f'{key} has a value but no matching field-level source record')
    for key in ('phone', 'business_messaging', 'email', 'contact_or_department', 'website', 'public_enquiry_form'):
        value = str(result.get(key) or '').strip()
        if value and value.casefold() not in PLACEHOLDERS and key.casefold() not in fields_with_source:
            errors.append(f'{key} has a value but no matching field-level source record')
    if result.get('status') == 'Completed' and result.get('provisional_scale_clue'):
        errors.append('Completed deep-check cannot carry a provisional name scale clue; use verified scale or Unknown')
    for key in ('scale','industry','phone','email','business_messaging','public_enquiry_form'):
        value=result.get(key)
        if checks.supported(value) and not any(e.get('field')==key and checks.matching_value(key,value,e) for e in source_records if isinstance(e,dict)):
            errors.append(f'{key} asserted value is not supported by matching non-placeholder field evidence')
    if result.get('visit_reason') and checks.supported(result.get('visit_reason')) and not any(e.get('field')=='visit_reason' and checks.matching_value('visit_reason',result['visit_reason'],e) for e in source_records):
        errors.append('visit_reason must match a specific sourced fact')
    loc=result.get('operating_point')
    if loc is not None:
        if not isinstance(loc,dict) or not checks.valid_url(loc.get('source_url')) or not str(loc.get('precision') or '').strip() or not str(loc.get('address') or '').strip() or checks.norm(loc.get('address'))!=checks.norm(result.get('operating_address')) or v3_rules.distance_m((0,0),(loc.get('lat'),loc.get('lon'))) is None:
            errors.append('operating_point must contain the verified operating address, valid WGS84 lat/lon, source URL and precision')
        elif not any(e.get('field')=='operating_point' and e.get('source_url')==loc['source_url'] and e.get('normalized_value')==[loc['lat'],loc['lon']] and checks.supported(e.get('value')) for e in source_records):
            errors.append('operating_point lacks matching coordinates in source evidence')
    if result.get('visit_hold') and not any(e.get('field')=='visit_hold' and e.get('value')==result['visit_hold'] and checks.valid_url(e.get('source_url')) for e in source_records):
        errors.append('visit_hold must be supported by a specific current closure/relocation/conflict source')
    if result.get('verification') == 'Two sources agree' and len(valid_hosts) < 2:
        errors.append('Two sources agree requires at least two distinct source hosts')
    if result.get('public_contact_verified'):
        def actual_contact(k):
            return checks.contact_supported(k,result.get(k),source_records)
        if not any(actual_contact(k) for k in ('phone', 'business_messaging', 'email', 'public_enquiry_form')):
            errors.append('public_contact_verified is true but no public business contact is present')
    facts = result.get('demand_facts') or []
    if not isinstance(facts, list):
        errors.append('demand_facts must be a list')
    else:
        for fact in facts:
            if not isinstance(fact, dict) or not _valid_url(fact.get('source_url')):
                errors.append('each demand fact needs a source_url')
                continue
            if fact.get('signal') not in (v3_rules.EXPLICIT_SIGNALS | v3_rules.POSSIBLE_SIGNALS | v3_rules.CONTEXT_ONLY_SIGNALS):
                errors.append('unsupported demand signal class')
            if fact.get('date') and not _valid_date(fact.get('date')):
                errors.append('demand fact date must be YYYY-MM-DD or null')
            if fact.get('customer_type') not in (None,*v3_rules.TYPES):
                errors.append('invalid demand fact customer type')
            if fact.get('signal') in v3_rules.EXPLICIT_SIGNALS|v3_rules.POSSIBLE_SIGNALS and not any(e.get('field')=='demand_signals' and checks.supported(e.get('value')) and e.get('signal')==fact.get('signal') and (e.get('event_date') or None)==(fact.get('date') or None) and e.get('source_url')==fact.get('source_url') for e in source_records):
                errors.append('positive demand fact has no matching signal/date/source evidence')
    visit_reason = str(result.get('visit_reason') or '').strip()
    if visit_reason and visit_reason.casefold() not in PLACEHOLDERS and 'visit_reason' not in fields_with_source:
        errors.append('visit_reason has no source record')
    if result.get('exclusion'):
        # Match the existing final acceptance requirement at evidence intake.
        # Do not make a confirmed exclusion depend on irrelevant contact or demand searches.
        if len(source_records) < 2:
            errors.append('Confirmed exclusion requires at least two field-level source records; record the original premise and corroborating current status')
        try:
            exclusion_row(result, date.fromisoformat(str(result.get('collected_on'))[:10]))
        except (ValueError, TypeError, KeyError) as exc:
            errors.append(str(exc))
    if result.get('status') == 'Completed' and not result.get('exclusion'):
        required_fields = {'identity_status', 'operating_address', 'industry', 'main_business', 'scale',
                           'phone', 'business_messaging', 'email', 'contact_or_department', 'website',
                           'demand_signals', 'verification', 'visit_reason'}
        missing_fields = required_fields - fields_with_source
        if missing_fields:
            errors.append('Completed deep-check missing field-level checks: ' + ', '.join(sorted(missing_fields)))
        if not result.get('identity_status') or result.get('identity_status') in {'Unresolved', 'Needs verification'}:
            errors.append('a Completed deep-check needs resolved local identity status')
        if not result.get('operating_address'):
            errors.append('a Completed deep-check needs a verified operating address')
    return errors


def add_result(args):
    run, manifest = _load_run(args.run)
    input_path = Path(args.input)
    result = json.loads(input_path.read_text(encoding='utf-8'))
    queue = _read_csv(run / 'deepcheck_queue.csv')
    queue_row = next((r for r in queue if r.get('Premise ID') == result.get('premise_id')), None)
    if not queue_row:
        raise SystemExit('Premise ID is not in this run deepcheck_queue.csv')
    errors = _validate_result(result, queue_row, manifest)
    if errors:
        raise SystemExit('Deep-check evidence rejected:\n- ' + '\n- '.join(errors))
    attempts = _read_csv(run / 'channel_attempts.csv')
    new_attempts = []
    for item in result.get('channel_attempts') or []:
        row = {'phase': 'deepcheck', 'premise_id': result['premise_id'],
               'purpose': item.get('purpose'), 'provider': item.get('provider'), 'query': item.get('query'),
               'status': item.get('status'), 'source_url': item.get('source_url') or '',
               'result_count': item.get('result_count', ''), 'pages_read': int(item.get('pages_read') or 0),
               'collected_on': item.get('collected_on') or result['collected_on'],
               'note': item.get('note') or f"Premise {result['premise_id']}", 'demand_checks': ';'.join(item.get('demand_checks') or []) if isinstance(item.get('demand_checks'),list) else item.get('demand_checks','')}
        if row['purpose'] not in ALLOWED_PURPOSES or row['status'] not in ALLOWED_CHANNEL_STATUS:
            raise SystemExit('Invalid channel_attempt in deep-check result')
        if row['status'] in {'Completed', 'No result', 'Blocked'} and not _valid_url(row['source_url']):
            raise SystemExit('A completed/no-result/blocked channel attempt needs a source URL')
        if not _valid_date(row['collected_on']):
            raise SystemExit('Invalid collected_on in channel_attempt')
        if row['pages_read'] < 0:
            raise SystemExit('pages_read cannot be negative')
        if checks.unknown_demand_checks(row): raise SystemExit('Unknown demand_checks: '+', '.join(checks.unknown_demand_checks(row)))
        new_attempts.append(row)
    if not new_attempts:
        raise SystemExit('Every deep-check result needs at least one actual per-premise channel attempt')
    existing_deep_attempts = [r for r in attempts if r.get('phase') == 'deepcheck' and r.get('premise_id') == result['premise_id']]
    new_keys = [(x['purpose'], str(x['provider']).casefold(), str(x['query']).casefold(), x['source_url']) for x in new_attempts]
    existing_keys = [(x.get('purpose'), str(x.get('provider') or '').casefold(), str(x.get('query') or '').casefold(), x.get('source_url')) for x in existing_deep_attempts]
    if len(new_keys) != len(set(new_keys)) or any(k in existing_keys for k in new_keys):
        raise SystemExit('Duplicate per-premise deep-check channel attempt')
    if len(existing_deep_attempts) + len(new_attempts) > 7:
        raise SystemExit('Deep-check budget exceeded for this premise')
    if sum(int(r.get('pages_read') or 0) for r in existing_deep_attempts + new_attempts) > 10:
        raise SystemExit('Deep-check page-read budget exceeded for this premise (maximum 10)')
    results_path = run / 'deepcheck_results.jsonl'
    existing = []
    if results_path.exists():
        existing = [json.loads(x) for x in results_path.read_text(encoding='utf-8').splitlines() if x.strip()]
    if any(x.get('premise_id') == result.get('premise_id') for x in existing):
        raise SystemExit('A deep-check result already exists for this Premise ID; do not overwrite silently')
    with results_path.open('a', encoding='utf-8') as f:
        f.write(json.dumps(result, ensure_ascii=False, sort_keys=True) + '\n')
    _write_csv(run / 'channel_attempts.csv', attempts + new_attempts, CHANNEL_FIELDS)
    print(f"saved deep-check result for {result['premise_id']} ({result['status']})")


def _normalise_demand_facts(facts):
    out = []
    for fact in facts or []:
        item = {'signal': fact.get('signal'),
                'date': date.fromisoformat(fact['date']) if fact.get('date') else None,
                'documented_current': _as_bool(fact.get('documented_current')),
                'announced_future': _as_bool(fact.get('announced_future')), 'customer_type': fact.get('customer_type')}
        out.append(item)
    return out


def _apply_result(row, result, as_of, attempts=None, manifest=None):
    row = dict(row)
    row['Check status'] = 'Deep-checked' if result['status'] == 'Completed' else 'Partial deep-check (provisional)'
    mapping = {
        'Industry': 'industry', 'Main business': 'main_business', 'Scale clue': 'scale',
        'Phone': 'phone', 'Business messaging': 'business_messaging', 'Email': 'email',
        'Website': 'website', 'Public enquiry form': 'public_enquiry_form',
        'Contact or department': 'contact_or_department', 'Contact source': 'contact_source',
        'Other-city/overseas offices or clients': 'other_city_offices',
        'Identity status': 'identity_status', 'Verification': 'verification',
    }
    for target, source in mapping.items():
        value = result.get(source)
        if value not in (None, ''):
            row[target] = value
    row['Operating address'] = result.get('operating_address') or row.get('Operating address')
    row['Target industry'] = v3_pipeline.is_target_industry(row.get('Industry'), str(row.get('Customer type(s)') or '').split('; '))
    row['Scale clue'] = result.get('scale') or 'Unknown'
    types=str(row.get('Customer type(s)') or '').split('; ')
    attempts=attempts if attempts is not None else result.get('channel_attempts') or []
    covered,_,_=checks.demand_coverage(attempts,types)
    positive=[f for f in result.get('demand_facts') or [] if (f.get('signal') not in v3_rules.EXPLICIT_SIGNALS|v3_rules.POSSIBLE_SIGNALS or checks.positive_fact_supported(f,result.get('source_records') or [],attempts)) and (not f.get('customer_type') or f.get('customer_type') in types)]
    normalised_facts = _normalise_demand_facts(positive)
    row['_demand_complete']=covered and result['status']=='Completed'
    row['Visit hold']=result.get('visit_hold') or (checks.AUTO_HOLD if checks.local_visit_caution(result) else ('Verify local identity before visiting' if result.get('verification')=='Needs verification' else 'None'))
    row['Demand signals'], expired = v3_rules.dated_demand(normalised_facts, as_of,
                                                            completed=row['_demand_complete'], customer_types=str(row.get('Customer type(s)') or '').split('; '))
    row['Expired demand signals'] = '; '.join(expired) if expired else 'None'
    row['Preferred contact route'] = result.get('preferred_contact_route') or 'Reception / manual verification'
    row['Visit reason'] = result.get('visit_reason') or 'None established'
    row['Collected on'] = result['collected_on']
    row['Public contact verified'] = _as_bool(result.get('public_contact_verified'))
    row['Scale basis'] = result.get('scale_basis') or 'unknown'
    row['Provisional scale clue'] = _as_bool(result.get('provisional_scale_clue'))
    row['Evidence'] = '; '.join(f"{x.get('field')}: {x.get('value')} ({x.get('source_url')})"
                                for x in result.get('source_records') or [])
    row['_demand_facts'] = normalised_facts
    if manifest:
        country=manifest['hotel'].get('country','')
        old_building=v3_pipeline._building(row.get('_initial_address',''),country=country)
        new_building=v3_pipeline._building(row['Operating address'],country=country)
        old_address=row.get('_initial_address','')
        loc=result.get('operating_point')
        if loc:
            d=v3_rules.distance_m((manifest['location']['lat'],manifest['location']['lon']),(loc['lat'],loc['lon']))
            row['Raw distance']=d; row['Distance (m)']=v3_rules.display_distance(d)
            row['Coordinates']=f"{loc['lat']:.6f}, {loc['lon']:.6f}"
            row['Coordinate source']=f"{loc['precision']}; {loc['source_url']}"
        elif old_address and checks.norm(old_address)!=checks.norm(row['Operating address']):
            # An address extension at the same unambiguously named building can retain its building point.
            same_name=v3_pipeline.norm_building(old_building)==v3_pipeline.norm_building(new_building)
            same_building=(same_name and old_building!='Building not established')
            # If no building name is available, require matching street + street number and no conflicting building.
            old_parts=v3_pipeline.premise_fields.split_address(old_address,country=country)
            new_parts=v3_pipeline.premise_fields.split_address(row['Operating address'],country=country)
            same_street=(old_parts.number and old_parts.number==new_parts.number and old_parts.street and checks.norm(old_parts.street)==checks.norm(new_parts.street) and (same_name or new_building=='Building not established'))
            if not (same_building or same_street):
                row['Raw distance']=None; row['Distance (m)']='Unknown'; row['Coordinates']='Unknown'
                row['Coordinate source']='Corrected address: point not verified'
                row['Visit hold']='Corrected address point not verified; do not visit'
        row['Building group']=new_building
    return row


def rebuild_final_rows(rows, queue, results, manifest, as_of, attempts):
    rows=[dict(r) for r in rows]
    by_id={r['premise_id']:r for r in results}
    row_by_id = {r['Premise ID']: r for r in rows}
    for q in queue:
        if q['Premise ID'] in by_id and q['Premise ID'] in row_by_id:
            orig=row_by_id[q['Premise ID']]; orig['_initial_address']=orig.get('Operating address','')
            pa=[a for a in attempts if a.get('phase')=='deepcheck' and a.get('premise_id')==q['Premise ID']]
            orig.update(_apply_result(orig,by_id[q['Premise ID']],as_of,pa,manifest))
    excluded_after = {r['premise_id']:exclusion_row(r,as_of) for r in results if r.get('exclusion')}
    for row in rows:
        pid=row['Premise ID']
        if pid in excluded_after: continue
        if pid in by_id and (row.get('Raw distance') is None or not v3_pipeline.scope_from_hotel(manifest['hotel']).contains(float(row['Raw distance']))):
            r=by_id[pid]; loc=r.get('operating_point') or {}
            withheld=row.get('Raw distance') is None
            excluded_after[pid]={'Premise ID':pid,'Company':row['Company'],'Reason':('Withheld: corrected address point unverified' if withheld else 'Moved outside requested scope')+'; '+str(row.get('Operating address') or ''),'Effective date':'Unknown','Collected on':r['collected_on'],'Evidence ID/source':loc.get('source_url') or next((e['source_url'] for e in r.get('source_records',[]) if e.get('field')=='operating_address'),'Unknown')}
    rated = []
    for row in rows:
        if row['Premise ID'] in excluded_after:
            continue
        status = row.get('Check status', 'Provisional')
        facts = row.get('_demand_facts', [])
        if status == 'Deep-checked':
            demand, expired = v3_rules.dated_demand(facts, as_of, completed=row.get('_demand_complete',False), customer_types=str(row.get('Customer type(s)') or '').split('; '))
        else:
            demand, expired = 'Unknown', []
        if status == 'Deep-checked':
            scale = row.get('Scale clue') or 'Unknown'
            scale_basis = row.get('Scale basis') or 'unknown'
            public_contact = _as_bool(row.get('Public contact verified'))
            verification = row.get('Verification') if row.get('Verification') in {'Two sources agree', 'Single source'} else 'Needs verification'
        else:
            scale, scale_basis, public_contact, verification = 'Unknown', ('recall_name_clue' if _as_bool(row.get('Provisional scale clue')) else 'unknown'), False, 'Needs verification'
        try:
            distance = float(row.get('Raw distance'))
        except (TypeError, ValueError):
            distance = None
        inp = v3_rules.RatingInput(
            premise_id=row['Premise ID'], distance=distance, demand=demand,
            target_industry=str(row.get('Target industry')).casefold() == 'true',
            scale=scale if scale in {'Large', 'Medium', 'Small', 'Unknown'} else 'Unknown',
            scale_basis=scale_basis, provisional_scale_clue=_as_bool(row.get('Provisional scale clue')),
            public_contact_verified=public_contact,
            verification=verification,
            check_status=status if status in {'Deep-checked', 'Provisional', 'Partial deep-check (provisional)'} else 'Provisional',
            eligible=True, distance_verified=True)
        decision = v3_rules.classify_rating(inp, v3_pipeline.scope_from_hotel(manifest['hotel']))
        row['Demand signals'] = demand
        row['Grade'] = decision.rating.grade if decision.rating else 'Not graded'
        row['Score'] = decision.rating.score if decision.rating else 'Not graded'
        row['Grade reasons'] = ', '.join(decision.rating.reasons) if decision.rating else decision.status
        row['Visit reason'] = row.get('Visit reason') or 'None established'
        row['No.'] = 0
        rated.append(row)
    order = {'A': 0, 'B': 1, 'C': 2, 'Not graded': 3}
    rated.sort(key=lambda r: (order.get(r.get('Grade'), 9),
                              -(int(r.get('Score')) if str(r.get('Score')).isdigit() else 0),
                              r.get('Scale clue') != 'Large', float(r.get('Raw distance') or 10**9), r['Premise ID']))
    for i, row in enumerate(rated, 1):
        row['No.'] = i
    return rated, excluded_after


def finalize(args):
    run, manifest = _load_run(args.run)
    as_of = date.fromisoformat(args.as_of) if args.as_of else date.today()
    with (run / 'selected_initial.csv').open(encoding='utf-8-sig', newline='') as f:
        rows = list(csv.DictReader(f))
    queue = _read_csv(run / 'deepcheck_queue.csv')
    problems=checks.queue_errors(run,manifest,rows,queue)
    if problems: raise SystemExit('Original queue integrity failed: '+ '; '.join(problems))
    results_path = run / 'deepcheck_results.jsonl'
    results = [json.loads(x) for x in results_path.read_text(encoding='utf-8').splitlines() if x.strip()] if results_path.exists() else []
    by_id = {x['premise_id']: x for x in results}
    missing = [q['Premise ID'] for q in queue if q['Premise ID'] not in by_id]
    queue_by_id = {q['Premise ID']: q for q in queue}
    for result in results:
        qrow = queue_by_id.get(result.get('premise_id'))
        if qrow is None:
            raise SystemExit(f"Deep-check result is outside the current queue: {result.get('premise_id')}")
        problems = _validate_result(result, qrow, manifest)
        if problems:
            raise SystemExit('Stored deep-check evidence is invalid:\n- ' + '\n- '.join(problems))
    if missing and not args.allow_partial:
        raise SystemExit('Deep-check queue is incomplete; no final files generated. Missing: ' + ', '.join(missing))
    partial_results = [r for r in results if r.get('status') != 'Completed']
    if partial_results and not args.allow_partial:
        raise SystemExit('Some deep-checks are Partial/Blocked; use --allow-partial only when a partial delivery is explicitly requested')
    attempts=_read_csv(run/'channel_attempts.csv')
    rated, excluded_after=rebuild_final_rows(rows,queue,results,manifest,as_of,attempts)
    excluded = [r for r in _read_csv(run / 'excluded.csv') if r.get('Premise ID') not in excluded_after] + list(excluded_after.values())
    _write_csv(run / 'excluded.csv', excluded, deliver_v3.EXCLUDED_COLUMNS)
    _write_csv(run / 'post_deepcheck_excluded.csv', list(excluded_after.values()), deliver_v3.EXCLUDED_COLUMNS)
    pending = _read_csv(run / 'pending.csv') or []
    hotel=manifest['hotel']
    scope_text,scope_problems=checks.scope_coverage(run,manifest,attempts)
    details=checks.demand_detail(rows,results,attempts)
    delivery_limits=checks.sales_limits(manifest,queue,results,details,list(excluded_after.values()))
    data = {'run_id': manifest['run_id'], 'generated': datetime.now().isoformat(timespec='seconds'),
            'hotel': manifest['hotel'], 'profile': manifest['profile'], 'location': manifest['location'],
            'recall': manifest['recall'], 'rows': rated, 'excluded': excluded, 'pending': pending,
            'evidence': [], 'limits': delivery_limits, 'notes': {}, 'coverage_text': scope_text, 'results': results,
            'channel_attempts': _read_csv(run / 'channel_attempts.csv') or [],
            'customer_types': manifest.get('customer_types') or hotel.get('customer_types') or ['Corporate accounts'],
            'customer_type': 'All_requested_types' if len(manifest.get('customer_types') or hotel.get('customer_types') or ['Corporate accounts']) > 1 else (manifest.get('customer_types') or hotel.get('customer_types') or ['Corporate accounts'])[0],
            'empty_reason': manifest.get('empty_reason')}
    evidence = []
    for result in results:
        for item in result.get('source_records') or []:
            evidence.append({'Premise ID': result['premise_id'], 'Company': result['company'],
                             'Field': item.get('field'), 'Evidence': item.get('value'),
                             'Source': item.get('source_url'), 'Collected on': item.get('collected_on') or result['collected_on'],
                             'Evidence class': item.get('source_type') or 'public source'})
    data['evidence'] = evidence + details + checks.scope_evidence(run,manifest)
    data['notes']['Deep-check plan'] = f"{len(queue)} selected; {sum(1 for r in results if r['status'] == 'Completed')} completed; {len(missing)} missing"
    data['notes']['Candidate cap'] = f"{manifest['counts']['selected']} retained; {manifest['counts']['capped']} capped; nearest-first before grade ranking"
    data['notes']['Channel attempts'] = str(len(_read_csv(run / 'channel_attempts.csv')))
    xlsx, docx = deliver_v3.file_names(manifest['hotel']['name'], manifest['hotel']['band_label'],
                                       datetime.now().strftime('%Y%m%d'), data)
    xlsx_path, docx_path = run / xlsx, run / docx
    bad = v3_rules.check_final_paths([xlsx_path, docx_path])
    if bad:
        raise SystemExit('Deliverable path exceeds the Windows legacy limit: ' + bad[0])
    deliver_v3.write_workbook(data, xlsx_path)
    deliver_v3.write_visit_guide(data, docx_path)
    # Persist the exact final rows and update the run manifest for this run only.
    fields = list(deliver_v3.INTERNAL_COLUMNS)
    with (run / 'prospects_internal.csv').open('w', encoding='utf-8-sig', newline='') as f:
        w = csv.DictWriter(f, fieldnames=fields, extrasaction='ignore')
        w.writeheader()
        for row in rated:
            w.writerow({k: deliver_v3.clean(row.get(k)) for k in fields})
    manifest['rating_as_of']=as_of.isoformat()
    manifest['counts']['post_deepcheck_excluded'] = len(excluded_after)
    manifest['counts']['excluded'] = len(excluded)
    manifest['counts']['deepcheck_completed'] = sum(1 for r in results if r['status'] == 'Completed')
    manifest['counts']['deepcheck_partial'] = sum(1 for r in results if r['status'] != 'Completed')
    manifest['final_files'] = {'xlsx': xlsx, 'docx': docx}
    manifest['allow_partial_delivery'] = bool(args.allow_partial)
    manifest['run_status'] = 'partial' if missing or any(r['status'] != 'Completed' for r in results) else 'finalized_pending_validation'
    (run / 'run_manifest.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=1, default=str), encoding='utf-8')
    print(json.dumps({'run_dir': str(run), 'xlsx': str(xlsx_path), 'docx': str(docx_path),
                      'deepcheck_completed': manifest['counts']['deepcheck_completed'],
                      'deepcheck_partial': manifest['counts'].get('deepcheck_partial', 0),
                      'missing': missing, 'status': manifest['run_status']}, ensure_ascii=False, indent=2))


def main():
    p = argparse.ArgumentParser(description='H06 international per-run deep-check evidence and finalization')
    sub = p.add_subparsers(dest='cmd', required=True)
    plan = sub.add_parser('plan-recall')
    plan.add_argument('--run', required=True); plan.add_argument('--purpose', required=True, choices=['discovery', 'premises', 'registry'])
    plan.add_argument('--provider', required=True); plan.add_argument('--query', required=True)
    plan.add_argument('--rationale', required=True); flags = plan.add_mutually_exclusive_group()
    flags.add_argument('--required', dest='required', action='store_true', default=True)
    flags.add_argument('--optional', dest='required', action='store_false')
    log = sub.add_parser('log-channel')
    log.add_argument('--run', required=True)
    log.add_argument('--phase', required=True, choices=['recall', 'deepcheck'])
    log.add_argument('--premise-id', default='')
    log.add_argument('--purpose', required=True, choices=sorted(ALLOWED_PURPOSES))
    log.add_argument('--provider', required=True); log.add_argument('--query', required=True)
    log.add_argument('--status', required=True, choices=sorted(ALLOWED_CHANNEL_STATUS)); log.add_argument('--source-url')
    log.add_argument('--result-count', type=int); log.add_argument('--pages-read', type=int, default=0)
    log.add_argument('--demand-checks', default='', help='Semicolon-separated signal categories actually searched'); log.add_argument('--collected-on', default=date.today().isoformat()); log.add_argument('--note', default='')
    cov=sub.add_parser('record-coverage'); cov.add_argument('--run',required=True); cov.add_argument('--input',required=True)
    add = sub.add_parser('add'); add.add_argument('--run', required=True); add.add_argument('--input', required=True)
    fin = sub.add_parser('finalize'); fin.add_argument('--run', required=True); fin.add_argument('--as-of'); fin.add_argument('--allow-partial', action='store_true')
    args = p.parse_args()
    if args.cmd == 'plan-recall': plan_recall(args)
    elif args.cmd == 'log-channel': log_channel(args)
    elif args.cmd == 'record-coverage':
        run,manifest=_load_run(args.run); raw=json.loads(Path(args.input).read_text(encoding='utf-8')); (run/'recall_coverage.json').write_text(json.dumps(raw,ensure_ascii=False,indent=2),encoding='utf-8'); _,issues=checks.scope_coverage(run,manifest,_read_csv(run/'channel_attempts.csv'));
        if issues: raise SystemExit('; '.join(issues))
    elif args.cmd == 'add': add_result(args)
    else:
        import validate_run
        try:
            finalize(args)
        except SystemExit:
            validate_run.write_acceptance(args.run)
            raise
        result = validate_run.write_acceptance(args.run)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        sys.exit(0 if result['status'] == 'COMPLETE' else 2 if result['status'] == 'PARTIAL' else 1)

if __name__ == '__main__':
    main()
