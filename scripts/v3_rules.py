"""Offline v3 business primitives. No network, no legacy code replacement.

Inputs called verified/supported must be established upstream against SKILL.md.
This module deliberately does not perform web evidence/permission adjudication.

Integration changes (v3.2 local integration):
- R3-1: a Small company may not carry a provisional scale clue (no scale point).
- R3-2: ``dated_demand`` is the single dated entry; an expired fact cannot score.
- R3-3: deep-check selection follows the domestic rule (score, distance, ID; no size first).
- R3-6: ``save_ledger``/``load_ledger`` persist the recall ledger with an integrity digest.
- R3-8: ``check_final_paths`` validates the full deliverable path, not only the run folder.
- R3-10: ``opaque_key`` digests case-sensitive page/cursor values before they become ledger keys.
"""
from dataclasses import dataclass, field
from math import atan2, cos, floor, isfinite, isclose, radians, sin, sqrt
from pathlib import Path
from datetime import date
import hashlib
import json
import os
import re
import tempfile
import unicodedata

R = 6371000.0
BOUNDARY_EPS_M = 1e-6  # One micrometre: floating-point equality only, not positional accuracy.

def boundary_equal(a, b):
    return isclose(a, b, rel_tol=0.0, abs_tol=BOUNDARY_EPS_M)

TYPES = ('Corporate accounts', 'Travel agencies and groups', 'Meetings and exhibitions', 'Weddings', 'Chambers and associations')


