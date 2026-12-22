"""End-to-end v3 run: locate -> recall -> distance -> rate -> deliver.

Input is a hotel name (plus jurisdiction); default scope is a 1 km corporate-account
band. No API key, account or paid service is used. The hotel point comes from the
hotel's own published coordinates or an independently matched Wikidata statement;
recall can use the optional no-key Overture adapter or a supplied premises CSV.

Nothing here guesses a coordinate: a candidate without a point is a pending-location
lead, and a hotel without a verified point produces a zero-row delivery with an
explanation. Overture rows remain provisional recall clues, never verified facts.
"""
from __future__ import annotations
from dataclasses import asdict, replace
from datetime import date, datetime
import csv
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import site
import sys
import sysconfig
from types import SimpleNamespace
from urllib.parse import urlparse

import country_profiles
import deliver_v3
import locate as locate_mod
import premise_fields
import v3_rules

TARGET_INDUSTRIES = {
    'IT', 'Trading', 'Manufacturing', 'Finance', 'Consulting/legal/accounting', 'Pharmaceutical',
    'Construction/engineering', 'Logistics/freight', 'Property', 'Media/advertising',
    'Energy/automotive',
}

# Overture basic_category -> (display industry, target?). Unknown office-like categories
# are kept as "Other" but never scored as a target industry.
CATEGORY_INDUSTRY = {
    'corporate_or_business_office': ('Other', False),
    'professional_service': ('Consulting/legal/accounting', True),
    'financial_service': ('Finance', True),
    'real_estate_service': ('Property', True),
    'media_service': ('Media/advertising', True),
    'technology': ('IT', True),
    'information_technology': ('IT', True),
    'logistics': ('Logistics/freight', True),
    'construction': ('Construction/engineering', True),
    'manufacturing': ('Manufacturing', True),
    'energy': ('Energy/automotive', True),
    'pharmaceutical': ('Pharmaceutical', True),
    'bank': ('Finance', True),
    'insurance': ('Finance', True),
    'consulting': ('Consulting/legal/accounting', True),
    'legal': ('Consulting/legal/accounting', True),
    'accounting': ('Consulting/legal/accounting', True),
    'travel_agency': ('Travel/events', False),
    'training_provider': ('Education/training', False),
    'event_management': ('Travel/events', False),
    'wedding_planner': ('Wedding', False),
    'trade_association': ('Associations', False),
    'chamber_of_commerce': ('Associations', False),
}
OFFICE_HINT = re.compile(r'office|corporate|business|consult|legal|account|financ|bank|insur|real.?estate|'
                         r'propert|media|advertis|technolog|software|logistic|freight|construct|engineer|'
                         r'manufactur|energy|pharma|holding|company|management|agency|association|chamber', re.I)
EXCLUDE_CATEGORY = re.compile(r'(?:^|[\s_\-/])(?:restaurant|cafe|coffee|bar|pub|food|store|shop|retail|boutique|bookstore|shopping|mall|supermarket|hotel|hostel|resort|school|university|clinic|hospital|salon|spa|gym|fitness|grocery|pharmacy|dentist|atm|parking|fuel|car_wash|museum|church|temple|mosque|theatre|cinema|stadium)(?:$|[\s_\-/])', re.I)

def exclusion_reason(category):
    cat=str(category or '')
    if re.search(r'government|public administration',cat,re.I): return 'Government office'
    if re.search(r'cowork|co.working|virtual.office|serviced.office',cat,re.I): return 'Coworking or shared registration address'
    if re.search(r'\b(?:hotel|hostel|resort)\b|(?:^|_)hotel(?:_|$)',cat,re.I): return 'Competing accommodation business'
    if EXCLUDE_CATEGORY.search(cat): return 'Excluded business category: '+cat
    return ''


def parse_scope(text):
    text = (text or '1 km').strip().lower().replace('–','-').replace('—','-')
    text = re.sub(r'^within\s+', '', text)
    m = re.fullmatch(r'(over\s+|>\s*)?(\d+(?:\.\d+)?)\s*(km|m)?\s*(?:-|to)\s*(\d+(?:\.\d+)?)\s*(km|m)?', text)
    if m:
        unit1, unit2 = m.group(3) or m.group(5) or 'km', m.group(5) or m.group(3) or 'km'
        lo = float(m.group(2)) * (1000 if unit1 == 'km' else 1)
        hi = float(m.group(4)) * (1000 if unit2 == 'km' else 1)
        try:
            scope = v3_rules.Scope(lo, hi, not bool(m.group(1)))
        except ValueError as exc:
            raise SystemExit(str(exc))
    else:
        m = re.fullmatch(r'(\d+(?:\.\d+)?)\s*(km|m)?', text)
        if not m:
            raise SystemExit('Specify a radius or band, e.g. 1 km, 6-10 km, or over 5 to 10 km')
        scope = v3_rules.Scope(0, float(m.group(1)) * (1000 if (m.group(2) or 'km') == 'km' else 1))
    if scope.upper_m <= 0:
        raise SystemExit('Distance must be positive')
    return scope


def parse_band(text):
    return parse_scope(text).upper_m


