"""No-key hotel location evidence for the v3 pipeline.

Order from SKILL.md §4.2: (1) the hotel's own page with explicitly published
GeoCoordinates/location data; (2) an independently matched Wikidata coordinate
statement (record QID/provenance); (3) eligible official address-point data. This
module implements only the first two free, no-account paths and never geocodes an
address or guesses a point from a postcode/city. A failed lookup returns
``Pending location`` with the reason; callers must not rate or distance-screen.

Network use is read-only: the public Wikidata API and the hotel's own public page.
No API key, no Google/Nominatim, no bulk extraction.
"""
from __future__ import annotations
from dataclasses import dataclass, field
from datetime import datetime, timezone
import json
import math
import re
import urllib.parse
import urllib.request

UA = 'Mozilla/5.0 (compatible; H06-intl-hotel-location/3.2; read-only)'
WIKIDATA_API = 'https://www.wikidata.org/w/api.php'
WIKIDATA_ENTITY = 'https://www.wikidata.org/wiki/Special:EntityData/{qid}.json'
MAX_BYTES = 2 * 1024 * 1024
HOTEL_WORDS = re.compile(r'\b(hotel|hostel|resort|inn|suites?|lodging|guest ?house|ryokan|pension|motel)\b', re.I)
STOP = {'the', 'a', 'an', 'and', 'of', 'by', 'at', 'hotel', 'resort', 'suites', 'inn'}


@dataclass
class Location:
    status: str                       # Located | Pending location | Unresolved
    name: str
    country: str = ''
    lat: float | None = None
    lon: float | None = None
    source: str = ''
    evidence_url: str = ''
    precision_m: float | None = None
    address: str = ''
    website: str = ''
    reason: str = ''
    alternatives: list = field(default_factory=list)

    @property
    def point(self):
        return None if self.lat is None or self.lon is None else (self.lat, self.lon)

    def as_dict(self):
        return {'status': self.status, 'name': self.name, 'country': self.country,
                'lat': self.lat, 'lon': self.lon, 'source': self.source,
                'evidence_url': self.evidence_url, 'precision_m': self.precision_m,
                'address': self.address, 'website': self.website, 'reason': self.reason,
                'alternatives': self.alternatives}


def _fetch(url, limit=MAX_BYTES, timeout=20):
    req = urllib.request.Request(url, headers={'User-Agent': UA})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        if r.status != 200:
            raise ValueError(f'HTTP {r.status}')
        return r.read(limit + 1)[:limit]


def name_tokens(name):
    return {t for t in re.findall(r'[a-z0-9]+', (name or '').casefold()) if t not in STOP and len(t) > 1}


def _overlap(a, b):
    ta, tb = name_tokens(a), name_tokens(b)
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / max(1, min(len(ta), len(tb)))


def _country_hint(text, code):
    text = (text or '').casefold()
    terms = {
        'SG': ('singapore',), 'HK': ('hong kong',), 'JP': ('japan', 'tokyo', 'osaka'),
        'GB': ('united kingdom', 'england', 'london', 'scotland', 'wales'),
        'AU': ('australia',), 'KR': ('south korea', 'korea', 'seoul'), 'US': ('united states', 'usa', 'ohio', 'new york'),
        'MY': ('malaysia',), 'TH': ('thailand',), 'TW': ('taiwan',), 'MO': ('macau', 'macao'),
        'AE': ('united arab emirates', 'dubai', 'abu dhabi'), 'ID': ('indonesia', 'jakarta'),
        'IN': ('india', 'mumbai', 'delhi'), 'VN': ('vietnam', 'viet nam', 'ho chi minh', 'hanoi'),
        'FR': ('france', 'paris'), 'DE': ('germany', 'berlin', 'munich'),
    }
    return any(h in text for h in terms.get((code or '').upper(), ()))


