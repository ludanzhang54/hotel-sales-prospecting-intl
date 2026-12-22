"""Optional no-key Overture Places recall adapter, with bounded requests and offline input.

This is a discovery-stage adapter, not an identity, contact, rating or delivery engine.
Install the official overturemaps CLI in a local venv separately. No automatic installation.
Provider fields are unverified recall clues. No raw contact or social fields are exported.
Run in a dedicated new directory. Do not feed results directly to the formal list.
"""
from __future__ import annotations
import argparse
from dataclasses import dataclass, asdict
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import time
import urllib.request
from urllib.parse import urlsplit, urlunsplit
from v3_rules import R, Scope, distance_m

CATALOG = 'https://stac.overturemaps.org/catalog.json'
ATTRIBUTION = 'https://docs.overturemaps.org/attribution/'
RELEASE_PATTERN = re.compile(r'\d{4}-\d{2}-\d{2}\.\d+')
MAX_BYTES = 64 * 1024 * 1024  # per response file, not a hard internet bandwidth limit
MAX_TILE_M = 20_000
MAX_PLAN = 10_000
MAX_TIMEOUT = 180

@dataclass(frozen=True)
class Box:
    west: float
    south: float
    east: float
    north: float
    def text(self):
        return ','.join(format(x, '.15g') for x in (self.west,self.south,self.east,self.north))


def bounding_boxes(hotel, radius):
    """Conservative WGS84 lon/lat bounding rectangles for spherical radius; split date line."""
    if distance_m(hotel, hotel) is None or not math.isfinite(radius) or not 0 <= radius <= math.pi*R:
        raise ValueError('invalid anchor/radius')
    lat,lon=hotel
    delta=radius/R
    p=math.radians(lat)
    south=max(-90,lat-math.degrees(delta)-1e-10)
    north=min(90,lat+math.degrees(delta)+1e-10)
    if south<=-90 or north>=90 or delta>=math.pi/2:
        return [Box(-180,south,180,north)]
    span=math.degrees(math.asin(min(1, math.sin(delta)/math.cos(p))))+1e-10
    w,e=lon-span,lon+span
    if w < -180:
        return [Box(w+360,south,180,north),Box(-180,south,e,north)]
    if e > 180:
        return [Box(w,south,180,north),Box(-180,south,e-360,north)]
    return [Box(w,south,e,north)]


def plan_boxes(hotel, scope):
    """Small scopes use one box except date line. Larger scopes tile and prune conservatively.
    A rectangle is not a distance filter; every row is filtered again against the actual band.
    """
    out=[]
    for b in bounding_boxes(hotel, scope.upper_m):
        # Maximum cosine over the rectangle bounds its parallel width. Avoid polar oversplitting.
        nearest_equator = 0 if b.south <= 0 <= b.north else min(abs(b.south), abs(b.north))
        height = R*math.radians(b.north-b.south)
        width = R*math.radians(b.east-b.west)*math.cos(math.radians(nearest_equator))
        ny=max(1, math.ceil(height/MAX_TILE_M)); nx=max(1, math.ceil(width/MAX_TILE_M))
        if nx*ny+len(out)>MAX_PLAN:
            raise ValueError('scope too large for bounded free recall plan; record not attempted')
        for iy in range(ny):
            for ix in range(nx):
                t=Box(b.west+(b.east-b.west)*ix/nx,b.south+(b.north-b.south)*iy/ny,
                      b.west+(b.east-b.west)*(ix+1)/nx,b.south+(b.north-b.south)*(iy+1)/ny)
                center=((t.south+t.north)/2,(t.west+t.east)/2)
                d=distance_m(hotel,center)
                # Path-length upper bound (meridian plus parallel) for every point in tile.
                eq=0 if t.south<=0<=t.north else min(abs(t.south),abs(t.north))
                reach=R*(math.radians(t.north-t.south)/2 + math.radians(t.east-t.west)/2*math.cos(math.radians(eq)))+0.001
                if d-reach>scope.upper_m or d+reach<scope.lower_m:
                    continue
                out.append(t)
    return sorted(out,key=lambda b:(distance_m(hotel,((b.south+b.north)/2,(b.west+b.east)/2)),b.west,b.south))


