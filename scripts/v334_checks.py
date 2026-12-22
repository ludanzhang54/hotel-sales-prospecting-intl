"""Pure evidence, scope and coverage controls for the v3.3.4 workflow.

These checks reconcile recorded facts. They do not certify source authenticity;
that remains a separate investigator/reviewer responsibility.
"""
import re, json, hashlib
from pathlib import Path
from urllib.parse import urlparse
import v3_rules

DEMAND_CHECKS = {
    'Corporate accounts': {'cross_region', 'new_branch', 'relocation', 'new_opening', 'tender', 'meeting_training'},
    'Travel agencies and groups': {'new_store', 'new_route', 'tourism_exhibition'},
    'Meetings and exhibitions': {'local_event_organised', 'tender'},
    'Weddings': {'wedding_exhibition', 'new_store'},
    'Chambers and associations': {'association_transition', 'association_event', 'new_committee'},
}
ALL_CHECKS = set.union(*DEMAND_CHECKS.values())
PLACEHOLDER = re.compile(r'^(?:unknown|none|not (?:found|available|published|listed|disclosed|established|checked|deep.checked|applicable|verified)|no (?:signal|public|verified|evidence|result)|n/a|needs verification|single source|pending|unconfirmed|reception / manual verification|sales to verify)(?:\b|$)', re.I)

def norm(v):
    return ' '.join(str(v or '').casefold().split())

def supported(v):
    return bool(norm(v)) and not PLACEHOLDER.match(norm(v))

def valid_url(v):
    u=urlparse(str(v or ''))
    return u.scheme in {'http','https'} and bool(u.hostname) and '.' in u.hostname

def matching_value(field, value, evidence):
    """Check asserted structured value against its source record, not only field presence."""
    if not supported(value) or not supported(evidence.get('value')) or not valid_url(evidence.get('source_url')):
        return False
    raw=str(evidence['value']); val=str(value)
    if field=='scale':
        label=re.match(r'^(large|medium|small|unknown)\b', raw.strip(), re.I)
        if label and norm(label[1])!=norm(val): return False
        return bool((label and norm(label[1])==norm(val)) or norm(evidence.get('normalized_value'))==norm(val))
    if field=='phone':
        digits=re.sub(r'\D','',val)
        return len(digits)>=5 and digits in re.sub(r'\D','',raw)
    if field=='email':
        return norm(val) in {norm(x) for x in re.findall(r'[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}',raw)} and not re.match(r'^(?:careers|jobs|privacy|noreply|no-reply|investorrelations|ir)@',val,re.I)
    if field=='public_enquiry_form':
        return valid_url(val) and (norm(val) in norm(raw) or norm(val)==norm(evidence.get('normalized_value')))
    # Semantic categories are investigator-normalized; a non-placeholder quotation and exact normalized class are required.
    return norm(val)==norm(raw) or norm(val)==norm(evidence.get('normalized_value'))

def contact_supported(field, value, records):
    return any(e.get('field')==field and matching_value(field,value,e) for e in records)

def contact_counts(rows, records):
    by_id={}
    for r in records: by_id[r['premise_id']]=r.get('source_records') or []
    return {field:sum(contact_supported(field.lower(),r.get(field),by_id.get(r['Premise ID'],[])) for r in rows) for field in ('Phone','Email')}

def demand_coverage(attempts, types):
    needed=set().union(*(DEMAND_CHECKS.get(t,set()) for t in types))
    checked=set(); hosts=set()
    for a in attempts:
        if a.get('purpose')!='demand' or a.get('status') not in {'Completed','No result'} or not valid_url(a.get('source_url')) or not norm(a.get('query')): continue
        flags=a.get('demand_checks') or ''
        if isinstance(flags,str): flags=flags.split(';')
        checked.update(str(x).strip() for x in flags if str(x).strip() in ALL_CHECKS)
        hosts.add(urlparse(a['source_url']).hostname.removeprefix('www.'))
    return bool(needed) and needed<=checked and len(hosts)>=2, needed-checked, len(hosts)

def positive_fact_supported(fact, records, attempts):
    """A typed source annotation links signal, date and URL to an actual demand search."""
    return any(e.get('field')=='demand_signals' and supported(e.get('value')) and e.get('signal')==fact.get('signal') and (e.get('event_date') or None)==(fact.get('date') or None) and e.get('source_url')==fact.get('source_url') for e in records) and any(a.get('purpose')=='demand' and a.get('status')=='Completed' and a.get('source_url')==fact.get('source_url') for a in attempts)