def _country_conflict(text, code):
    text = (text or '').casefold()
    terms = {
        'SG': ('singapore',), 'HK': ('hong kong',), 'JP': ('japan', 'tokyo', 'osaka'),
        'GB': ('united kingdom', 'england', 'london', 'scotland', 'wales'),
        'AU': ('australia',), 'KR': ('south korea', 'korea', 'seoul'), 'US': ('united states', 'usa', 'ohio', 'new york'),
        'MY': ('malaysia',), 'TH': ('thailand',), 'TW': ('taiwan',), 'MO': ('macau', 'macao'),
        'AE': ('united arab emirates', 'dubai', 'abu dhabi'), 'ID': ('indonesia', 'jakarta'),
        'IN': ('india', 'mumbai', 'delhi'), 'VN': ('vietnam', 'viet nam', 'ho chi minh', 'hanoi'),
        'FR': ('france', 'paris'), 'DE': ('germany', 'berlin', 'munich'),
    }
    mentioned = {c for c, words in terms.items() if any(w in text for w in words)}
    return bool(mentioned and (code or '').upper() not in mentioned)


def _country_iso2(qid):
    if not qid:
        return ''
    try:
        data = json.loads(_fetch(WIKIDATA_ENTITY.format(qid=qid)))
        claims = data['entities'][qid].get('claims') or {}
        values = claims.get('P297') or []
        if values:
            value = values[0].get('mainsnak', {}).get('datavalue', {}).get('value')
            if isinstance(value, str) and re.fullmatch(r'[A-Z]{2}', value):
                return value
    except Exception:
        return ''
    return ''


def _valid(lat, lon):
    return isinstance(lat, (int, float)) and isinstance(lon, (int, float)) \
        and math.isfinite(lat) and math.isfinite(lon) and -90 <= lat <= 90 and -180 <= lon <= 180


def wikidata_locate(name, country='', city=''):
    """Return (Location | None, alternatives, reason). Only a matching lodging entity is accepted."""
    q = urllib.parse.urlencode({'action': 'wbsearchentities', 'search': name, 'language': 'en',
                                'uselang': 'en', 'format': 'json', 'limit': 10})
    try:
        data = json.loads(_fetch(WIKIDATA_API + '?' + q))
    except Exception as e:
        return None, [], f'Wikidata search failed: {type(e).__name__}'
    hits = data.get('search') or []
    ranked = []
    for h in hits:
        label, desc = h.get('label') or '', h.get('description') or ''
        if not HOTEL_WORDS.search(desc + ' ' + label):
            continue
        if city and city.casefold() not in (desc + ' ' + label).casefold():
            continue  # a supplied city is a required disambiguator
        if country and _country_conflict(desc + ' ' + label, country):
            continue  # explicit country contradiction is a hard exclusion
        score = _overlap(name, label)
        if country:
            score += 0.6
        if label.casefold().strip() == (name or '').casefold().strip():
            score += 0.2
        if HOTEL_WORDS.search(label):
            score += 0.1
        ranked.append((score, h))
    ranked.sort(key=lambda x: -x[0])
    alternatives = [{'qid': h['id'], 'label': h.get('label'), 'description': h.get('description'),
                     'score': round(s, 3)} for s, h in ranked[:5]]
    if not ranked or ranked[0][0] < 0.5:
        return None, alternatives, 'No matching lodging entity found'
    if not country and len(ranked) > 1 and ranked[0][0] - ranked[1][0] < 0.15:
        return None, alternatives, 'Ambiguous hotel name; country or city must be resolved from the property evidence'
    qid = ranked[0][1]['id']
    try:
        ent = json.loads(_fetch(WIKIDATA_ENTITY.format(qid=qid)))['entities'][qid]
    except Exception as e:
        return None, alternatives, f'Wikidata entity read failed: {type(e).__name__}'
    claims = ent.get('claims') or {}
    country_qid = ''
    for c in claims.get('P17', []):
        value = c.get('mainsnak', {}).get('datavalue', {}).get('value') or {}
        if isinstance(value, dict) and value.get('id'):
            country_qid = value['id']
            break
    inferred_country = _country_iso2(country_qid)
    if country and inferred_country and inferred_country.casefold() != country.casefold():
        return None, alternatives, f'Matched hotel entity belongs to {inferred_country}, not requested {country}'
    if not country and not inferred_country:
        return None, alternatives, 'Matched hotel has no usable country statement; resolve country from the verified property page'
    if 'P625' not in claims:
        return None, alternatives, 'Matched entity has no coordinate statement'
    v = claims['P625'][0]['mainsnak'].get('datavalue', {}).get('value') or {}
    lat, lon = v.get('latitude'), v.get('longitude')
    if not _valid(lat, lon):
        return None, alternatives, 'Coordinate statement invalid'
    prec = v.get('precision')
    precision_m = abs(prec) * 111320 if isinstance(prec, (int, float)) and prec > 0 else None
    if precision_m is not None and precision_m > 500:
        return None, alternatives, f'Wikidata precision {precision_m:.0f} m too coarse'
    label = (ent.get('labels') or {}).get('en', {}).get('value') or ranked[0][1].get('label') or name
    address = ''
    for p in ('P6375', 'P969'):
        for c in claims.get(p, []):
            dv = c.get('mainsnak', {}).get('datavalue', {}).get('value')
            if isinstance(dv, dict) and dv.get('text'):
                address = dv['text']
                break
            if isinstance(dv, str) and dv:
                address = dv
                break
        if address:
            break
    website = ''
    for c in claims.get('P856', []):
        dv = c.get('mainsnak', {}).get('datavalue', {}).get('value')
        if isinstance(dv, str):
            website = dv
            break
    return {'status': 'Located', 'name': label, 'country': country or inferred_country, 'lat': lat, 'lon': lon,
            'source': f'Wikidata {qid} coordinate statement', 'evidence_url': f'https://www.wikidata.org/wiki/{qid}',
            'precision_m': precision_m, 'address': address, 'website': website,
            'reason': 'Independently matched lodging entity'}, alternatives, ''