def structured_address(a):
    """Never guess a postcode from the street, floor or unit. HK/MO have no postcode field."""
    if not isinstance(a,dict): return None
    def clean(key):
        v=a.get(key)
        return v.strip() if isinstance(v,str) and v.strip() else None
    country=clean('country'); country=country.upper() if country else None
    postcode=clean('postcode')
    if country in {'HK','MO'}: postcode=None
    if country=='SG' and postcode and not re.fullmatch(r'\d{6}',postcode): postcode=None
    if country=='JP' and postcode and not re.fullmatch(r'\d{3}-?\d{4}',postcode): postcode=None
    return {'freeform':clean('freeform'),'locality':clean('locality'),'region':clean('region'),'country':country,'postcode':postcode}


def as_struct(value, kind):
    if isinstance(value,str):
        try: value=json.loads(value)
        except (ValueError,TypeError): return None
    return value if isinstance(value,kind) else None


def website_clues(value):
    """Keep only clean HTTP(S) site URL clues, never contact/social or URL secrets."""
    out=[]
    for item in as_struct(value,list) or []:
        if not isinstance(item,str) or len(item)>2048: continue
        try:
            u=urlsplit(item.strip())
            if u.scheme not in {'http','https'} or not u.hostname or u.username or u.password: continue
            # Preserve only a URL with no query/fragment; never retain credential-like tokens.
            if u.query or u.fragment or any(x.isspace() for x in item) or any(ord(x)<32 for x in item): continue
            if '@' in u.path or re.search(r'(?i)(token|api[_-]?key|password|secret|session)[=/]',u.path): continue
            clean=urlunsplit((u.scheme,u.netloc,u.path,'',''))
        except ValueError: continue
        if clean not in out: out.append(clean)
    return out


def normalize_feature(feature, hotel, scope, release, expected_country=None):
    if not isinstance(feature,dict) or feature.get('type')!='Feature': return 'invalid',None
    p=feature.get('properties'); g=feature.get('geometry')
    if not isinstance(p,dict) or not isinstance(g,dict) or g.get('type')!='Point': return 'invalid',None
    coords=g.get('coordinates'); name=(as_struct(p.get('names'),dict) or {}).get('primary')
    sid=p.get('id') or feature.get('id')
    if not isinstance(sid,str) or not sid.strip() or not isinstance(name,str) or not name.strip(): return 'invalid',None
    if not isinstance(coords,(list,tuple)) or len(coords)<2: return 'invalid',None
    point=(coords[1],coords[0]); d=distance_m(hotel,point)
    if d is None: return 'invalid',None
    if not scope.contains(d): return 'outside',None
    taxonomy=as_struct(p.get('taxonomy'),dict) or {}
    names=as_struct(p.get('names'),dict) or {}
    addresses=[structured_address(x) for x in (as_struct(p.get('addresses'),list) or [])]
    addresses=[x for x in addresses if x and any(x.values())]
    country_conflict=bool(expected_country and any(x.get('country') and x['country'] != expected_country for x in addresses))
    sources=[]
    for s in as_struct(p.get('sources'),list) or []:
        if isinstance(s,dict):
            # Keep source provenance only. Contacts and source URLs are not evidence of lawful outreach.
            sources.append({k:s.get(k) for k in ('dataset','record_id','license','update_time','property') if isinstance(s.get(k),(str,int,float))})
    confidence=p.get('confidence')
    if type(confidence) not in (int,float) or not math.isfinite(confidence) or not 0<=confidence<=1: confidence=None
    result={'provider':'Overture Maps Places','source_id':sid,'release':release,'name':name.strip(),
            'names':names,'point':list(point),'distance_m':d,'addresses':addresses,
            'basic_category':p.get('basic_category'),'taxonomy':taxonomy,'legacy_categories':as_struct(p.get('categories'),dict),
            'website_clues':website_clues(p.get('websites')), 'address_country_conflict':country_conflict,
            'confidence':confidence,'operating_status':p.get('operating_status'),'sources':sources,
            'attribution_url':ATTRIBUTION,'identity_status':'Unverified recall clue',
            'coordinate_status':'Unverified provider point','business_contact_status':'Not verified'}
    if country_conflict:
        result['identity_status']='Withheld: country/address conflict'
        return 'country_conflict',result
    return 'candidate',result