def band_label(lower, upper, inclusive=True):
    return f'{"" if inclusive else ">"}{lower/1000:g}-{upper/1000:g} km'


def scope_from_hotel(hotel):
    return v3_rules.Scope(float(hotel.get('band_lower_m',0)), float(hotel.get('band_upper_m',1000)), hotel.get('band_lower_inclusive', True))


NAME_SCALE = re.compile(r'\b(?:group|branch|international|import|export|cross.border|supply.chain)\b|集团|集團|分公司|国际|國際|进出口|進出口|跨境|供应链|供應鏈', re.I)


def is_target_industry(industry, types):
    # Use the verified industry after deep-check; a recall category cannot retain a wrong score.
    i = str(industry or '').strip().casefold()
    aliases = {'professional services':'consulting/legal/accounting','consulting':'consulting/legal/accounting',
               'legal':'consulting/legal/accounting','accounting':'consulting/legal/accounting',
               'financial services':'finance','technology':'it','information technology':'it',
               'travel agency':'travel/events','events':'travel/events','event management':'travel/events',
               'training':'education/training','association':'associations','weddings':'wedding'}
    i = aliases.get(i,i)
    targets = {'Corporate accounts': {x.casefold() for x in TARGET_INDUSTRIES},
               'Travel agencies and groups': {'travel/events'},
               'Meetings and exhibitions': {'travel/events','education/training'},
               'Weddings': {'wedding'},'Chambers and associations': {'associations'}}
    return any(i in targets.get(t,set()) for t in types)


def _hash_id(*parts):
    digest = hashlib.sha256('|'.join(str(x) for x in parts).encode('utf-8')).hexdigest()
    return int(digest[:10], 16) % 1000000


def _name_key(text):
    return ' '.join(re.findall(r'[a-z0-9]+', str(text or '').casefold()))


def _address_of(row):
    addresses = row.get('addresses') or []
    if not addresses:
        return '', ''
    a = addresses[0]
    text = (a.get('freeform') or '').strip()
    if not text:
        parts = [a.get(k) for k in ('address_line1', 'address_line2', 'locality', 'region', 'postcode')]
        text = ', '.join(str(x).strip() for x in parts if x and str(x).strip())
    district = ', '.join(str(a.get(k)).strip() for k in ('locality', 'region') if a.get(k))
    return text, district


def _building(address, fallback='', country=''):
    text=str(address or '').strip()
    if not text: return 'Building not established'
    patterns=(r'\bmarina bay financial centre tower\s*[1-3]\b',r'\bone marina boulevard\b',r'\bmarina one (?:east|west) tower\b',r'\b(?:menara\s+[A-Za-z0-9]+(?:\s+[A-Za-z0-9]+)?|platinum sentral|q sentral|mercur? uem|mercu uem|axiata tower|the gardens (?:north|south) tower)\b',r'\b(?:two|one) (?:ifc|international finance centre)\b')
    for pattern in patterns:
        match=re.search(pattern,text,re.I)
        if match: return re.sub(r'\s+',' ',match.group())
    for part in re.split(r'[,;]',text):
        part=re.sub(r'^(?:level|floor|lvl|suite|unit)\s+\d+[A-Za-z-]*\s*','',part.strip(),flags=re.I)
        if re.match(r'^\d{4,6}\b',part) or re.search(r'\b(?:jalan|road|street|avenue|boulevard)\b',part,re.I): continue
        if premise_fields.BUILDING_WORD.search(part) and not re.fullmatch(r'(?:block|tower)\s+\w+',part,re.I): return part
    parsed=premise_fields.split_address(text,country=country)
    if parsed.building and not re.match(r'^\d{4,6}\b',parsed.building): return parsed.building
    if fallback and fallback!='Building not established' and norm_building(fallback) in norm_building(text): return fallback
    return 'Building not established'

def norm_building(v):
    return ' '.join(re.findall(r'[a-z0-9]+',str(v or '').casefold()))


def _industry(category, taxonomy, name):
    cat = (category or '').strip().casefold()
    if cat in CATEGORY_INDUSTRY:
        return CATEGORY_INDUSTRY[cat]
    blob = f"{cat} {taxonomy} {name}"
    for key, value in CATEGORY_INDUSTRY.items():
        if key in blob:
            return value
    if re.search(r'office|corporate|business|holding|management', blob):
        return ('Other', False)
    return (None, False)


def _is_corporate_candidate(row):
    category = row.get('basic_category') or ''
    taxonomy = json.dumps(row.get('taxonomy') or {}, ensure_ascii=False)
    name = row.get('name') or ''
    if exclusion_reason(category):
        return False, exclusion_reason(category)
    industry, target = _industry(category, taxonomy, name)
    if industry is None:
        if OFFICE_HINT.search(category + ' ' + taxonomy):
            return True, 'Office-like category, industry unknown'
        return True, 'Unclear industry; retain a sourced business premise for verification'
    return True, ''