def finite_number(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not isfinite(value):
        raise ValueError('expected finite number')
    return value


@dataclass(frozen=True)
class Scope:
    lower_m: float = 0.0
    upper_m: float = 1000.0
    lower_inclusive: bool = True

    def __post_init__(self):
        lo, hi = finite_number(self.lower_m), finite_number(self.upper_m)
        if type(self.lower_inclusive) is not bool or lo < 0 or hi < lo or (hi == lo and not self.lower_inclusive):
            raise ValueError('invalid scope')

    def contains(self, distance):
        try:
            d = finite_number(distance)
        except ValueError:
            return False
        if d < 0:
            return False
        at_lower = boundary_equal(d, self.lower_m)
        at_upper = boundary_equal(d, self.upper_m)
        lower_ok = (d > self.lower_m or at_lower) if self.lower_inclusive else (d > self.lower_m and not at_lower)
        return lower_ok and (d < self.upper_m or at_upper)


def plan_scope(requested=Scope(), whole_range=False):
    """Return actual scope and unsearched remainder. Explicit nonzero bands run directly."""
    if not isinstance(requested, Scope) or type(whole_range) is not bool:
        raise ValueError('invalid scope plan')
    if not whole_range and requested.lower_m == 0 and requested.lower_inclusive and requested.upper_m > 5000:
        return Scope(0, 5000), Scope(5000, requested.upper_m, False)
    return requested, None


def distance_m(hotel, premise):
    """Coordinates as (lat, lon), verified WGS84 only; unknown stays None."""
    def validate(p):
        if not isinstance(p, (tuple, list)) or len(p) != 2:
            raise ValueError('missing point')
        lat, lon = map(finite_number, p)
        if not -90 <= lat <= 90 or not -180 <= lon <= 180:
            raise ValueError('invalid point')
        return lat, lon
    try:
        lat1, lon1 = validate(hotel)
        lat2, lon2 = validate(premise)
    except ValueError:
        return None
    dlat = radians(lat2 - lat1)
    dlon = lon2 - lon1
    if dlon > 180: dlon -= 360
    elif dlon < -180: dlon += 360
    a = sin(dlat/2)**2 + cos(radians(lat1))*cos(radians(lat2))*sin(radians(dlon)/2)**2
    a = max(0.0, min(1.0, a))
    return 2*R*atan2(sqrt(a), sqrt(1-a))


def display_distance(value):
    if value is None:
        return None
    d = finite_number(value)
    if d < 0:
        raise ValueError('negative distance')
    return floor(d+0.5)


# The investigator must first validate date, location, source rights and actual evidence.
# A bare registration is not a new opening; documented public expansion and other local opportunities may be Possible.
EXPLICIT_SIGNALS = frozenset({'documented_inbound_visit', 'documented_inbound_local_project', 'documented_local_room_or_venue_need', 'documented_local_partnership'})
POSSIBLE_SIGNALS = frozenset({'documented_cross_region_local_opportunity', 'documented_local_project_with_travel_context', 'other_city_branch', 'new_branch', 'relocation', 'new_opening', 'local_tender', 'local_only_event', 'new_route', 'tourism_exhibition', 'local_event_organised', 'wedding_exhibition', 'association_transition', 'association_event', 'new_committee', 'new_store'})
DATED_EVENT_SIGNALS = POSSIBLE_SIGNALS - {'other_city_branch', 'documented_cross_region_local_opportunity', 'documented_local_project_with_travel_context'}
CONTEXT_ONLY_SIGNALS = frozenset({'branch_only', 'foreign_registration_only', 'new_registration_only', 'generic_hiring', 'outbound_only', 'membership_only', 'unknown'})

def classify_demand(signals, completed=False):
    """Classify validated signals; bare registration is context, a documented other-city branch is Possible."""
    if type(completed) is not bool:
        raise ValueError('invalid completion flag')
    known = EXPLICIT_SIGNALS | POSSIBLE_SIGNALS | CONTEXT_ONLY_SIGNALS
    evidence = set(signals)
    if not evidence <= known:
        raise ValueError('unsupported signal class')
    if evidence & EXPLICIT_SIGNALS:
        return 'Explicit'
    if evidence & POSSIBLE_SIGNALS:
        return 'Possible'
    return 'No signal' if completed and 'unknown' not in evidence else 'Unknown'


def dated_demand(facts, as_of, completed=False, customer_types=("Corporate accounts",)):
    """Single dated entry for demand classification (R3-2).

    ``facts`` is an iterable of dicts with ``signal``, ``date`` (date or None),
    ``documented_current`` and ``announced_future``. A fact outside the trailing
    12-month window (24 for a corporate new branch; current evidence exceptions as documented) is dropped and
    reported, so an expired event can never score. Returns (classification, expired).
    """
    if type(as_of) is not date:
        raise ValueError('invalid as_of date')
    if type(completed) is not bool:
        raise ValueError('invalid completion flag')
    kept, expired = set(), []
    for fact in facts:
        if not isinstance(fact, dict):
            raise ValueError('invalid dated fact')
        extra = set(fact) - {'signal', 'date', 'documented_current', 'announced_future', 'customer_type'}
        if extra:
            raise ValueError('unsupported dated fact field')
        signal = fact.get('signal')
        if signal not in EXPLICIT_SIGNALS | POSSIBLE_SIGNALS | CONTEXT_ONLY_SIGNALS:
            raise ValueError('unsupported signal class')
        dated_event = signal in DATED_EVENT_SIGNALS
        if signal_in_window(fact.get('date'), as_of,
                            documented_current=bool(fact.get('documented_current')) and not dated_event,
                            announced_future=bool(fact.get('announced_future')) and not dated_event,
                            months=24 if signal == 'new_branch' and (fact.get('customer_type') == 'Corporate accounts' or (not fact.get('customer_type') and tuple(customer_types) == ('Corporate accounts',))) else 12):
            kept.add(signal)
        else:
            expired.append(signal)
    return classify_demand(kept, completed), expired



def signal_in_window(event_date, as_of, *, documented_current=False, announced_future=False, months=12):
    """Date evidence only; caller verifies local relevance and actual source.

    Current/ongoing or announced future must be independently documented, not guessed.
    Trailing 12 calendar months inclusive, leap day clips to Feb 28.
    """
    if type(as_of) is not date or (event_date is not None and type(event_date) is not date):
        raise ValueError('invalid signal date')
    if type(documented_current) is not bool or type(announced_future) is not bool:
        raise ValueError('invalid documented activity flag')
    if documented_current:
        return True
    if event_date is None:
        return False
    if event_date > as_of:
        return announced_future
    if months not in (12, 24):
        raise ValueError('unsupported signal window')
    try: cutoff=as_of.replace(year=as_of.year-months//12)
    except ValueError: cutoff=as_of.replace(year=as_of.year-months//12, day=28)
    return event_date >= cutoff


SCALE_BASES = {'local_workforce', 'verified_operating_footprint', 'verified_substantial_group_operations', 'listed_entity_verified', 'verified_local_group_affiliation', 'documented_branch_footprint', 'recall_name_clue'}


@dataclass(frozen=True)
class RatingInput:
    premise_id: str
    distance: float | None
    demand: str = 'Unknown'
    target_industry: bool = False
    scale: str = 'Unknown'
    scale_basis: str = 'unknown'
    provisional_scale_clue: bool = False
    public_contact_verified: bool = False
    verification: str = 'Single source'
    check_status: str = 'Provisional'
    eligible: bool = True
    distance_verified: bool = True

    def __post_init__(self):
        if not re.fullmatch(r'P[0-9]{6,}', self.premise_id):
            raise ValueError('invalid premise ID')
        if self.demand not in {'Explicit', 'Possible', 'No signal', 'Unknown', 'Not deep-checked'}:
            raise ValueError('invalid demand')
        if self.scale not in {'Large','Medium','Small','Unknown','Not deep-checked'}:
            raise ValueError('invalid scale')
        if self.verification not in {'Two sources agree', 'Single source', 'Needs verification'}:
            raise ValueError('invalid verification')
        if self.check_status not in {'Deep-checked','Provisional','Partial deep-check (provisional)'}:
            raise ValueError('invalid check status')
        for name in ('target_industry','provisional_scale_clue','public_contact_verified','eligible','distance_verified'):
            if type(getattr(self,name)) is not bool:
                raise ValueError(f'invalid boolean: {name}')
        if self.distance is not None and finite_number(self.distance) < 0:
            raise ValueError('negative distance')
        if self.distance is None and self.distance_verified:
            raise ValueError('missing distance cannot be verified')
        if self.scale_basis not in SCALE_BASES | {'unknown','branch_only','foreign_registration_only','new_registration_only','group_affiliation_only'}:
            raise ValueError('invalid scale evidence basis')
        if (self.scale in {'Medium','Large'} or self.provisional_scale_clue) and self.scale_basis not in SCALE_BASES:
            raise ValueError('scale point requires substantive evidence, not branch or group affiliation alone')
        if self.scale_basis == 'recall_name_clue' and (self.check_status == 'Deep-checked' or self.scale in {'Large','Medium'}):
            raise ValueError('name clue supports only provisional scale, not a confirmed scale class')
        # A small company cannot carry a contradictory provisional scale clue.
        # self-contradictory and would add a scale point to a small company.
        if self.scale == 'Small' and self.provisional_scale_clue:
            raise ValueError('a small company cannot also carry a provisional scale clue')

        if self.check_status == 'Deep-checked' and (self.demand == 'Not deep-checked' or self.scale == 'Not deep-checked'):
            raise ValueError('deep-check status contradicts field status')
        if self.check_status == 'Partial deep-check (provisional)' and self.demand == 'No signal':
            raise ValueError('partial deep-check cannot establish no signal')
        if self.provisional_scale_clue and self.check_status == 'Deep-checked':
            raise ValueError('deep-checked scale must be supported directly')
        if self.check_status == 'Provisional' and self.demand in {'Explicit','Possible','No signal'}:
            raise ValueError('uninvestigated demand cannot be asserted')


@dataclass(frozen=True)
class Rating:
    grade: str
    score: int
    reasons: tuple


@dataclass(frozen=True)
class RatingDecision:
    status: str
    rating: Rating | None


def rating_status(row, scope=Scope()):
    if not isinstance(row, RatingInput) or not isinstance(scope, Scope):
        raise ValueError('expected RatingInput and Scope')
    if not row.eligible:
        return 'Excluded'
    if not row.distance_verified or row.distance is None:
        return 'Pending location'
    if not scope.contains(row.distance):
        return 'Outside scope'
    return 'Eligible'


def classify_rating(row, scope=Scope()):
    status=rating_status(row,scope)
    return RatingDecision(status,rate(row,scope) if status=='Eligible' else None)


def rate(row, scope=Scope()):
    """Compatibility wrapper. Use classify_rating for explicit non-rating reason."""
    if rating_status(row,scope) != 'Eligible':
        return None
    factors = []
    if row.demand == 'Explicit': factors.append(('Explicit demand', 3))
    elif row.demand == 'Possible': factors.append(('Possible demand', 1))
    if row.target_industry: factors.append(('Target industry', 1))
    if row.distance < 500 or boundary_equal(row.distance, 500): factors.append(('Within 500 m', 1))
    if row.scale in {'Large', 'Medium'}: factors.append(('Scale: '+row.scale, 1))
    elif row.provisional_scale_clue: factors.append(('Scale clue', 1))
    if row.public_contact_verified: factors.append(('Verified public contact', 1))
    if row.verification == 'Two sources agree': factors.append(('Two sources agree', 1))
    score = sum(n for _, n in factors)
    grade = 'A' if score >= 4 else 'B' if score >= 2 else 'C'
    reasons = [label for label, _ in factors]
    return Rating(grade, score, tuple(reasons))


def _eligible_rows(rows, scope):
    rows = list(rows)
    seen = set()
    out = []
    for row in rows:
        if not isinstance(row, RatingInput):
            raise ValueError('invalid row')
        if row.premise_id in seen:
            raise ValueError('duplicate premise ID; resolve before counting')
        seen.add(row.premise_id)
        rating = rate(row, scope)
        if rating is not None:
            out.append((row, rating))
    return out


def _check_cap(n):
    if type(n) is not int or n < 0:
        raise ValueError('invalid cap')
    return n


def retain_candidates(rows, scope=Scope(), cap=200):
    """After upstream identity/exclusion decisions, keep nearest eligible unique rows."""
    _check_cap(cap)
    items = sorted(_eligible_rows(rows,scope),key=lambda item:(item[0].distance,item[0].premise_id))
    return [r for r,_ in items[:cap]], [r for r,_ in items[cap:]]


def rank_candidates(rows, scope=Scope()):
    eligible = _eligible_rows(rows,scope)
    return sorted(eligible,key=lambda item: (item[1].grade, -item[1].score, item[0].scale!='Large', item[0].distance, item[0].premise_id))


def pick_deepchecks(rows, scope=Scope(), ordinary_cap=100, used_ordinary=()):
    """One shared queue; previously used slots count even after exclusion."""
    _check_cap(ordinary_cap)
    used = set(used_ordinary)
    if len(used)>ordinary_cap:
        raise ValueError('invalid used-slot ledger')
    items = [(r,s) for r,s in _eligible_rows(rows,scope) if r.premise_id not in used and r.check_status != 'Deep-checked']
    ranked = sorted(items,key=lambda item:(-item[1].score,item[0].distance,item[0].premise_id))
    return [r.premise_id for r,_ in ranked[:ordinary_cap-len(used)]]



STATUSES = {'Completed','Blocked','Truncated','Failed','Partial','Interrupted'}

@dataclass
class RecallLedger:
    cap: int = 100
    attempts: list = field(default_factory=list)

    def __post_init__(self):
        _check_cap(self.cap)
        prior = list(self.attempts)
        self.attempts = []
        for key,status,count in prior:
            self.record(key,status,count)

    @staticmethod
    def normalize_key(key):
        if not isinstance(key,str) or not key.strip():
            raise ValueError('invalid recall key')
        # Human-readable query components only. Hash any opaque case-sensitive page/cursor before creating the key.
        return '|'.join(' '.join(unicodedata.normalize('NFKC',x).casefold().split()) for x in key.split('|'))

    def latest(self):
        return {key:(status,count) for key,status,count in self.attempts}

    def can_query(self, key):
        try: key=self.normalize_key(key)
        except ValueError: return False
        matches=[a for a in self.attempts if a[0]==key]
        if len(self.attempts)>=self.cap or len(matches)>=2:
            return False
        return not matches or matches[-1][1] in {'Blocked','Failed','Interrupted','Partial'}

    def record(self, key, status, count=None):
        """One attempt per operation; at most one explicit corrected retry. Caller checks permission."""
        if status not in STATUSES or not self.can_query(key):
            raise ValueError('terminal/duplicate query, retry limit, invalid key/status or exhausted budget')
        key=self.normalize_key(key)
        if count is not None: _check_cap(count)
        if status=='Completed' and count is None:
            raise ValueError('completed requires actual result count')
        if status in {'Blocked','Failed','Interrupted'} and count is not None:
            raise ValueError('blocked/failed/interrupted is not a count')
        self.attempts.append((key,status,count))

    def summary(self, planned):
        keys=list(dict.fromkeys(planned))
        latest=self.latest()
        return {key:latest.get(self.normalize_key(key),('Not attempted',None)) for key in keys}


def opaque_key(value):
    """Digest an opaque, case-sensitive page/cursor/token before it becomes a ledger key (R3-10)."""
    if not isinstance(value,str) or not value:
        raise ValueError('invalid opaque value')
    return 'sha256:'+hashlib.sha256(value.encode('utf-8')).hexdigest()


LEDGER_VERSION = 3


def _ledger_payload(ledger):
    return {'version': LEDGER_VERSION, 'cap': ledger.cap, 'attempts': [list(a) for a in ledger.attempts]}


def _ledger_digest(payload):
    body = {'version': payload['version'], 'cap': payload['cap'], 'attempts': payload['attempts']}
    return hashlib.sha256(json.dumps(body, ensure_ascii=False, sort_keys=True,
                                    separators=(',', ':')).encode('utf-8')).hexdigest()


def save_ledger(ledger, path):
    """Atomically persist a recall ledger before/after an external attempt (R3-6)."""
    if not isinstance(ledger, RecallLedger):
        raise ValueError('expected RecallLedger')
    payload = _ledger_payload(ledger)
    payload['digest'] = _ledger_digest(payload)
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=path.name + '.', suffix='.tmp')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8', newline='\n') as f:
            json.dump(payload, f, ensure_ascii=False, indent=1)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)
    return path


def load_ledger(path, cap=None):
    """Load a persisted ledger. Corruption, a version change or a cap change stops the run."""
    payload = json.loads(Path(path).read_text(encoding='utf-8'))
    if not isinstance(payload, dict) or payload.get('version') != LEDGER_VERSION:
        raise ValueError('ledger version mismatch; do not resume with a different schema')
    if payload.get('digest') != _ledger_digest(payload):
        raise ValueError('ledger digest mismatch; ledger is corrupted, rebuild is refused')
    attempts = payload.get('attempts')
    if not isinstance(attempts, list):
        raise ValueError('ledger attempts missing')
    stored_cap = payload.get('cap')
    if cap is not None and cap != stored_cap:
        raise ValueError('ledger cap changed; resume must keep the original budget')
    ledger = RecallLedger(stored_cap, [tuple(a) for a in attempts])
    if len(ledger.attempts) != len(attempts):  # constructor validates each entry
        raise ValueError('ledger rebuild changed the attempt list')
    return ledger


def check_final_paths(paths, limit=259):
    """Full-path check for final deliverables (R3-8): Windows legacy limit is 260 including NUL.

    Returns the list of offending paths; raises nothing so the caller can report and shorten.
    """
    bad = []
    for p in paths:
        text = str(Path(p).resolve())
        if len(text.encode('utf-16-le')) // 2 + 1 > limit:
            bad.append(text)
    return bad


def make_run_directory(root, stem):
    """Allocate a new directory without overwriting; caller uses original path for resume."""
    if not isinstance(stem,str) or not stem.strip() or stem in {'.','..'} or re.search(r'[<>:"/\\|?*\x00-\x1f]',stem) or stem.endswith((' ','.')):
        raise ValueError('unsafe directory name')
    if stem.split('.')[0].upper() in {'CON','PRN','AUX','NUL',*(f'COM{i}' for i in range(1,10)),*(f'LPT{i}' for i in range(1,10))}:
        raise ValueError('reserved directory name')
    if len(stem.encode('utf-16-le'))//2 > 80:
        raise ValueError('directory name exceeds 80 UTF-16 code units; shorten hotel name')
    root=Path(root)
    if len(str(root.resolve() / stem).encode('utf-16-le'))//2 > 180:
        raise ValueError('run path too long for Windows deliverable paths; use a shorter root')
    root.mkdir(parents=True,exist_ok=True)
    index=1
    while True:
        path=root/(stem if index==1 else f'{stem}_{index}')
        if len(str(path.resolve()).encode('utf-16-le'))//2 > 180:
            raise ValueError('run path too long')
        try:
            path.mkdir()
            return path
        except FileExistsError:
            index+=1