def read_feature_collection(path, hotel, scope, release, expected_country=None):
    path=Path(path)
    if path.stat().st_size>MAX_BYTES: raise ValueError('response exceeded file limit')
    obj=json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(obj,dict) or obj.get('type')!='FeatureCollection' or not isinstance(obj.get('features'),list):
        raise ValueError('unexpected GeoJSON schema')
    counts={'raw':len(obj['features']),'invalid':0,'outside':0,'candidate':0,'country_conflict':0}
    rows=[]
    for feature in obj['features']:
        state,row=normalize_feature(feature,hotel,scope,release,expected_country)
        counts[state]+=1
        if row: rows.append(row)
    if counts['raw'] and counts['invalid']==counts['raw']:
        raise ValueError('all records failed schema validation; not a zero result')
    return counts,rows


def catalog_release():
    # A public catalog read, no credentials or paid compute. The CLI uses this latest catalog.
    req=urllib.request.Request(CATALOG,headers={'User-Agent':'H06-open-places/3.2'})
    with urllib.request.urlopen(req,timeout=12) as r:
        data=r.read(2*1024*1024+1)
    if len(data)>2*1024*1024: raise ValueError('unexpected catalog size')
    release=json.loads(data).get('latest')
    if not isinstance(release,str) or not RELEASE_PATTERN.fullmatch(release): raise ValueError('unknown catalog release')
    return release


def fetch_box(executable, box, dest, timeout=MAX_TIMEOUT, *, release, no_stac=False):
    if not RELEASE_PATTERN.fullmatch(release): raise ValueError('invalid release')
    cmd=[executable,'download','--bbox='+box.text(),'-f','geojson','--type=place','--release',release,'-o',str(dest)]
    if no_stac: cmd.append('--no-stac')
    # Do not invoke a shell, retry automatically, or send any API credentials.
    with tempfile.TemporaryFile() as err:
        env={k:v for k,v in os.environ.items() if not k.upper().startswith(("AWS_", "AZURE_STORAGE_"))}
        env.update({"AWS_NO_SIGN_REQUEST":"YES","AWS_EC2_METADATA_DISABLED":"true"})
        proc=subprocess.Popen(cmd,stdout=subprocess.DEVNULL,stderr=err,env=env)
        started=time.monotonic()
        try:
            while proc.poll() is None:
                if time.monotonic()-started>timeout:
                    raise TimeoutError('Overture download timeout')
                if dest.exists() and dest.stat().st_size>MAX_BYTES:
                    raise ValueError('Overture response file too large')
                time.sleep(0.25)
            if proc.returncode!=0:
                err.seek(0); raise RuntimeError(f'Overture CLI failed ({proc.returncode}): '+err.read(1200).decode('utf-8','replace'))
            if not dest.is_file(): raise ValueError('no result file')
        finally:
            if proc.poll() is None: proc.kill();proc.wait()


def atomic_new_json(path, obj):
    # Caller uses a dedicated output dir; never overwrite an existing artifact.
    with path.open('x',encoding='utf-8') as f: json.dump(obj,f,ensure_ascii=False,indent=2,allow_nan=False)


def replace_internal_json(path, obj):
    # Internal summaries may be regenerated; immutable attempt files and source snapshots stay put.
    with tempfile.NamedTemporaryFile(mode='w',encoding='utf-8',dir=path.parent,delete=False) as f:
        tmp=Path(f.name)
        json.dump(obj,f,ensure_ascii=False,indent=2,allow_nan=False)
    tmp.replace(path)