def _ld_objects(html):
    for m in re.finditer(r'<script[^>]+application/ld\+json[^>]*>(.*?)</script>', html, re.I | re.S):
        raw = m.group(1).strip()
        try:
            obj = json.loads(raw)
        except Exception:
            continue
        stack = [obj]
        while stack:
            x = stack.pop()
            if isinstance(x, list):
                stack.extend(x)
            elif isinstance(x, dict):
                yield x
                stack.extend(x.values())


def official_locate(url, name='', country=''):
    """Read a hotel's own page for explicitly published coordinates. No address geocoding."""
    if not url:
        return None, 'No official URL supplied'
    try:
        html = _fetch(url).decode('utf-8', 'replace')
    except Exception as e:
        return None, f'Official page read failed: {type(e).__name__}'
    title = re.search(r'<title[^>]*>(.*?)</title>', html, re.I | re.S)
    title = re.sub(r'\s+', ' ', title.group(1)).strip() if title else ''
    candidates = []
    for obj in _ld_objects(html):
        typ = obj.get('@type')
        types = typ if isinstance(typ, list) else [typ]
        geo = obj.get('geo') or obj.get('location') or {}
        if isinstance(geo, dict) and ('latitude' in geo or 'longitude' in geo):
            try:
                lat, lon = float(geo.get('latitude')), float(geo.get('longitude'))
            except (TypeError, ValueError):
                continue
            if _valid(lat, lon):
                candidates.append((lat, lon, 'JSON-LD GeoCoordinates', types))
    metas = {}
    for m in re.finditer(r'<meta[^>]+(?:property|name)=["\']([^"\']+)["\'][^>]+content=["\']([^"\']*)["\']', html, re.I):
        metas[m.group(1).lower()] = m.group(2)
    for key in ('place:location:latitude', 'og:latitude', 'latitude'):
        if key in metas:
            try:
                lat = float(metas[key]); lon = float(metas.get('place:location:longitude') or metas.get('og:longitude') or metas.get('longitude'))
            except (TypeError, ValueError):
                continue
            if _valid(lat, lon):
                candidates.append((lat, lon, f'meta {key}', []))
    pos = metas.get('geo.position') or metas.get('icbm')
    if pos:
        try:
            lat, lon = [float(x.strip()) for x in re.split(r'[,;]', pos)[:2]]
            if _valid(lat, lon):
                candidates.append((lat, lon, 'meta geo.position', []))
        except (TypeError, ValueError):
            pass
    if not candidates:
        # Last conservative path: a latitude/longitude pair in the page's own data script,
        # with both numbers close together. Never pair numbers from distant page sections.
        for m in re.finditer(r'(?i)["\']?lat(?:itude)?["\']?\s*[:=]\s*(-?\d{1,3}\.\d{4,})', html):
            window = html[m.end():m.end() + 600]
            lon_m = re.search(r'(?i)["\']?lon(?:gitude)?["\']?\s*[:=]\s*(-?\d{1,3}\.\d{4,})', window)
            if lon_m:
                try:
                    lat, lon = float(m.group(1)), float(lon_m.group(1))
                except ValueError:
                    continue
                if _valid(lat, lon):
                    candidates.append((lat, lon, 'page data lat/lng', []))
                    break
    if not candidates:
        return None, 'No explicitly published coordinates on the official page'
    # Prefer a schema.org lodging object; otherwise require the page title to match the hotel.
    lodging = [c for c in candidates if any(str(t).casefold() in
               {'hotel', 'lodgingbusiness', 'resort', 'place', 'organization'} for t in c[3])]
    chosen = lodging[0] if lodging else None
    if chosen is None:
        if name and _overlap(name, title) >= 0.5:
            chosen = candidates[0]
        else:
            return None, 'Coordinates found but the page does not identify this hotel'
    # Two published points on one page must not disagree materially.
    for lat, lon, how, _ in candidates:
        if abs(lat - chosen[0]) > 0.005 or abs(lon - chosen[1]) > 0.005:
            return None, 'Conflicting coordinates on the official page'
    return {'status': 'Located', 'name': name, 'country': country, 'lat': chosen[0], 'lon': chosen[1],
            'source': 'Official hotel page: ' + chosen[2], 'evidence_url': url, 'precision_m': None,
            'address': '', 'website': url, 'reason': 'Explicitly published on the hotel\'s own page'}, ''


