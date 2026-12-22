"""Conservative structured address helpers for the v2.13 integration seam.

These compare validated address components; they never geocode. Free-form parsing is
used only to compare two addresses. A parsed floor or unit number is never treated as a
postcode. Address agreement alone does not establish entity identity.

Integration notes (v3.2 local integration, R3-7):
- ``postal`` accepts only a field the source explicitly labelled as a postcode.
- ``postal_from_address`` is the legacy free-form bridge; it is jurisdiction-aware and
  never returns a Hong Kong/Macau "postcode" (these jurisdictions have none) or a
  Singapore 6-digit run that is part of a phone/unit string rather than the trailing
  postcode.
- ``visible_columns`` no longer discloses an all-blank/NaN column as a constant.
"""
import math
import re
import unicodedata
from dataclasses import dataclass

# Country postcode patterns. Only used to validate an explicitly labelled postcode.
POSTAL_PATTERNS = {
    'SG': r'[0-9]{6}',
    'JP': r'[0-9]{3}-?[0-9]{4}',
    'AU': r'[0-9]{4}',
    'US': r'[0-9]{5}(-[0-9]{4})?',
    'CA': r'[A-Z][0-9][A-Z] ?[0-9][A-Z][0-9]',
    'GB': r'(GIR ?0AA|[A-Z]{1,2}[0-9][0-9A-Z]? ?[0-9][A-Z]{2})',
    'KR': r'[0-9]{5}',
}
NO_POSTAL = {'HK', 'MO', 'AE', 'QA'}


def text_key(value):
    if not isinstance(value, str):
        return ''
    return ' '.join(unicodedata.normalize('NFKC', value).casefold().split())


def postal(country, structured_postal):
    """Use only a field explicitly identified as postal code by the source."""
    if not isinstance(country, str) or not isinstance(structured_postal, str):
        return None
    country = country.upper()
    p = text_key(structured_postal).upper()
    if country in {'HK','MO'} or not p: return None
    if country in POSTAL_PATTERNS:
        return p.replace(' ', '').replace('-', '') if re.fullmatch(POSTAL_PATTERNS[country], p) else None
    return None


COUNTRY_HINTS = (
    ('HK', ('hong kong', 'hongkong', '香港')),
    ('MO', ('macau', 'macao', '澳門', '澳门')),
    ('SG', ('singapore', "s'pore", '新加坡')),
    ('JP', ('japan', '日本', 'tokyo', 'osaka', '東京都', '大阪')),
    ('GB', ('united kingdom', 'england', 'scotland', 'wales', 'london', '英國', '英国')),
    ('AU', ('australia', 'sydney', 'melbourne', '澳洲')),
    ('KR', ('south korea', 'korea', 'seoul', '韓國', '韩国')),
    ('TW', ('taiwan', '台北', '臺北')),
    ('MY', ('malaysia', 'kuala lumpur', '馬來西亞', '马来西亚')),
    ('TH', ('thailand', 'bangkok', '泰國', '泰国')),
    ('AE', ('united arab emirates', 'dubai', 'abu dhabi', '阿聯酋')),
    ('US', ('united states', 'new york', 'california', '美國', '美国')),
)


def country_of_address(addr):
    """Infer a country from an address suffix. Only used to pick a conservative postcode rule."""
    text = text_key(addr)
    if not text:
        return ''
    tail = text[-60:]
    for code, hints in COUNTRY_HINTS:
        if any(h in tail for h in hints):
            return code
    return ''