def run(args):
    scope=Scope(args.lower_m,args.upper_m,not args.lower_exclusive)
    hotel=(args.lat,args.lon)
    boxes=plan_boxes(hotel,scope)
    expected_country=getattr(args,'country',None)
    if expected_country is not None and not re.fullmatch(r'[A-Z]{2}',expected_country): raise ValueError('country must be ISO alpha-2')
    no_stac=getattr(args,'no_stac',False)
    if not 0<=args.query_cap<=80 or not 0<=args.remaining_queries<=100: raise ValueError('query limit out of bounds')
    out=Path(args.output_dir)
    expected={'anchor':list(hotel),'scope':asdict(scope),'planned_boxes':[asdict(b) for b in boxes],
              'query_cap':args.query_cap,'expected_country':expected_country,'mode':'offline fixture' if args.fixture else 'live'}
    if args.resume:
        if args.fixture: raise ValueError('fixture run cannot resume')
        plan=json.loads((out/'plan.json').read_text(encoding='utf-8'))
        if any(plan.get(k)!=v for k,v in expected.items()): raise ValueError('resume scope or budget changed')
    else:
        out.mkdir(parents=True,exist_ok=False)
        plan={**expected,'attribution':ATTRIBUTION,'created_utc':datetime.now(timezone.utc).isoformat()}
        atomic_new_json(out/'plan.json',plan)
    rows=[]; attempts=[]; release=None; completed=set(); incomplete=set(); usable_tiles={}
    if args.fixture:
        release='fixture'
        try:
            counts,data=read_feature_collection(args.fixture,hotel,scope,release,expected_country)
            rows.extend(data);attempts.append({'key':'fixture','status':'Completed' if counts['invalid']==0 else 'Partial','counts':counts})
        except Exception as e: attempts.append({'key':'fixture','status':'Failed','reason':str(e)[:1000]})
    else:
        # Recover spent slots, even when a process was interrupted before completion.
        markers=sorted(out.glob('attempt_*_started.json'))
        for marker in markers:
            entry=json.loads(marker.read_text(encoding='utf-8'))
            result_path=marker.with_name(marker.name.replace('_started','_result'))
            tile_path=marker.with_name(marker.name.replace('_started','_tile'))
            if result_path.exists(): entry=json.loads(result_path.read_text(encoding='utf-8'))
            else: entry['status']='Interrupted'
            if entry.get('status') in {'Completed','Partial'}:
                if not tile_path.is_file(): raise ValueError('checkpoint missing tile; stop rather than repeat a successful download')
                usable_tiles[entry['box_index']]=json.loads(tile_path.read_text(encoding='utf-8'))
            if release is None: release=entry['release']
            if release!=entry['release']: raise ValueError('mixed release in persisted attempts')
            i=entry['box_index']
            if not 0<=i<len(boxes) or entry['box']!=asdict(boxes[i]): raise ValueError('checkpoint does not match plan')
            if entry['status']=='Completed': completed.add(i);incomplete.discard(i)
            else: incomplete.add(i)
            attempts.append(entry)
        if len(attempts)>args.query_cap: raise ValueError('invalid persisted query budget')
        available=min(args.query_cap-len(attempts),args.remaining_queries)
        setup_failure=None
        cli=shutil.which('overturemaps')
        if available and len(completed)<len(boxes):
            try:
                if not cli: raise RuntimeError('official overturemaps CLI not installed in active venv/PATH')
                # New run uses current release, resume keeps the original pinned version.
                # The CLI explicitly rejects an expired release; never silently switch.
                if release is None: release=catalog_release()
            except Exception as e: setup_failure=str(e)[:1000]
        if setup_failure: plan['setup_failure']=setup_failure
        if release and not setup_failure:
            used_now=0
            # Interrupted/failed/partial attempts are not retried automatically; explicit flag only.
            for i,b in enumerate(boxes):
                if used_now>=available: break
                if i in completed or (i in incomplete and not args.retry_incomplete): continue
                if sum(a['box_index']==i for a in attempts)>=2: continue
                seq=len(attempts)+1
                key=f'overture:{release}:{b.text()}'
                entry={'key':key,'release':release,'box_index':i,'box':asdict(b),'status':'Interrupted','access_path':'S3' if no_stac else 'STAC'}
                prefix=out/f'attempt_{seq:04d}'
                atomic_new_json(Path(str(prefix)+'_started.json'),entry)
                entry['status']='Failed';used_now+=1
                started=time.monotonic()
                try:
                    with tempfile.TemporaryDirectory(prefix='h06_places_') as tmp:
                        dest=Path(tmp)/'places.geojson';fetch_box(cli,b,dest,release=release,no_stac=no_stac)
                        counts,data=read_feature_collection(dest,hotel,scope,release,expected_country)
                        entry['bytes']=dest.stat().st_size
                        entry['counts']=counts;entry['status']='Completed' if counts['invalid']==0 else 'Partial'
                        atomic_new_json(Path(str(prefix)+'_tile.json'),data)
                        usable_tiles[i]=data
                    if entry['status']=='Completed': completed.add(i);incomplete.discard(i)
                    else: incomplete.add(i)
                except Exception as e:
                    entry['status']='Failed';entry['reason']=str(e)[:1000];incomplete.add(i)
                entry['elapsed_seconds']=round(time.monotonic()-started,3)
                atomic_new_json(Path(str(prefix)+'_result.json'),entry)
                attempts.append(entry)
                if entry['status']=='Failed': break
    if not args.fixture:
        rows=[row for i in sorted(usable_tiles) for row in usable_tiles[i]]
    # Same provider ID with conflicting premises is a review item, not a silent merge.
    unique={};conflicts=[]; country_conflicts=[]
    for row in rows:
        if row.get('address_country_conflict'):
            country_conflicts.append(row);continue
        key=row['source_id']
        if key not in unique: unique[key]=row
        elif unique[key]!=row: conflicts.append({'source_id':key,'records':[unique[key],row]})
    for conflict in conflicts: unique.pop(conflict['source_id'],None)
    datasets=sorted({x['dataset'] for row in unique.values() for x in row.get('sources',[]) if isinstance(x.get('dataset'),str)})
    attribution={'source_page':ATTRIBUTION,'source_labels':['Data from '+x for x in datasets],
        'notice_required_review':True,'note':'Verify actual source names, licenses and required NOTICE text before reuse; withhold if unresolved.'}
    plan.update({'source_attribution':attribution,'country_conflict_count':len(country_conflicts),'release':release,'attempts':attempts,'logical_recall_calls':0 if args.fixture else len(attempts),
        'planned_box_count':len(boxes),'completed_boxes':None if args.fixture else len(completed),
        'unattempted_boxes':None if args.fixture else len(boxes)-len({a['box_index'] for a in attempts}),
        'raw_candidate_count':len(rows),'unique_candidate_count':len(unique),'conflict_count':len(conflicts),
        'coverage':'Fixture only' if args.fixture else ('All planned boxes returned' if len(boxes)==len(completed) else 'Partial or not attempted')})
    replace_internal_json(out/'recall_clues.json',list(unique.values()));replace_internal_json(out/'conflicts.json',conflicts)
    replace_internal_json(out/'country_conflicts.json',country_conflicts)
    replace_internal_json(out/'manifest.json',plan)
    print(json.dumps({k:plan.get(k) for k in ('release','coverage','logical_recall_calls','planned_box_count','unattempted_boxes','unique_candidate_count','conflict_count','setup_failure')},ensure_ascii=False))
    return 0 if (args.fixture and attempts and attempts[0]['status']=='Completed') or (not args.fixture and plan['coverage']=='All planned boxes returned') else 2


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--lat',type=float,required=True);ap.add_argument('--lon',type=float,required=True)
    ap.add_argument('--lower-m',type=float,default=0);ap.add_argument('--upper-m',type=float,default=1000)
    ap.add_argument('--lower-exclusive',action='store_true');ap.add_argument('--query-cap',type=int,default=80)
    ap.add_argument('--remaining-queries',type=int,default=100,help='unspent global recall slots at start of this invocation')
    ap.add_argument('--country',help='verified ISO alpha-2 country of property (recommended)')
    ap.add_argument('--no-stac',action='store_true',help='explicit permitted S3 fallback; consumes normal attempt budget')
    ap.add_argument('--resume',action='store_true');ap.add_argument('--retry-incomplete',action='store_true')
    ap.add_argument('--output-dir',required=True);ap.add_argument('--fixture',help='synthetic/offline GeoJSON only, no internet')
    return run(ap.parse_args())

if __name__=='__main__': raise SystemExit(main())