TYPE_HINTS = {
    'Travel agencies and groups': re.compile(r'travel agency|travel_agency|tour operator|corporate travel|destination management', re.I),
    'Meetings and exhibitions': re.compile(r'event management|event_management|conference organiser|conference organizer|exhibition organiser|exhibition organizer|meeting planner|training provider', re.I),
    'Weddings': re.compile(r'wedding planner|wedding_planner|bridal|wedding services|wedding organiser|wedding organizer', re.I),
    'Chambers and associations': re.compile(r'chamber of commerce|chamber_of_commerce|trade association|trade_association|business association|business_association|industry association|professional association', re.I),
}


def _matching_types(row, requested_types):
    category = str(row.get('basic_category') or '')
    taxonomy = json.dumps(row.get('taxonomy') or {}, ensure_ascii=False)
    name = str(row.get('name') or '')
    blob = category + ' ' + taxonomy + ' ' + name
    matches = []
    for kind in requested_types:
        if kind == 'Corporate accounts':
            keep, _ = _is_corporate_candidate(row)
            if keep:
                matches.append(kind)
        elif kind in TYPE_HINTS and TYPE_HINTS[kind].search(blob) and not exclusion_reason(category):
            matches.append(kind)
    return matches


def rows_from_clues(clues, anchor, country, as_of, limit, customer_types=None):
    """Turn normalized recall clues into provisional internal rows, with stable IDs."""
    customer_types = customer_types or ['Corporate accounts']
    scope = limit if isinstance(limit, v3_rules.Scope) else v3_rules.Scope(0, limit)
    rows, excluded, pending, seen, used_ids = [], [], [], {}, set()
    for clue in clues:
        sid = str(clue.get('source_id') or clue.get('id') or '')
        name = (clue.get('name') or '').strip()
        if not name:
            excluded.append({'Company': 'Unknown', 'Reason': 'Recall row without a name'})
            continue
        matching_types = _matching_types(clue, customer_types)
        if not matching_types:
            excluded.append({'Premise ID': f'P{_hash_id(country,sid,name):06d}', 'Company': name, 'Reason': exclusion_reason(clue.get('basic_category')) or 'No evidence for any requested customer type', 'Collected on': clue.get('collected_on') or as_of.isoformat(), 'Evidence ID/source': clue.get('source_url') or sid})
            continue
        point = clue.get('point')
        address, district = _address_of(clue)
        if not point:
            pending.append({'Company': name, 'Operating address': address or 'Not published',
                            'Reason': 'No provider point', 'Source': sid})
            continue
        lat, lon = point[0], point[1]
        d = v3_rules.distance_m(anchor, (lat, lon))
        if d is None:
            pending.append({'Company': name, 'Operating address': address or 'Not published',
                            'Reason': 'Coordinate invalid', 'Source': sid})
            continue
        if not scope.contains(d):
            excluded.append({'Premise ID': f'P{_hash_id(country,sid,name):06d}', 'Company': name, 'Reason': f'Outside scope: {v3_rules.display_distance(d)} m', 'Collected on': clue.get('collected_on') or as_of.isoformat(), 'Evidence ID/source': clue.get('source_url') or sid})
            continue
        key = (_name_key(name), round(lat, 5), round(lon, 5))
        if key in seen:
            continue
        seen[key] = True
        industry, target = _industry(clue.get('basic_category'), json.dumps(clue.get('taxonomy') or {}), name)
        if matching_types and any(t != 'Corporate accounts' for t in matching_types):
            if not industry or industry in {'Unknown','Other'}:
                industry = ('Wedding' if 'Weddings' in matching_types else 'Education/training' if 'Meetings and exhibitions' in matching_types and re.search(r'training', str(clue.get('basic_category'))+' '+name, re.I) else 'Travel/events' if any(t in matching_types for t in ('Travel agencies and groups', 'Meetings and exhibitions')) else 'Associations')
        target = is_target_industry(industry, matching_types)
        pid = _hash_id(country, sid, name, f'{lat:.6f}', f'{lon:.6f}')
        while pid in used_ids:
            pid = (pid + 1) % 1000000
        used_ids.add(pid)
        rows.append({
            'Premise ID': f'P{pid:06d}', 'Company': name, 'Customer type(s)': '; '.join(matching_types),
            'Industry': industry or 'Unknown', 'Target industry': bool(target),
            'Distance (m)': v3_rules.display_distance(d), 'Raw distance': d,
            'Building group': _building(address, country=country),
            'Operating address': address or 'Not published', 'District': district or 'Unknown',
            'Coordinates': f'{lat:.6f}, {lon:.6f}',
            'Coordinate source': clue.get('coordinate_source') or ('Overture provider point (unverified WGS84)' if clue.get('provider') == 'Overture Maps Places' else f"{clue.get('provider') or 'Source'} point (verify precision)"),
            'Identity status': 'Unverified recall clue - verify before outreach',
            'Lead source': f"{clue.get('provider') or 'Overture Maps Places'} {clue.get('release', '')}".strip(),
            'Source ID': sid, 'Source category': clue.get('basic_category') or 'Unknown',
            'Source URL': clue.get('source_url') or '', 'Source provider': clue.get('provider') or 'Unknown',
            'Source collected on': clue.get('collected_on') or as_of.isoformat(),
            'Confidence': clue.get('confidence'), 'Check status': 'Provisional',
            'Verification': 'Needs verification',
            'Phone': 'Unknown', 'Business messaging': 'Unknown', 'Email': 'Unknown', 'Website': 'Unknown',
            'Public enquiry form': 'Unknown', 'Contact or department': 'Unknown', 'Contact source': 'Unknown',
            'Preferred contact route': 'Reception / manual verification',
            'Main business': 'Unknown', 'Other-city/overseas offices or clients': 'Unknown',
            'Demand signals': 'Unknown', 'Scale clue': 'Unknown',
            'Provisional scale clue': bool(NAME_SCALE.search(name)),
            'Scale basis': 'recall_name_clue' if NAME_SCALE.search(name) else 'unknown',
        })
    return rows, excluded, pending