def postal_from_address(addr, country=None):
    """Jurisdiction-aware postcode from a free-form address; None when not established.

    Hong Kong and Macau have no postcode. For a known country only a token matching that
    country's pattern is accepted, and for Singapore/Japan/UK/Australia/Korea the token
    must be the last meaningful token (or follow the country/city name), so a phone or
    unit number in the middle of an address is not mistaken for a postcode.
    """
    if not isinstance(addr, str):
        return None
    raw = unicodedata.normalize('NFKC', addr)
    country = (country or country_of_address(raw) or '').upper()
    if country in NO_POSTAL:
        return None
    if not country or country not in POSTAL_PATTERNS:
        # Unknown country: keep the old conservative 5-6 digit rule but only for a trailing token.
        m = re.search(r'(?:^|[,\s])(\d{5,6})\s*$', raw)
        return m.group(1) if m else None
    pattern = POSTAL_PATTERNS[country]
    candidates = list(re.finditer(r'(?<![0-9A-Za-z])(' + pattern + r')(?![0-9A-Za-z])', raw, re.I))
    if not candidates:
        return None
    # Prefer a match at the very end; otherwise accept only if the token follows the country name.
    tail = raw.rstrip(' .,')
    last = candidates[-1]
    if last.end() == len(tail):
        return last.group(1).replace(' ', '').replace('-', '').upper()
    if country == 'SG':
        m = re.search(r'singapore\s*,?\s*(\d{6})\s*$', raw, re.I)
        if m:
            return m.group(1)
    return None


@dataclass(frozen=True)
class Address:
    country: str
    city: str
    street: str
    number: str
    building: str = ''
    unit: str = ''
    postcode: str = ''


UNIT_WORD = re.compile(r'^(unit|suite|room|rm|floor|fl|level|lvl|shop|#|block|tower)\b|^#', re.I)
STREET_TAIL = re.compile(r'\b(street|st|road|rd|avenue|ave|boulevard|blvd|lane|ln|drive|dr|way|quay|crescent|close|walk|place|pl|square|sq|highway|hwy|jalan|lorong|soi|rue|via|strasse|straße|gasse|weg|platz|chome|chōme|丁目|通り)\b\.?', re.I)
BUILDING_WORD = re.compile(r'\b(building|tower|towers|centre|center|plaza|mall|complex|square|house|point|hub|arcade|court|mansions?|chambers?|house|place|block|wing)\b', re.I)
NUMBER_STREET = re.compile(r'^(?:no\.?\s*)?(\d+[A-Za-z]?(?:-\d+)?)\s+(.+)$')


def split_address(freeform, country='', city=''):
    """Best-effort split for comparison only. Missing/ambiguous parts stay empty."""
    if not isinstance(freeform, str) or not freeform.strip():
        return Address(country.upper(), '', '', '')
    parts = [p.strip() for p in re.split(r'[,;]', freeform) if p.strip()]
    postcode = postal_from_address(freeform, country) or ''
    city = city or ''
    building, unit, street, number = '', '', '', ''
    for part in parts:
        if re.fullmatch(r'#?\s*\d{1,4}\s*[-/]?\s*\d{0,4}[A-Za-z]?', part) or UNIT_WORD.search(part):
            if not unit:
                unit = part
            continue
        if re.fullmatch(r'\d{6}|[A-Z]{1,2}\d[A-Z\d]?\s*\d[A-Z]{2}|\d{3}-\d{4}|\d{5}', part, re.I):
            continue
        if not city and re.match(r'^(singapore|hong kong|macau|macao|tokyo|osaka|london|seoul|bangkok|kuala lumpur|sydney|melbourne)$', part, re.I):
            city = part
            continue
        m = NUMBER_STREET.match(part)
        if m and not street:
            number, street = m.group(1), m.group(2)
            if postcode and postcode in street.replace(' ', ''):
                street = street.replace(postcode, '').strip()
            continue
        if BUILDING_WORD.search(part) and not building:
            building = part
            continue
        if not street and STREET_TAIL.search(part):
            street = part
            continue
    if street and postcode:
        street = re.sub(re.escape(postcode), '', street, flags=re.I).strip(' ,')
    return Address(country.upper(), city, street, number, building, unit, postcode)