def queue_errors(run, manifest, initial, queue):
    run=Path(run); errors=[]
    request=run/'request_input.json'
    if not request.is_file(): return ['missing original run request snapshot']
    if hashlib.sha256(request.read_bytes()).hexdigest()!=manifest.get('request_input_sha256'): errors.append('original run request hash mismatch')
    original=json.loads(request.read_text())
    for k in ('hotel','candidate_cap','deepcheck_cap','customer_types','coverage_mode'):
        if original.get(k)!=manifest.get(k): errors.append('original request changed: '+k)
    if hashlib.sha256((run/'deepcheck_queue.csv').read_bytes()).hexdigest()!=manifest.get('deepcheck_queue_sha256'): errors.append('deep-check queue hash mismatch')
    try:
        scope=v3_rules.Scope(float(original['hotel']['band_lower_m']),float(original['hotel']['band_upper_m']),original['hotel']['band_lower_inclusive'])
        inputs=[v3_rules.RatingInput(r['Premise ID'],float(r['Raw distance']),demand='Unknown',target_industry=norm(r['Target industry'])=='true',scale='Unknown',scale_basis='recall_name_clue' if norm(r['Provisional scale clue'])=='true' else 'unknown',provisional_scale_clue=norm(r['Provisional scale clue'])=='true',verification='Needs verification') for r in initial]
        expected=v3_rules.pick_deepchecks(inputs,scope,ordinary_cap=int(original['deepcheck_cap']))
        if expected!=[r['Premise ID'] for r in queue]: errors.append('deep-check queue does not match original requested top-score/distance selection')
    except Exception as e: errors.append('cannot reconstruct original queue: '+str(e))
    return errors

def scope_coverage(run, manifest, attempts):
    """Required disclosure, not a census or measured market coverage."""
    path=Path(run)/'recall_coverage.json'
    if not path.is_file(): return 'Scope record missing; not a complete discovery plan.', ['recall coverage and stop reason not recorded']
    try: c=json.loads(path.read_text())
    except Exception: return 'Invalid scope record.', ['invalid recall coverage record']
    errors=[]
    for key in ('searched_areas','keywords','unsearched_areas'):
        if not isinstance(c.get(key),list) or not c[key] or any(not isinstance(x,str) or not x.strip() for x in c[key]): errors.append('missing coverage '+key)
    if not isinstance(c.get('stop_reason'),str) or not c['stop_reason'].strip(): errors.append('missing recall stop reason')
    if not any(a.get('phase')=='recall' and a.get('status') in {'Completed','No result'} for a in attempts): errors.append('no actual recall source operation')
    if errors: return 'Scope record incomplete; not a complete discovery plan.',errors
    def preview(values, maximum=100):
        text='; '.join(values).strip().rstrip('.')
        if len(text)<=maximum: return text
        # Keep complete words; an exceptionally long first token stays in Evidence only.
        prefix=text[:maximum]
        if not text[maximum].isspace() and not prefix[-1].isspace():
            prefix=prefix.rsplit(None,1)[0] if any(ch.isspace() for ch in prefix) else ''
        prefix=prefix.rstrip(' ;,.')
        return (prefix+'… ' if prefix else '')+'(details in Evidence)'
    text=f"Searched areas ({len(c['searched_areas'])}): {preview(c['searched_areas'])}. Keywords: {preview(c['keywords'])}. Recall clues: {manifest['counts']['recall_clues']}. Not searched / limitations: {preview(c['unsearched_areas'], 140)}. Stop: {preview([c['stop_reason']], 120)}. This list is not a census of all businesses in the band."
    return text,[]


# v3.3.5 presentation and conservative manual-review controls.
def unknown_demand_checks(attempt):
    flags=attempt.get('demand_checks') or []
    if isinstance(flags,str): flags=flags.split(';')
    return sorted({str(x).strip() for x in flags if str(x).strip()}-ALL_CHECKS)