def rate_rows(rows, as_of, scope=v3_rules.Scope()):
    for row in rows:
        demand, expired = v3_rules.dated_demand([], as_of, completed=False)
        row['Demand signals'] = demand
        ri = v3_rules.RatingInput(
            row['Premise ID'], row['Raw distance'], demand=demand,
            target_industry=row['Target industry'], scale='Unknown', scale_basis=row.get('Scale basis','unknown'),
            provisional_scale_clue=row.get('Provisional scale clue',False),
            public_contact_verified=False, verification='Needs verification',
            check_status='Provisional', eligible=True, distance_verified=True)
        decision = v3_rules.classify_rating(ri, scope)
        row['Rating status'] = decision.status
        if decision.rating:
            row['Grade'] = decision.rating.grade
            row['Score'] = decision.rating.score
            row['Grade reasons'] = ', '.join(decision.rating.reasons) or 'No supported scoring factor'
        else:
            row['Grade'] = 'Not graded'
            row['Score'] = 'Not graded'
            row['Grade reasons'] = decision.status
        row['Visit reason'] = 'None established' if row['Check status'] != 'Deep-checked' else ''
    return rows


def _evidence(rows, hotel, location, recall):
    out = []
    collected = datetime.now().date().isoformat()
    out.append({'Premise ID': 'Run', 'Company': hotel.get('name', ''), 'Field': 'Hotel point',
                'Evidence': f"Status {location.get('status')}; {location.get('reason') or ''}".strip(),
                'Source': location.get('evidence_url') or 'None',
                'Collected on': collected, 'Evidence class': 'public verified' if location.get('status') == 'Located' else 'public pending'})
    for row in rows:
        out.append({'Premise ID': row['Premise ID'], 'Company': row['Company'], 'Field': 'Identity and location',
                    'Evidence': f"Recall clue only; provider point; category {row.get('Source category')}; "
                                f"not verified against a registry or the company's own page.",
                    'Source': (row.get('Source URL') or f"{row.get('Source provider') or 'Source'} record {row.get('Source ID')} "
                              f"({recall.get('release') or 'release not recorded'})"),
                    'Collected on': collected, 'Evidence class': 'authorized auxiliary'})
        out.append({'Premise ID': row['Premise ID'], 'Company': row['Company'], 'Field': 'Distance',
                    'Evidence': f"Straight-line {row['Raw distance']:.1f} m from the verified hotel point "
                                f"to the provider point; displayed as {row['Distance (m)']} m.",
                    'Source': location.get('evidence_url') or 'Hotel point source',
                    'Collected on': collected, 'Evidence class': 'authorized auxiliary'})
        out.append({'Premise ID': row['Premise ID'], 'Company': row['Company'], 'Field': 'Grade and score',
                    'Evidence': f"Provisional grade {row['Grade']} with {row['Score']} points from supported "
                                f"recall facts only: {row['Grade reasons']}.",
                    'Source': 'Internal scoring record', 'Collected on': collected, 'Evidence class': 'authorized auxiliary'})
    if recall.get('attribution'):
        out.append({'Premise ID': 'Run', 'Company': hotel.get('name', ''), 'Field': 'Source attribution',
                    'Evidence': recall['attribution'], 'Source': 'https://docs.overturemaps.org/attribution/',
                    'Collected on': collected, 'Evidence class': 'authorized auxiliary'})
    return out