def address_agreement(a, b):
    """Conservative location compatibility, not entity deduplication.

    Equal verified city/street/number (or validated local equivalent) required.
    One missing unit/building when the other is known is unresolved.
    Never match using unit, postcode, phone or registry ID alone.
    """
    if not isinstance(a, Address) or not isinstance(b, Address):
        return False
    for attr in ('country','city','street','number'):
        x, y = text_key(getattr(a, attr)), text_key(getattr(b, attr))
        if not x or x != y:
            return False
    for attr in ('building','unit'):
        if text_key(getattr(a, attr)) != text_key(getattr(b, attr)):
            return False
    x, y = postal(a.country, a.postcode), postal(b.country, b.postcode)
    return not (x and y and x != y)


# Always keep identity, grade and location essentials, even if constant.
CORE_COLUMNS = frozenset({'No.', 'Premise ID', 'Company', 'Grade', 'Distance (m)', 'Operating address'})
MISSING = frozenset({'Unknown', 'Not available', 'Not published', 'Not deep-checked', 'Not applicable',
                     'None established', 'N/A', 'None'})


def is_blank(value):
    """True for None, empty/whitespace, NaN and the usual spreadsheet empty markers."""
    if value is None:
        return True
    if isinstance(value, float):
        try:
            return math.isnan(value) or math.isinf(value)
        except (TypeError, ValueError):
            return True
    if isinstance(value, str):
        s = value.strip()
        return not s or s.casefold() in {'nan', 'nat', 'none', 'null'}
    return False


def same_premise(freeform_a, freeform_b, country=''):
    """Legacy-compatible 'same premises?' comparison for free-form addresses (M6).

    This is the replacement for the old ``same_location``: two addresses are compatible
    only when no verified component conflicts. A shared postcode is strong enough for the
    legacy merge path. Without it, compare building, street, number and (only when both
    are present) unit; different buildings/numbers are never the same premises.
    Missing address text is not evidence of difference here; the caller already refuses
    merges without an address.
    """
    ka, kb = text_key(freeform_a), text_key(freeform_b)
    if not ka or not kb:
        return True
    pa, pb = postal_from_address(freeform_a, country), postal_from_address(freeform_b, country)
    a, b = split_address(freeform_a, country), split_address(freeform_b, country)
    def same(x, y):
        x, y = text_key(x), text_key(y)
        return not x or not y or x == y
    if not same(a.building, b.building):
        return False
    if a.number and b.number and text_key(a.number) != text_key(b.number):
        return False
    if not same(a.street, b.street):
        # Normalize the most common street abbreviations before declaring a conflict.
        def street_key(s):
            s = text_key(s)
            for short, full in (('rd', 'road'), ('st', 'street'), ('ave', 'avenue'), ('blvd', 'boulevard'),
                                ('dr', 'drive'), ('ln', 'lane'), ('pl', 'place'), ('sq', 'square')):
                s = re.sub(r'(?<![a-z])' + short + r'(?![a-z])', full, s)
            return s
        if street_key(a.street) != street_key(b.street):
            return False
    if a.unit and b.unit and text_key(a.unit) != text_key(b.unit):
        return False
    if pa and pb and pa == pb:
        return True
    return bool(a.building or a.street or a.number)


def visible_columns(headers, rows):
    """Only display pruning. Full score/status/evidence remain in internal data.

    Rows are normalized dictionaries after all validation and blank-row removal.
    Return retained headers and constants (including uniform missing values).
    An all-blank column is dropped without being reported as a constant (R3-7).
    """
    rows = [r for r in rows if any(not is_blank(v) for v in r.values())]
    if not rows:
        return list(headers), {}
    keep, dropped = [], {}
    for h in headers:
        values = [r.get(h) for r in rows]
        if h in CORE_COLUMNS: keep.append(h);continue
        if all(is_blank(v) for v in values):
            continue
        if len(rows)>1 and all(v == values[0] for v in values):
            dropped[h] = values[0]
            continue
        if not [v for v in values if not is_blank(v) and str(v) not in MISSING]:
            continue
        keep.append(h)
    return keep, dropped