# A local office caution is not a confirmed closure or a reason to change score.
# Only visit/identity/address caution text is checked; positive demand news alone does not trigger a hold.
LOCAL_CAUTION = re.compile(r"\b(?:clos(?:ure|ing|ed)|relocat(?:e[ds]?|ion|ing)|vacat(?:e[ds]?|ing|ion)|moving|moved)\b", re.I)
LOCAL_CONTEXT = re.compile(r"\b(?:office|premises?|site|branch|location|address|building|tenant)\b",re.I)
def local_visit_caution(result):
    texts=[result.get('visit_reason',''),result.get('identity_status',''),result.get('verification','')]
    texts += [e.get('value','') for e in result.get('source_records') or [] if e.get('field') in {'visit_reason','identity_status','operating_address','verification'}]
    return any(LOCAL_CAUTION.search(str(t)) and LOCAL_CONTEXT.search(str(t)) for t in texts)

AUTO_HOLD='Possible local closure or relocation; verify current premises before visiting'

def demand_detail(initial, results, attempts):
    by_id={r['Premise ID']:r for r in initial}
    details=[]
    for r in results:
        if r.get('exclusion'): continue
        pid=r['premise_id']; types=str(by_id.get(pid,{}).get('Customer type(s)') or '').split('; ')
        pa=[a for a in attempts if a.get('phase')=='deepcheck' and a.get('premise_id')==pid]
        covered, missing, hosts=demand_coverage(pa,types)
        if not covered:
            details.append({'Premise ID':pid,'Company':r['company'],'Field':'Demand investigation coverage','Evidence':'Incomplete; absence of demand not established. Unchecked classes: '+(', '.join(sorted(missing)) or 'None')+f'; source hosts: {hosts} (minimum 2).','Source':'Current-run demand search records','Collected on':r['collected_on'],'Evidence class':'Investigation limitation'})
        if local_visit_caution(r) and not r.get('visit_hold'):
            details.append({'Premise ID':pid,'Company':r['company'],'Field':'Visit caution','Evidence':AUTO_HOLD,'Source':'See recorded identity/address/visit-reason evidence','Collected on':r['collected_on'],'Evidence class':'Manual verification required'})
    return details

def scope_evidence(run, manifest):
    try: c=json.loads((Path(run)/'recall_coverage.json').read_text())
    except (OSError,ValueError): return []
    if not isinstance(c,dict): return []
    rows=[]
    for key in ('searched_areas','keywords','unsearched_areas','stop_reason'):
        values=c.get(key,[])
        if isinstance(values,str): values=[values]
        if not isinstance(values,list): continue
        for value in values:
            if isinstance(value,str) and value.strip():
                rows.append({'Premise ID':'Run scope','Company':manifest['hotel']['name'],'Field':key.replace('_',' ').capitalize(),'Evidence':value,'Source':'Recorded discovery scope','Collected on':str(manifest.get('generated',''))[:10] or 'Unknown','Evidence class':'Search coverage'})
    return rows

def sales_limits(manifest, queue, results, details, post):
    # Only explicit business-facing limitations, never arbitrary internal manifest instructions.
    out=[]
    if manifest.get('coverage_mode')=='limited_pilot': out.append('PARTIAL - LIMITED PILOT: selected companies only; not full discovery coverage.')
    if manifest.get('location',{}).get('status')!='Located': out.append('Hotel location unverified; no distance-based shortlist can be complete.')
    if manifest.get('counts',{}).get('capped'): out.append('Candidate cap reached; nearest eligible prospects retained.')
    if manifest.get('hotel',{}).get('unsearched_remainder'): out.append('Only this search band was investigated; the remaining requested band is not covered.')
    complete=sum(r.get('status')=='Completed' for r in results)
    if complete<len(queue): out.append(f'{complete} of {len(queue)} planned company checks completed; remaining leads are provisional.')
    missing=sum(d['Field']=='Demand investigation coverage' for d in details)
    investigated=sum(not r.get('exclusion') for r in results)
    if missing: out.append(f'Demand research incomplete for {missing} of {investigated} investigated prospects; absence of demand is not established. See Evidence for company-level details.')
    holds=sum(d['Field']=='Visit caution' for d in details)
    if holds: out.append(f'{holds} prospect(s) need local closure or relocation verification before a visit. See the shortlist and Evidence.')
    if any(str(x.get('Reason')).startswith('Withheld:') for x in post): out.append('Corrected location unresolved; affected prospects are withheld from the shortlist.')
    out.append('Distances are straight-line estimates; verify location and public contact details before visiting. No companies were contacted.')
    return out