def write_internal(run_dir, data):
    run_dir = Path(run_dir)
    run_dir.mkdir(parents=True, exist_ok=True)
    fields = list(deliver_v3.INTERNAL_COLUMNS)
    with open(run_dir / 'prospects_internal.csv', 'w', encoding='utf-8-sig', newline='') as f:
        w = csv.DictWriter(f, fieldnames=fields, extrasaction='ignore')
        w.writeheader()
        for row in data['rows']:
            w.writerow({k: deliver_v3.clean(row.get(k)) for k in fields})
    shutil.copyfile(run_dir / 'prospects_internal.csv', run_dir / 'selected_initial.csv')
    selection_fields = ['Premise ID', 'Source ID', 'Company', 'Raw distance', 'Distance (m)', 'Selected',
                        'Selection reason', 'Source provider', 'Source URL']
    with open(run_dir / 'candidate_selection.csv', 'w', encoding='utf-8-sig', newline='') as f:
        w = csv.DictWriter(f, fieldnames=selection_fields, extrasaction='ignore')
        w.writeheader()
        for row in data.get('candidate_selection', []):
            w.writerow(row)
    queue_fields = ['Premise ID', 'Company', 'Distance (m)', 'Target industry', 'Status']
    with open(run_dir / 'deepcheck_queue.csv', 'w', encoding='utf-8-sig', newline='') as f:
        w = csv.DictWriter(f, fieldnames=queue_fields, extrasaction='ignore')
        w.writeheader()
        for row in data.get('deepcheck_queue', []):
            w.writerow(row)
    for filename, rows, fields in [
        ('excluded.csv', data.get('excluded', []), ['Premise ID', 'Company', 'Reason', 'Effective date', 'Collected on', 'Evidence ID/source']),
        ('pending.csv', data.get('pending', []), ['Company', 'Operating address', 'Reason', 'Source']),
        ('capped.csv', data.get('capped', []), ['Premise ID', 'Company', 'Raw distance', 'Distance (m)']),
    ]:
        with open(run_dir / filename, 'w', encoding='utf-8-sig', newline='') as f:
            w = csv.DictWriter(f, fieldnames=fields, extrasaction='ignore')
            w.writeheader()
            for row in rows:
                w.writerow(row)
    (run_dir / 'recall_clues.json').write_text(
        json.dumps(data.get('recall_clues', []), ensure_ascii=False, indent=1, default=str), encoding='utf-8')
    channel_path = run_dir / 'channel_attempts.csv'
    if not channel_path.exists():
        with open(channel_path, 'w', encoding='utf-8-sig', newline='') as f:
            w = csv.DictWriter(f, fieldnames=['phase', 'premise_id', 'purpose', 'provider', 'query', 'status', 'source_url',
                                               'result_count', 'pages_read', 'collected_on', 'note', 'demand_checks'])
            w.writeheader()
    manifest = {
        'schema_version': '3.3.4', 'run_id': data['run_id'], 'generated': data['generated'],
        'hotel': data['hotel'], 'location': data['location'], 'profile': data['profile'],
        'recall': data['recall'], 'counts': {
            'recall_clues': len(data.get('recall_clues', [])),
            'candidates_before_cap': data.get('candidate_count_before_cap', 0),
            'selected': len(data['rows']), 'capped': len(data.get('capped', [])),
            'excluded': len(data['excluded']), 'pending': len(data['pending']),
            'deepcheck_planned': len(data.get('deepcheck_queue', [])), 'deepcheck_completed': 0},
        'selected_initial_sha256': hashlib.sha256((run_dir / 'selected_initial.csv').read_bytes()).hexdigest(),
        'candidate_cap': data.get('candidate_cap', 200), 'deepcheck_cap': data.get('deepcheck_cap',100), 'actual_band_m': data['hotel'].get('band_upper_m'),
        'customer_types': data.get('customer_types', ['Corporate accounts']),
        'empty_reason': data.get('empty_reason'),
        'constants': data.get('constants', {}), 'limits': data.get('limits', []),
        'premises_input': data.get('premises_input'),
        'recall_plan_input': data.get('recall_plan_input'),
        'location_input': data.get('location_input'),
        'coverage_mode': data.get('coverage_mode', 'full'),
        'run_status': 'pending_deepcheck' if data.get('deepcheck_queue') else 'pending_source_validation'
    }
    request={k:manifest[k] for k in ('hotel','candidate_cap','deepcheck_cap','customer_types','coverage_mode')}
    (run_dir/'request_input.json').write_text(json.dumps(request,sort_keys=True,ensure_ascii=False),encoding='utf-8')
    manifest['request_input_sha256']=hashlib.sha256((run_dir/'request_input.json').read_bytes()).hexdigest()
    manifest['deepcheck_queue_sha256']=hashlib.sha256((run_dir/'deepcheck_queue.csv').read_bytes()).hexdigest()
    (run_dir / 'run_manifest.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=1, default=str), encoding='utf-8')


def _ensure_overture_path():
    candidates = []
    for fn in ('get_path',):
        try:
            p = sysconfig.get_path('scripts')
            if p:
                candidates.append(p)
        except Exception:
            pass
    try:
        candidates.append(str(Path(site.getuserbase()) / 'Scripts'))
    except Exception:
        pass
    candidates.append(str(Path(os.environ.get('APPDATA', '')) / 'Python' / f'Python{sys.version_info.major}{sys.version_info.minor}' / 'Scripts'))
    for p in candidates:
        if p and Path(p).is_dir() and p not in os.environ.get('PATH', ''):
            os.environ['PATH'] = p + os.pathsep + os.environ.get('PATH', '')
    return shutil.which('overturemaps')


OVERTURE_NOTICE = (
    'Overture Maps Places attribution (docs.overturemaps.org/attribution, accessed 2026-12-13): '
    'Data from Meta, Microsoft, PinMeTo, Krick, RenderSEO, DAC, BrightQuery, Birdeye, Uberall and '
    'OpenTravel Alliance under CDLA Permissive 2.0; Data from Foursquare, Copyright 2024 Foursquare Labs, '
    'Inc., All rights reserved, under Apache 2.0, transformed to the Overture schema (changed 2026-03-18, '
    'NOTICE.txt); Data from AllThePlaces under CC0 1.0. Overture Maps Foundation, overturemaps.org.'
)


def run_overture(anchor, limit, run_dir, country):
    """Call the optional adapter in a fresh folder. Partial/blocked is not zero."""
    import open_places
    out = Path(run_dir) / 'recall'
    if out.exists():
        raise SystemExit('Recall folder already exists; resume is not implemented for the acceptance run')
    exe = _ensure_overture_path()
    if not exe:
        return None, {'channel': 'Overture Maps Places (not installed)', 'status': 'Skipped: CLI not installed'}
    args = SimpleNamespace(lat=anchor[0], lon=anchor[1], lower_m=0, upper_m=limit, lower_exclusive=False,
                           query_cap=80, remaining_queries=100, country=country, no_stac=False,
                           resume=False, retry_incomplete=False, output_dir=str(out), fixture=None)
    try:
        code = open_places.run(args)
    except Exception as e:
        return None, {'channel': 'Overture Maps Places', 'status': f'Failed: {type(e).__name__}: {e}'}
    clues_path = out / 'recall_clues.json'
    clues = json.loads(clues_path.read_text(encoding='utf-8')) if clues_path.is_file() else []
    for clue in clues:
        clue.setdefault('source_url', clue.get('attribution_url') or 'https://docs.overturemaps.org/attribution/')
        clue.setdefault('coordinate_source', 'Overture Maps Places provider point (unverified)')
    manifest = json.loads((out / 'manifest.json').read_text(encoding='utf-8')) if (out / 'manifest.json').is_file() else {}
    meta = {'channel': 'Overture Maps Places', 'status': 'Completed' if code == 0 else 'Partial/blocked',
            'release': manifest.get('release'), 'unique_candidate_count': manifest.get('unique_candidate_count'),
            'conflict_count': manifest.get('conflict_count'), 'coverage': manifest.get('coverage'),
            'attribution': OVERTURE_NOTICE}
    return clues, meta


def load_premises_csv(path):
    rows = []
    path = Path(path)
    with path.open(encoding='utf-8-sig', newline='') as f:
        reader = csv.DictReader(f)
        required = {'name', 'address', 'category', 'source_url', 'provider', 'collected_on'}
        missing = required - set(reader.fieldnames or [])
        if missing:
            raise ValueError('premises CSV missing columns: ' + ', '.join(sorted(missing)))
        for line_no, r in enumerate(reader, 2):
            name = str(r.get('name') or r.get('company') or '').strip()
            provider = str(r.get('provider') or '').strip()
            source_url = str(r.get('source_url') or '').strip()
            collected_on = str(r.get('collected_on') or '').strip()
            if not name or not provider:
                raise ValueError(f'premises CSV row {line_no} needs name and provider')
            parsed = urlparse(source_url)
            if parsed.scheme not in {'http', 'https'} or not parsed.netloc or '.' not in parsed.netloc:
                raise ValueError(f'premises CSV row {line_no} needs an actual http(s) source_url')
            try:
                date.fromisoformat(collected_on[:10])
            except Exception:
                raise ValueError(f'premises CSV row {line_no} collected_on must be YYYY-MM-DD')
            try:
                lat, lon = float(r.get('lat')), float(r.get('lon'))
                if not (math.isfinite(lat) and math.isfinite(lon) and -90 <= lat <= 90 and -180 <= lon <= 180):
                    lat = lon = None
            except (TypeError, ValueError):
                lat = lon = None
            address = str(r.get('address') or '').strip()
            source_id = str(r.get('source_id') or r.get('id') or '').strip()
            if not source_id:
                seed = '|'.join((provider, source_url, name, address))
                source_id = 'csv-' + hashlib.sha256(seed.encode('utf-8')).hexdigest()[:20]
            rows.append({'source_id': source_id, 'name': name,
                         'point': [lat, lon] if lat is not None and lon is not None else None,
                         'addresses': [{'freeform': address}],
                         'basic_category': r.get('category', ''), 'taxonomy': {},
                         'release': 'supplied CSV', 'source_url': source_url,
                         'provider': provider, 'coordinate_source': str(r.get('coordinate_source') or provider),
                         'collected_on': collected_on[:10]})
    return rows


def run(hotel, country='', city='', official_url=None, root=None, band='1 km', cap=200,
        recall='csv', premises=None, as_of=None, customer_type='Corporate accounts',
        recall_plan=None, location_evidence=None, pilot=False, whole_range=False, deepcheck_cap=100):
    if type(deepcheck_cap) is not int or not 1 <= deepcheck_cap <= 100:
        raise SystemExit('Deep-check cap must be an integer from 1 to 100')
    planned = None
    if recall_plan:
        with Path(recall_plan).open(encoding='utf-8-sig', newline='') as f:
            planned = list(csv.DictReader(f))
        keys = [(r.get('purpose'), str(r.get('provider') or '').casefold(), str(r.get('query') or '').casefold()) for r in planned]
        if not planned or len(planned) > 100 or len(set(keys)) != len(keys) or any(
            r.get('purpose') not in {'discovery','premises','registry'} or not all(r.get(k) for k in ('provider','query','rationale'))
            or r.get('required') not in {'Yes','No'} for r in planned):
            raise SystemExit('Invalid pre-recall plan CSV')
    customer_types = [customer_type] if isinstance(customer_type, str) else list(customer_type or ['Corporate accounts'])
    customer_types = list(dict.fromkeys(customer_types))
    if not customer_types or any(t not in v3_rules.TYPES for t in customer_types):
        raise SystemExit('Select one or more supported customer types')
    if type(cap) is not int or cap < 1 or cap > 200:
        raise SystemExit('Candidate cap must be an integer from 1 to 200')
    as_of = as_of or date.today()
    requested = parse_scope(band)
    scope, remainder = v3_rules.plan_scope(requested, whole_range)
    limit = scope.upper_m
    label = band_label(scope.lower_m, scope.upper_m, scope.lower_inclusive)
    day = as_of.strftime('%Y%m%d')
    root = Path(root or Path(__file__).resolve().parents[1] / '_data')
    if location_evidence:
        try:
            location = locate_mod.from_evidence(hotel, country, json.loads(Path(location_evidence).read_text(encoding='utf-8'))).as_dict()
        except (ValueError, KeyError, TypeError, OSError) as exc:
            raise SystemExit(f'Invalid AI property evidence: {exc}')
    else:
        location = locate_mod.locate(hotel, country or '', official_url, city).as_dict()
    country_code = (country or location.get('country') or '').strip().upper()
    profile = country_profiles.channel_plan(country_code)
    if not country_code:
        profile['country'] = ''
        profile['country_name'] = 'Unresolved jurisdiction'
        profile['configured'] = False
        profile['gaps'] = ['Hotel country could not be resolved from the hotel name/property evidence. Do not guess; ask one minimal disambiguation question.']
    run_id = f"{re.sub(r'[^A-Za-z0-9]+', '-', hotel).strip('-')}-{day}-{datetime.now().strftime('%H%M%S')}"
    run_dir = v3_rules.make_run_directory(root, f"{re.sub(r'[^A-Za-z0-9 _-]', '', hotel)[:60].strip() or 'Hotel'}_{day}")
    def copy_input(path, name):
        dest = run_dir / name
        shutil.copy2(path, dest)
        return {'file': name, 'sha256': hashlib.sha256(dest.read_bytes()).hexdigest()}
    plan_input = copy_input(recall_plan, 'recall_plan_input.csv') if recall_plan else None
    if plan_input:
        shutil.copy2(run_dir / 'recall_plan_input.csv', run_dir / 'recall_plan.csv')
    location_input = copy_input(location_evidence, 'location_input.json') if location_evidence else None
    premises_input = None
    if recall == 'csv' and premises:
        source_path = Path(premises).resolve()
        if not source_path.is_file():
            raise SystemExit(f'Premises CSV not found: {source_path}')
        copied_path = run_dir / 'premises_input.csv'
        if source_path != copied_path.resolve():
            shutil.copy2(source_path, copied_path)
        premises_input = {'file': copied_path.name, 'sha256': hashlib.sha256(copied_path.read_bytes()).hexdigest()}
    data = {'run_id': run_id, 'generated': datetime.now().isoformat(timespec='seconds'),
            'hotel': {'name': hotel, 'country': country_code, 'city': city, 'address': location.get('address') or '',
                      'website': location.get('website') or '', 'band_label': label, 'band_lower_m': scope.lower_m,
                      'band_lower_inclusive': scope.lower_inclusive, 'band_upper_m': limit,
                      'requested_scope': asdict(requested), 'unsearched_remainder': asdict(remainder) if remainder else None, 'customer_types': customer_types},
            'profile': profile, 'location': location, 'customer_type': 'All_requested_types' if len(customer_types) > 1 else customer_types[0],
            'customer_types': customer_types,
            'rows': [], 'excluded': [], 'pending': [], 'capped': [], 'candidate_selection': [],
            'deepcheck_queue': [], 'evidence': [], 'recall_clues': [],
            'candidate_count_before_cap': 0, 'candidate_cap': cap, 'deepcheck_cap': deepcheck_cap,
            'limits': [], 'notes': {}, 'premises_input': premises_input,
            'recall_plan_input': plan_input, 'location_input': location_input,
            'coverage_mode': 'limited_pilot' if pilot else 'full'}
    if pilot:
        data['limits'].append('LIMITED PILOT: selected companies only; not full market or radius coverage. Acceptance cannot be COMPLETE.')

    if location.get('status') != 'Located':
        data['empty_reason'] = (f"Hotel point could not be verified: {location.get('reason')}. "
                                "No distance screening, recall or grading was performed.")
        data['limits'].append('No verified hotel point: formal list empty, no grades or distances.')
        data['recall'] = {'channel': 'Not used', 'status': 'Skipped: no verified hotel point'}
    elif not country_code:
        data['empty_reason'] = 'Hotel country is unresolved. No country-specific source profile or prospect recall was run.'
        data['limits'].append('Country unresolved: ask one minimal clarification before recall.')
        data['recall'] = {'channel': 'Not used', 'status': 'Skipped: country unresolved'}
    else:
        anchor = (location['lat'], location['lon'])
        if recall == 'csv':
            if not premises:
                raise SystemExit('--premises is required with --recall csv; prepare a source-attributed premises CSV first')
            clues = load_premises_csv(premises)
            data['recall'] = {'channel': 'Source-attributed premises CSV', 'status': 'Loaded',
                              'release': 'supplied', 'input': str(premises)}
        elif recall == 'overture':
            clues, meta = run_overture(anchor, limit, run_dir, country_code)
            data['recall'] = meta
            if clues is None:
                data['limits'].append('Optional Overture recall unavailable; this is a channel failure, not a zero result.')
                clues = []
        elif recall == 'none':
            clues = []
            data['recall'] = {'channel': 'None', 'status': 'Not requested'}
        else:
            raise SystemExit('Unsupported recall mode')
        data['recall_clues'] = clues
        rows, excluded, pending = rows_from_clues(clues, anchor, country_code, as_of, scope, customer_types)
        data['candidate_count_before_cap'] = len(rows)
        # B1: apply the cap only after normalization, deduplication, exclusions and exact-distance filtering;
        # nearest premises are retained first. The later grade sort must never decide which rows survive the cap.
        rows.sort(key=lambda r: (r['Raw distance'], r['Premise ID']))
        selected, capped = rows[:cap], rows[cap:]
        data['capped'] = [{'Premise ID': r['Premise ID'], 'Company': r['Company'],
                           'Raw distance': r['Raw distance'], 'Distance (m)': r['Distance (m)']}
                          for r in capped]
        rate_rows(selected, as_of, scope)
        picks = []
        if selected:
            inputs = [v3_rules.RatingInput(r['Premise ID'], r['Raw distance'], demand=r['Demand signals'],
                                           target_industry=r['Target industry'], scale='Unknown', scale_basis=r['Scale basis'], provisional_scale_clue=r['Provisional scale clue'],
                                           public_contact_verified=False, verification='Needs verification',
                                           check_status='Provisional', eligible=True, distance_verified=True)
                      for r in selected]
            picks = v3_rules.pick_deepchecks(inputs, scope, ordinary_cap=min(len(selected), deepcheck_cap))
        elif not rows:
            data['empty_reason'] = ('No eligible corporate prospect in the requested band from the supplied recall sources. '
                                    'This is not a census and not a claim that no companies exist.')
        pick_set = set(picks)
        data['deepcheck_queue'] = [{'Premise ID': r['Premise ID'], 'Company': r['Company'],
                                    'Distance (m)': r['Distance (m)'], 'Target industry': r['Target industry'],
                                    'Status': 'Pending'} for pid in picks for r in selected if r['Premise ID']==pid]
        data['candidate_selection'] = [
            {'Premise ID': r['Premise ID'], 'Source ID': r.get('Source ID', ''), 'Company': r['Company'], 'Raw distance': r['Raw distance'],
             'Distance (m)': r['Distance (m)'], 'Selected': 'Yes' if r in selected else 'No',
             'Selection reason': 'Nearest-first candidate cap' if r in selected else 'Beyond candidate cap',
             'Source provider': r.get('Source provider'), 'Source URL': r.get('Source URL')}
            for r in rows]
        selected.sort(key=lambda r: ({'A': 0, 'B': 1, 'C': 2}.get(r.get('Grade'), 9),
                                     -int(r.get('Score') or 0), r['Raw distance'], r['Premise ID']))
        data['rows'], data['excluded'], data['pending'] = selected, excluded, pending
        data['evidence'] = _evidence(selected, data['hotel'], location, data['recall'])
        data['notes']['Candidate cap'] = f"{len(selected)} retained from {len(rows)} eligible candidates; {len(capped)} withheld; nearest-first by raw distance"
        data['notes']['Deep-check plan'] = f'{len(picks)} selected; 0 completed at recall stage'
        data['limits'] += [
            'Country source profiles are discovery plans only; each source actually used must be logged in channel_attempts.csv.',
            'Every recall clue remains unverified until the selected premise is deep-checked. Do not contact an unverified lead.',
            'No final Excel/Word is generated by v3run. Run deep-check, write back evidence, finalize, then validate this run.',
        ]
        if capped:
            data['limits'].append('Candidate cap reached; nearest candidates retained. Capped rows are not geographic coverage.')
    data['limits'].append('No paid service, new account or API key was used by this script. The executing AI must follow the source permissions recorded for each channel.')

    data['limits'] = ['Actual scope: '+label+'; filtering uses raw distance.'] + data.get('limits', [])
    if remainder:
        data['limits'].append('Requested '+band_label(requested.lower_m,requested.upper_m,requested.lower_inclusive)+'; later round: '+band_label(remainder.lower_m,remainder.upper_m,remainder.lower_inclusive))
    write_internal(run_dir, data)
    return data, {'run_dir': str(run_dir), 'queue': str(run_dir / 'deepcheck_queue.csv'),
                  'manifest': str(run_dir / 'run_manifest.json'), 'rows': len(data['rows']),
                  'capped': len(data.get('capped', [])), 'excluded': len(data['excluded']),
                  'pending': len(data['pending']), 'location': location, 'recall': data['recall']}