def from_evidence(name, country, evidence):
    """AI-researched property evidence; never infer coordinates from an address."""
    def url_ok(value):
        u = urllib.parse.urlparse(str(value or ''))
        return u.scheme in {'http', 'https'} and bool(u.hostname) and '.' in u.hostname
    if name_tokens(name) != name_tokens(evidence.get('name', '')):
        raise ValueError('Property evidence does not match requested hotel name')
    code = str(evidence.get('country', '')).upper()
    if not re.fullmatch(r'[A-Z]{2}', code) or (country and country.upper() != code):
        raise ValueError('Property evidence country is invalid or conflicts with input')
    lat, lon = float(evidence['lat']), float(evidence['lon'])
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        raise ValueError('Invalid hotel coordinates')
    if not all(url_ok(evidence.get(k)) for k in ('property_url', 'coordinate_url')):
        raise ValueError('Two explicit property and coordinate source URLs are required')
    if not evidence.get('address') or not evidence.get('note') or not evidence.get('collected_on'):
        raise ValueError('Property evidence needs address, collection date and matching explanation')
    return Location('Located', name, code, lat, lon, source='AI-researched published property point',
                    evidence_url=evidence['coordinate_url'], address=evidence['address'],
                    website=evidence['property_url'], reason=evidence['note'])


def locate(name, country='', official_url=None, city=''):
    """Combine the two free evidence paths. Conflicting points stay unresolved."""
    official, off_reason = (official_locate(official_url, name, country) if official_url else (None, 'No official URL supplied'))
    wiki, alternatives, wiki_reason = wikidata_locate(name, country, city)
    if official and wiki:
        d = _distance((official['lat'], official['lon']), (wiki['lat'], wiki['lon']))
        if d is not None and d > 500:
            return Location('Unresolved', name, country, address=official.get('address') or wiki.get('address') or '',
                            website=official.get('website') or wiki.get('website') or '',
                            reason=f'Official page and Wikidata disagree by {d:.0f} m; not averaged',
                            alternatives=alternatives)
        if not official.get('country'):
            official['country'] = wiki.get('country', '')
        if not official.get('address'):
            official['address'] = wiki.get('address', '')
        official['source'] += f"; corroborated by Wikidata ({wiki['evidence_url']})"
        return Location(**official)
    if official:
        return Location(**official)
    if wiki:
        return Location(**wiki)
    reasons = [r for r in (off_reason, wiki_reason) if r]
    return Location('Pending location', name, country, reason='; '.join(reasons) or 'No reliable point',
                    alternatives=alternatives)


def _distance(a, b):
    try:
        lat1, lon1 = a; lat2, lon2 = b
        dlat = math.radians(lat2 - lat1); dlon = math.radians(lon2 - lon1)
        x = math.sin(dlat / 2) ** 2 + math.cos(math.radians(lat1)) * math.cos(math.radians(lat2)) * math.sin(dlon / 2) ** 2
        return 2 * 6371000.0 * math.atan2(math.sqrt(x), math.sqrt(max(0.0, 1 - x)))
    except Exception:
        return None
