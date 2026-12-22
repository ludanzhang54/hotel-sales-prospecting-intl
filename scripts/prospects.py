#!/usr/bin/env python3
"""H06 international hotel sales prospecting - fixed steps done by code.

Commands, run in order inside one session (RUN_DIR is the run folder):

  python prospects.py select RUN_DIR [--registry DIR] [--per-type 20]
      reads RUN_DIR/companies.csv (from Google Maps); removes duplicates; moves the
      "do not list" categories (SKILL.md section 4) into RUN_DIR/excluded.csv and rewrites
      companies.csv without them; matches the free registry; writes registry_match.csv and
      to_deepcheck.csv (the next PER_TYPE companies per type not yet in deep.csv)
  python prospects.py todo RUN_DIR
      lists the picked companies not yet saved in deep.csv
  python prospects.py add RUN_DIR --company "NAME" [--email ... --contact ... --phone ... --website ...]
      saves one deep-checked company to deep.csv (and blocked sites to blocked.txt)
  python prospects.py build RUN_DIR --hotel "Hotel name" --out FILE.xlsx [--radius ..] [--registry DIR]
      writes the final Excel (Prospects sheet with every company + Delivery notes)

companies.csv columns: type, company, category, address, phone, website,
                       distance_m, place_link
Registry: either a folder of CSV files with these columns (extra columns ignored):
reg_no, name, status_live (yes/no), foreign_branch (yes/no), incorporated
(YYYY-MM-DD), postal_code, former_names (separated by |); or Singapore ACRA
"Information on Corporate Entities" files as downloaded (detected by the column
"uen"). No registry: leave --registry out.
"""
import argparse, csv, glob, os, re, sys, datetime, json
from collections import Counter, defaultdict
from decimal import Decimal
from pathlib import Path

try:
    import premise_fields
except ImportError:  # loaded by path from tests: make this folder importable
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import premise_fields

TYPES = ["Corporate accounts", "Travel agencies and groups",
         "Meetings and exhibitions", "Weddings", "Chambers and associations"]
COLS = ["No.", "Company", "Customer type", "Grade", "Why", "Industry", "Distance (m)", "Building",
        "Address", "Phone", "Email", "Contact", "Website", "Reliable", "Foreign company", "Incorporated",
        "Sources", "Collected on"]
EMPTY = {"", "none", "not found", "not deep-checked", "n/a", "na", "-", "no"}
LEGAL = r"\b(pte|ltd|limited|private|llp|llc|inc|co|corp|corporation|company|plc|gmbh|sdn|bhd|kk|the)\b"
GENERIC = {"singapore", "global", "asia", "international", "group", "consulting",
           "engineering", "travel", "logistics", "trading", "technology", "services",
           "holidays", "tours", "events", "wedding", "bridal", "pacific", "capital",
           "management", "solutions", "business", "council", "studio", "creative",
           "digital", "design", "media", "training", "academy", "centre", "center",
           "legal", "law", "bank", "office", "hong", "kong", "malaysia"}
BAD_CONTACT = re.compile(r"trusted|solution|our team|contact us|^\W*$", re.I)
TITLE_ONLY = re.compile(r"^\s*(hr|human resources|sales|admin|administration|marketing|finance|general|office|operations|"
                        r"customer service|enquiries)?\s*(manager|director|department|team|executive|officer|head)?\s*$", re.I)
TITLE_WORDS = set("""ceo cfo coo cto md gm vp svp evp chief executive officer managing director general manager manager
director head founder co founder cofounder owner partner managing president vice chairman chairwoman chair secretary
treasurer principal key advocate solicitor lawyer sales hr admin administration marketing finance operations senior
assistant associate deputy lead team department office customer service enquiries business development and of the
board advisors member staff""".split())
STREET = re.compile(r"\b(st|street|rd|road|ave|avenue|blvd|boulevard|pl|ln|lane|dr|drive|way|link|walk|cres|crescent|quay|close)\.?$", re.I)
NOT_BUILDING = re.compile(r"\b(level|lvl|floor|unit|lobby|mrt|station|exit|basement|facing|opposite|near|beside|c/o|group|"
                          r"pte|ltd|limited|llp|llc|inc|company|companies|consult\w*|training|services?|office \d+|room|engineering|construction|"
                          r"trading|logistics|technolog\w*|accounting|law|builders|solutions|holdings|enterprises?|agency)\b", re.I)
BUILDING_WORD = re.compile(r"\b(building|tower|towers|centre|center|mall|plaza|complex|square|house|point|hub|arcade|place|"
                           r"junction|cube|landmark|midtown|gateway|capitol)\b", re.I)
ORG_WORD = re.compile(r"\b(chamber|association|institute|society|federation|council|museum|club|alumni|committee)\b", re.I)
NUMWORD = {"one": "1", "two": "2", "three": "3", "four": "4", "five": "5", "six": "6"}
ABBR = {"st": "street", "rd": "road", "ave": "avenue", "blvd": "boulevard", "n": "north", "s": "south", "e": "east",
        "w": "west", "dr": "drive", "ln": "lane", "pl": "place"}
CLOSED = re.compile(r"struck|terminat|cancel|ceas|dissolv|wound|winding|deregist|expired|closed", re.I)
MON = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()


def val(x):
    return (x or "").strip()


def empty(x):
    return val(x).lower() in EMPTY


def norm(s):
    s = re.sub(r"(股份|私人)?有限(责任|責任)?公司|私人有限|有限会社|株式会社|公司$", " ", val(s))
    s = re.sub(r"[^\w ]|_", " ", s.lower())
    s = re.sub(LEGAL, " ", s)
    return " ".join(s.split())


def postal(addr):
    """Jurisdiction-aware postcode (M6). Hong Kong/Macau have none; a phone or unit
    number inside an address is not a postcode. Never guesses a missing code."""
    return premise_fields.postal_from_address(val(addr)) or ""


def place_key(link):
    """The Google Maps place ID in a link (the "1s0x...:0x..." or ftid part, place_id or cid), or "".
    A link without one is not proof of the same place: see link_key."""
    u = val(link)
    for pat in (r"!1s(0x[0-9a-f]+:0x[0-9a-f]+)", r"[?&]ftid=(0x[0-9a-f]+:0x[0-9a-f]+)", r"[?&]cid=(\d+)"):
        m = re.search(pat, u, re.I)
        if m:
            return m.group(1).lower()
    m = re.search(r"place_id[:=]([\w-]+)", u)  # opaque ID: keep its letter case
    return m.group(1) if m else ""


def hotel_identity(run, hotel=""):
    """The target hotel as recorded for this run: its Google Maps place ID (an optional `hotel_link:` line in
    _progress.txt) and its name (the place of the round 1 lines, or --hotel). Used to never list the hotel itself."""
    key, name = "", val(hotel)
    path = os.path.join(run, "_progress.txt")
    if os.path.isfile(path):
        for line in open(path, encoding="utf-8-sig").read().splitlines():
            line = line.strip()
            if line.lower().startswith("hotel_link:"):
                key = place_key(line.split(":", 1)[1].strip()) or key
            elif not name and re.match(r"^1\s*,", line):
                try:
                    row = next(csv.reader([line], skipinitialspace=True))
                except (csv.Error, StopIteration):
                    continue
                if len(row) == 4:
                    name = row[2].strip()
    return key, exact_name(name)


def exact_name(s):
    """A name compared as written: letter case and spacing ignored, nothing else (Limited, Pte, The stay in)."""
    return " ".join(val(s).casefold().split())


def is_the_hotel(c, ident):
    """True for the hotel itself: the same Google Maps place, or exactly the hotel's name within 100 m."""
    key, name = ident
    links = [val(c.get("place_link"))] + val(c.get("place_link_more")).split("\n")
    if key and any(place_key(u) == key for u in links if u):
        return True
    d = metres(c.get("distance_m"))
    return bool(name) and d is not None and d <= 100 and exact_name(val(c.get("map_name")) or c.get("company")) == name


def link_key(link):
    """A map link without a place ID, kept whole except the scheme and a trailing slash (letter case kept).
    It only counts together with the same name at the same location."""
    u = re.sub(r"^https?://(www\.)?", "", val(link), flags=re.I)
    return u.rstrip("/")


def addr_key(addr):
    if empty(addr):  # "None" and "Not found" are no address
        return ""
    return " ".join(re.sub(r"[^\w]|_", " ", val(addr).lower()).split())


def merge_ok(k, c, other):
    """May a listing be folded into another one found through the key k? A link without a place ID needs addresses
    that do not point to different places. A shared phone number and name also need two real addresses at the same
    place: without an address nothing shows they are one office."""
    if k[0] == "link":
        return same_location(c["address"], other["address"])
    if k[0] == "phone":
        if not addr_key(c["address"]) or not addr_key(other["address"]):
            return False
        return same_location(c["address"], other["address"])
    return True


def same_location(a, b):
    """True unless the two addresses clearly point to different premises (M6).

    Delegates to the structured helper. Two different buildings or street numbers are
    never the same place merely because a unit number repeats.
    """
    return premise_fields.same_premise(a, b)


def metres(value):
    match = re.fullmatch(r"(\d+(?:,\d{3})*(?:\.\d+)?)\s*(km|m)?", val(str(value)), re.I)
    if match:
        amount = Decimal(match[1].replace(",", ""))
        return amount * (1000 if (match[2] or "").lower() == "km" else 1)
    return None


def dist(x):
    value = metres(x)
    return int(round(value)) if value is not None else None


def radius_metres(value):
    text = val(value).lower()
    if re.fullmatch(r"\d+(?:\.\d+)?", text):
        text += " km"
    limit = metres(text)
    if limit is None or limit <= 0:
        sys.exit("Radius must be a positive distance, for example 1 km or 500 m")
    return limit


def within_radius(company, limit):
    distance = metres(company.get("distance_m"))
    return distance is not None and distance <= limit


def read_companies(run):
    path = os.path.join(run, "companies.csv")
    if not os.path.isfile(path):
        sys.exit("Missing input: " + path)
    with open(path, encoding="utf-8-sig", newline="") as source:
        reader = csv.DictReader(source)
        required = {"type", "company", "category", "address", "phone", "website", "distance_m", "place_link"}
        missing = required - set(reader.fieldnames or [])
        if missing:
            sys.exit("companies.csv missing columns: " + ", ".join(sorted(missing)))
        rows = []
        for row in reader:
            if row.get("type") not in TYPES or not val(row.get("company")) or None in row or None in row.values():
                sys.exit(f"Invalid company or column values in {path}, line {reader.line_num}")
            rows.append(row)
        return rows


def yes(x):
    return val(x).lower() in ("yes", "y", "true", "1")


def read_csv(path):
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def write_csv(path, rows, fields):
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow(r)


def registry_rows(folder):
    """Yield standard registry rows from a folder of CSV files.

    ACRA (Singapore) files are detected from their actual columns, not only ``uen``:
    the official monthly CSV export also carries ``entity_name`` and
    ``registration_incorporation_date``. The SSIC activity code/description is carried
    through when present (M3); it is provisional industry evidence, not identity proof.
    """
    for path in sorted(glob.glob(os.path.join(folder, "*.csv"))):
        with open(path, encoding="utf-8-sig", errors="ignore", newline="") as f:
            rd = csv.DictReader(f)
            fields = set(rd.fieldnames or [])
            acra = "uen" in fields or {"entity_name", "registration_incorporation_date"} <= fields
            for r in rd:
                if acra:
                    former = [r.get(f"former_entity_name{i}", "") for i in range(1, 16)]
                    st = r.get("entity_status_description", "")
                    code = (r.get("primary_ssic_code") or r.get("ssic_code") or "").strip()
                    text = (r.get("primary_ssic_description") or r.get("ssic_description") or "").strip()
                    yield {"reg_no": r.get("uen", ""), "name": r.get("entity_name", ""),
                           "status_live": "yes" if st in ("Live", "Live Company") else ("no" if CLOSED.search(st) else "other"),
                           "status_text": st,
                           "foreign_branch": "yes" if "foreign" in r.get("entity_type_description", "").lower() else "no",
                           "incorporated": r.get("registration_incorporation_date", ""),
                           "postal_code": r.get("postal_code", ""),
                           "activity_code": code, "activity_text": text,
                           "former_names": "|".join(x for x in former if x)}
                else:
                    need = {"reg_no", "name", "status_live", "foreign_branch", "incorporated", "postal_code"}
                    if need - set(r):
                        sys.exit(f"{os.path.basename(path)}: registry CSV needs the columns " + ", ".join(sorted(need))
                                 + " (former_names optional); missing: " + ", ".join(sorted(need - set(r))))
                    r["status_live"] = "yes" if yes(r.get("status_live")) else "no"
                    r["foreign_branch"] = "yes" if yes(r.get("foreign_branch")) else "no"
                    r.setdefault("status_text", "Live" if r["status_live"] == "yes" else "Not live")
                    yield r


def match_registry(companies, folder, extra_numbers=None):
    """Return {company: match dict}. Strength: 3 registration number, 2 name + postal code, 1 name.
    A name-only match is confirmed only when the addresses do not conflict and only one live registry
    entry has that name; otherwise it is returned with confirmed = "no" and a pending_reason."""
    by_name = defaultdict(list)
    by_pc = defaultdict(list)
    for c in companies:
        k = norm(val(c.get("map_name")) or c["company"])
        if k:
            by_name[k].append(c["company"])
        pc = postal(c["address"])
        toks = [t for t in k.split() if len(t) >= 3 and t not in GENERIC]
        if pc and toks:
            by_pc[pc].append((toks[:2], c["company"]))
    numbers = defaultdict(list)
    for comp, n in (extra_numbers or {}).items():
        if val(n):
            numbers[val(n).upper()].append(comp)
    addr = {c["company"]: val(c["address"]) for c in companies}
    best = {}
    seen_live = defaultdict(lambda: defaultdict(set))  # company -> strength -> live registry numbers

    def offer(comp, strength, r, how):
        if r["status_live"] == "yes":
            seen_live[comp][strength].add(val(r.get("reg_no")).upper())
        cur = best.get(comp)
        key = (strength, r["status_live"] == "yes")
        if cur is None or key > (cur["_s"], cur["status_live"] == "yes"):
            best[comp] = dict(r, _s=strength, method=how)

    for r in registry_rows(folder):
        if numbers and val(r.get("reg_no")).upper() in numbers:
            for comp in numbers[val(r["reg_no"]).upper()]:
                offer(comp, 3, r, "registration number")
        names = [r["name"]] + [x for x in val(r.get("former_names")).split("|") if x]
        for n in names:
            for comp in by_name.get(norm(n), []):
                same_pc = r.get("postal_code") and r["postal_code"] == postal(addr[comp])
                offer(comp, 2 if same_pc else 1, r, "name + postal code" if same_pc else "name")
    # weak matches to closed companies are not trusted
    best = {k: v for k, v in best.items() if v["status_live"] == "yes" or (v["status_live"] == "no" and v["_s"] >= 2)}
    for comp, m in best.items():
        m["confirmed"], m["pending_reason"] = "yes", ""
        if m["_s"] >= 3:
            continue
        if len(seen_live[comp][m["_s"]]) > 1:
            m["confirmed"], m["pending_reason"] = "no", "several registry entries with this name"
        elif m["_s"] == 1 and val(m.get("postal_code")) and postal(addr[comp]):
            m["confirmed"], m["pending_reason"] = "no", "registry postal code differs"
    # a new registration of an older business (e.g. a firm converted to an LLP) is not a new company:
    # an older registry entry at the same postal code whose name is the same or the start of this name
    recent = str(datetime.date.today().year - 1)
    watch = defaultdict(list)
    for m in best.values():
        if val(m.get("incorporated"))[:4] >= recent and val(m.get("postal_code")):
            watch[m["postal_code"]].append(m)
    if watch:
        for r in registry_rows(folder):
            for m in watch.get(val(r.get("postal_code")), []):
                n1, n2 = norm(m["name"]), norm(r["name"])
                short = n2 if len(n2) <= len(n1) else n1
                distinct = [t for t in short.split() if len(t) >= 3 and t not in GENERIC]
                if r["reg_no"] != m["reg_no"] and len(short.split()) >= 2 and distinct \
                        and val(r.get("incorporated")) and val(r["incorporated"]) < val(m["incorporated"]) \
                        and (n1 == n2 or n1.startswith(n2 + " ") or n2.startswith(n1 + " ")):
                    if not m.get("older_since") or r["incorporated"] < m["older_since"]:
                        m["older_since"] = r["incorporated"]
    return best


# Legacy localized lodging categories. For other languages the collector supplies category_en.
LODGING_LABELS = {"酒店", "飯店", "旅館", "旅馆", "宾馆", "賓館", "旅宿", "民宿", "青年旅舍", "酒店式公寓",
                  "商务酒店", "商務酒店", "度假酒店", "度假飯店", "ホテル", "旅館業", "호텔", "hôtel", "albergo"}


def english_category(c):
    raw = val(c.get("category"))
    if raw.casefold() in LODGING_LABELS:
        return "hotel"
    return val(c.get("category_en")) or raw


STREET_WORD = re.compile(r"\b(rd|road|st|street|ave|avenue|dr|drive|blvd|boulevard|lane|ln|way|jalan|lorong|crescent|"
                         r"place|terrace|highway|hwy)\b", re.I)


STATUS_TEXT = re.compile(r"(temporarily |permanently )?(open|closed)( now| 24 hours)?|(opens?|closes?)( soon)?( at)?[ \d:.apm]*|"
                         r"open 24 hours|营业中|營業中|已打烊|休息中|暫停營業|暂停营业", re.I)


def bad_category(c):
    """True when the category column holds page text, a number or an address instead of a Google Maps category."""
    v = val(c.get("category"))
    if not v:
        return False
    return bool(re.search(r"photo of|opacity|https?://|[<>{}]|\.(jpe?g|png|webp)\b", v, re.I)
                or STATUS_TEXT.fullmatch(v)
                or re.fullmatch(r"[-+\d.,\s]+", v)
                or (re.match(r"^\d", v) and STREET_WORD.search(v))
                or addr_key(v) in (addr_key(c.get("address")), addr_key(val(c.get("address")).split(",")[0]))
                or ("," in v and addr_key(c.get("address")).startswith(addr_key(v))))  # the start of the address


def excluded_category(c):
    cat = "" if bad_category(c) else english_category(c)
    name = val(c.get("map_name")) or val(c.get("company"))
    keep = KEEP_CAT.search(cat) or KEEP_NAME.search(name)
    if NEVER_CAT.search(cat) or CJK_LODGING.search(cat):
        return True
    if not cat and NEVER_NAME.search(name) and not keep:  # name rules only when Google Maps gives no category
        return True
    if (not cat or STOP_CAT.search(cat)) and STOP_NAME.search(name) and not KEEP_NAME.search(name):  # stations and stops
        return True
    if (not cat or COUNTER_CAT.search(cat)) and COUNTER_NAME.search(name):  # parcel drop-off points
        return True
    if (not cat or re.fullmatch(r"(corporate )?office|building", cat, re.I)) and BARE_BUILDING.search(name):
        return True
    if EXCLUDE_CAT.search(cat) and not keep:
        # Weddings keep only shops and studios whose category itself is wedding or bridal (e.g. a bridal shop)
        return not (c["type"] == "Weddings" and WEDDING_CAT.search(cat))
    return False


def all_types(c):
    return [c["type"]] + [x.strip() for x in val(c.get("also_types")).split(";") if x.strip()]


def merge_listing(keep, other):
    """Fold a duplicate listing into the one kept: every customer type, phone and map link is kept once."""
    types = list(dict.fromkeys(all_types(keep) + all_types(other)))
    keep["also_types"] = "; ".join(t for t in types[1:] if t != keep["type"])
    digits = re.sub(r"\D", "", val(keep.get("phone")))
    for ph in [x.strip() for x in val(other.get("phone")).split(";") if x.strip()]:
        if re.sub(r"\D", "", ph)[-8:] not in digits:
            keep["phone"] = (val(keep.get("phone")) + "; " + ph).strip("; ")
            digits = re.sub(r"\D", "", val(keep.get("phone")))
    if not val(keep.get("website")) and val(other.get("website")):
        keep["website"] = other["website"]
    links = [val(keep.get("place_link"))] + val(keep.get("place_link_more")).split("\n")
    for u in [val(other.get("place_link"))] + val(other.get("place_link_more")).split("\n"):
        if u and u not in links:  # keep every map link as evidence
            keep["place_link_more"] = (val(keep.get("place_link_more")) + "\n" + u).strip()
            links.append(u)


UNSOURCED = "not recorded"
WEB_KEYS = ("website", "website_checked", "website_address_matches", "maps_site_not_own")


def confirmed_site(d):
    return clean_site(d.get("website")) if yes(d.get("website_checked")) else ""


def sources_for(d):
    """--source lines of a deep-check: {"Email": [...], "Contact": [...]}. A line labelled "Email: URL" counts for the
    email only; an unlabelled line for both. Only real web addresses count."""
    found_on = {"Email": [], "Contact": []}
    for line in [x.strip() for x in val(d.get("sources")).split("\n") if x.strip()]:
        m = re.match(r"^(.*?):\s+(https?://\S+)$", line)
        label, url = (m.group(1), m.group(2)) if m else ("", line)
        if not url_ok(url):
            continue
        for col in ([k for k in found_on if re.search(k, label, re.I)] if label else list(found_on)):
            found_on[col].append(url)
    return found_on


def source_of(d, col):
    """Where this deep-check's email or contact was found: its own source, else --source, else the record's own
    confirmed website, else "not recorded"."""
    own = val(d.get(col + "_source"))
    if own == UNSOURCED or url_ok(own):
        return own
    return (sources_for(d)[col.capitalize()] or [""])[0] or site_url(confirmed_site(d)) or UNSOURCED


def rejected_sites(c, d):
    """Google Maps websites of this listing that a deep-check rejected as not the company's own, each kept with its
    result. Kept as a list, so a rejection survives a merge whichever listing is kept."""
    d = d or {}
    found = [raw_site(u) for u in val(d.get("maps_rejected_sites")).split("\n") if u.strip()]
    if yes(d.get("maps_site_not_own")) and raw_site(c.get("website")):
        found.append(raw_site(c.get("website")))
    return list(dict.fromkeys(u for u in found if u))


def merge_deep(kd, od, own_names=()):
    """Fill the kept deep-check from a merged one. The website evidence (the website, its confirmation, the address
    match and a rejected Google Maps website) moves only as a whole, so a confirmation never covers another site;
    an email or contact taken over keeps the page where it was found."""
    kd, od = dict(kd), dict(od)
    for col in ("email", "contact"):  # fix where the kept values were found before its website can change
        if has_field(kd, col, own_names):
            kd[col + "_source"] = source_of(kd, col)
    if not confirmed_site(kd) and confirmed_site(od):
        for k in WEB_KEYS:
            kd[k] = od.get(k, "")
    for col in ("email", "contact"):
        if not has_field(kd, col, own_names) and has_field(od, col, own_names):
            kd[col] = od[col]
            kd[col + "_source"] = source_of(od, col)
    for k, v in od.items():
        if k not in WEB_KEYS and k not in ("email", "email_source", "contact", "contact_source", "sources") \
                and not val(kd.get(k)) and val(v):
            kd[k] = v
    return kd


REG_COLS = ["company", "matched", "reg_no", "registry_name", "live", "status_text", "foreign_branch",
            "incorporated", "older_since", "method", "pending_reason", "activity_code", "activity_text"]


def registry_row(comp, m):
    """One registry_match.csv row. An unconfirmed name match only records the candidate number."""
    if not m:
        return dict({k: "" for k in REG_COLS}, company=comp, matched="no")
    sure = m.get("confirmed") == "yes"
    return {"company": comp, "matched": "yes" if sure else "pending", "reg_no": m["reg_no"], "registry_name": m["name"],
            "live": m["status_live"] if sure else "", "status_text": m.get("status_text", "") if sure else "",
            "foreign_branch": m["foreign_branch"] if sure else "", "incorporated": m["incorporated"] if sure else "",
            "older_since": m.get("older_since", "") if sure else "", "method": m["method"],
            "pending_reason": m.get("pending_reason", ""),
            "activity_code": m.get("activity_code", "") if sure else "",
            "activity_text": m.get("activity_text", "") if sure else ""}


def set_types(c):
    """Keep only the customer types this listing may be listed under (first one = its type). Returns them."""
    types = []
    for t in all_types(c):
        if t == "Chambers and associations" and not ORG_CAT.search(english_category(c) + " " + c["company"]):
            t = "Corporate accounts"  # chambers and associations: a listing that is not an organisation
        if t in TYPES and t not in types and not excluded_category(dict(c, type=t)):
            types.append(t)
    if types:
        c["type"], c["also_types"] = types[0], "; ".join(types[1:])
    return types


def cmd_select(a):
    comps = read_companies(a.run)
    limit = radius_metres(a.radius)
    # listings an earlier select (or an older version) excluded come back when they now qualify
    earlier = [r for r in read_csv(os.path.join(a.run, "excluded.csv")) if r.get("company")]
    revived = [r for r in earlier if r.get("type") in TYPES and set_types(dict(r))]
    earlier = [r for r in earlier if r not in revived]
    if not comps and not revived:
        write_csv(os.path.join(a.run, "to_deepcheck.csv"), [], ["type", "company", "website"])
        write_csv(os.path.join(a.run, "registry_match.csv"), [], REG_COLS)
        print("companies 0; to deep-check now 0 -> to_deepcheck.csv")
        return
    if a.registry and not glob.glob(os.path.join(a.registry, "*.csv")):
        sys.exit("No CSV files in the registry folder: " + a.registry)
    fields = list(dict.fromkeys([*(comps or revived)[0], "also_types", "map_name", "collected", "place_link_more"]))
    comps += [dict({k: "" for k in fields}, **r) for r in revived]
    outside = [c for c in comps if not within_radius(c, limit)]
    comps = [c for c in comps if within_radius(c, limit)]
    cleared = [c for c in comps if bad_category(c)]
    for c in cleared:
        c["category"] = ""
        if "category_en" in c:
            c["category_en"] = ""
    if cleared:
        print("WARNING category was page text or an address, cleared (copy the category from the place card): "
              + "; ".join(c["company"] for c in cleared))
    no_addr = [c for c in comps if empty(val(c.get("address")))]
    if no_addr:
        print(f"WARNING {len(no_addr)} of {len(comps)} listings have no address: open each place card and copy the "
              "address; if the card shows none they are kept (the distance comes from the map link) and shown as "
              "Address: Not found")
    no_pc = [c for c in comps if not postal(c["address"])]
    if no_pc and len(no_pc) < len(comps):
        print(f"WARNING {len(no_pc)} of {len(comps)} addresses have no postal code: copy the full address from each "
              "place card (section 5, step 2)")
    # rows a previous select already processed keep their names: deep.csv and the picks use them. Runs made by
    # an older version have no map_name, so a row whose name those files already use counts as processed too.
    in_files = set()
    for f in ("deep.csv", "to_deepcheck.csv", "registry_match.csv"):
        in_files |= {r["company"] for r in read_csv(os.path.join(a.run, f)) if r.get("company")}
    owned = {c["company"] for c in comps + outside if val(c.get("map_name"))}
    for c in comps + outside:  # select writes saved rows first, so the first such row is the saved one
        if not val(c.get("map_name")) and c["company"] in in_files and c["company"] not in owned:
            c["map_name"] = c["company"]
            owned.add(c["company"])
    comps.sort(key=lambda c: 0 if val(c.get("map_name")) else 1)
    seen, uniq = {}, []
    for c in comps:
        # one company = the same Google Maps place, or the same name at the same postal code or address.
        # A shared phone number alone never merges two listings (group switchboards); it only counts when
        # the name is the same too and the addresses do not point to different places.
        c.setdefault("also_types", "")
        nm = norm(val(c.get("map_name")) or c["company"])
        pc, ak, pk = postal(c["address"]), addr_key(c["address"]), place_key(c.get("place_link"))
        lk = "" if pk else link_key(c.get("place_link"))
        phone = re.sub(r"\D", "", val(c.get("phone")))[-8:]
        keys = [("place", pk) if pk else None,
                ("link", lk, nm) if lk and nm else None,
                ("postal", pc, nm) if pc and nm else None,
                ("address", ak, nm) if ak and nm else None,
                ("phone", phone, nm) if len(phone) >= 7 and nm else None]
        keys = [k for k in keys if k]
        hit = None
        for k in keys:
            if k in seen and merge_ok(k, c, seen[k]):
                hit = seen[k]
                break
        if hit:
            merge_listing(hit, c)
            for key in keys:
                seen.setdefault(key, hit)
            continue
        for key in keys:
            seen.setdefault(key, c)
        uniq.append(c)
    # a listing found under several customer types keeps every type it qualifies for (R02); only when none
    # qualifies is it excluded
    excluded = []
    ident = hotel_identity(a.run)
    for c in uniq:
        if not set_types(c) or is_the_hotel(c, ident):
            excluded.append(c)
    # two listings with the same name at different places stay apart: a newly added listing whose name is
    # already used gets its postal code (or street) added, then [2], [3]... until the name is used nowhere in
    # this run; names given by an earlier select never change, so saved deep-checks stay with their office
    known = [c for c in uniq if val(c.get("map_name"))]
    clash = [n for n, k in Counter(c["company"] for c in known).items() if k > 1]
    if clash:
        sys.exit("companies.csv has different offices saved under the same name (made by an older version): "
                 + "; ".join(clash) + ". Check which deep-check belongs to which office before running select again.")
    taken = {c["company"] for c in known} | {c["company"] for c in outside if val(c.get("map_name"))}
    taken |= in_files | {r["company"] for r in earlier}
    old_names = Counter(norm(c["map_name"]) for c in known)
    new_names = Counter(norm(c["company"]) for c in uniq if not val(c.get("map_name")))
    for c in uniq:
        if val(c.get("map_name")):
            continue
        c["map_name"] = c["company"]
        n = norm(c["company"])
        base = c["company"]
        if old_names[n] or new_names[n] > 1:
            tag = postal(c["address"]) or ("" if empty(c["address"]) else val(c["address"]).split(",")[0][:30])
            base = f"{base} ({tag})" if tag else base
        name, i = base, 2
        while name in taken:
            name, i = f"{base} [{i}]", i + 1
        c["company"] = name
        taken.add(name)
    comps = [c for c in uniq if c not in excluded]
    for c in uniq:
        if not val(c.get("collected")):
            c["collected"] = datetime.date.today().isoformat()
    known = {r["company"] for r in excluded}
    excluded += [r for r in earlier if r["company"] not in known]  # a second select keeps the first list
    write_csv(os.path.join(a.run, "excluded.csv"), excluded, fields)
    write_csv(os.path.join(a.run, "companies.csv"), comps + outside, fields)
    reg = match_registry(comps, a.registry) if a.registry else {}
    rows = []
    for c in comps:
        m = reg.get(c["company"])
        rows.append(registry_row(c["company"], None if m and m["status_live"] == "other" else m))
    write_csv(os.path.join(a.run, "registry_match.csv"), rows, REG_COLS)
    rm = {r["company"]: r for r in rows}
    this_year = datetime.date.today().year
    done = {r["company"] for r in read_csv(os.path.join(a.run, "deep.csv"))}
    names_now = {c["company"] for c in comps}
    open_picks = [r for r in read_csv(os.path.join(a.run, "to_deepcheck.csv"))
                  if r["company"] not in done and r["company"] in names_now and rm.get(r["company"], {}).get("live") != "no"]
    if open_picks:  # finish the current batch before a new one is picked
        write_csv(os.path.join(a.run, "to_deepcheck.csv"), open_picks, ["type", "company", "website"])
        print(f"companies {len(comps)}; the current batch is not finished: {len(open_picks)} left -> to_deepcheck.csv (no new picks)")
        return
    picks = []
    for t in TYPES:
        group = [c for c in comps if c["type"] == t and rm[c["company"]]["live"] != "no" and c["company"] not in done]
        def prio(c):
            r = rm[c["company"]]
            worth = r["foreign_branch"] == "yes" or (r["incorporated"][:4] in (str(this_year), str(this_year - 1))
                                                     and not r.get("older_since"))
            return (0 if worth else 1, dist(c["distance_m"]) if dist(c["distance_m"]) is not None else 10**9)
        group.sort(key=prio)
        picks += [{"type": t, "company": c["company"], "website": c["website"]} for c in group[:a.per_type]]
    write_csv(os.path.join(a.run, "to_deepcheck.csv"), picks, ["type", "company", "website"])
    print(f"companies {len(comps)} (excluded {len(excluded)}); registry matched {sum(r['matched']=='yes' for r in rows)} "
          f"(unconfirmed {sum(r['matched']=='pending' for r in rows)}); "
          f"already deep-checked {len(done & {c['company'] for c in comps})}; to deep-check now {len(picks)} -> to_deepcheck.csv")


DEEP_COLS = ["company", "email", "email_source", "contact", "contact_source", "website_reg_no",
             "website_address_matches", "website", "phone", "sources", "web_searches", "collected",
             "website_checked", "maps_site_not_own", "website_identity_checked"]


def cmd_todo(a):
    picks = [r["company"] for r in read_csv(os.path.join(a.run, "to_deepcheck.csv"))]
    done = {r["company"] for r in read_csv(os.path.join(a.run, "deep.csv"))}
    left = [c for c in picks if c not in done]
    print(f"{len(left)} left to deep-check:")
    for c in left:
        print(c)
    closed = {r["company"] for r in read_csv(os.path.join(a.run, "registry_match.csv")) if r.get("live") == "no"}
    rest = [c["company"] for c in read_csv(os.path.join(a.run, "registry_match.csv"))
            if c["company"] not in done and c["company"] not in closed]
    if not left and rest:
        print(f"This batch is done. {len(rest)} other companies are not deep-checked yet: "
              f"they stay 'Not deep-checked', or run select again to pick the next batch.")


def cmd_add(a):
    picks = {r["company"] for r in read_csv(os.path.join(a.run, "to_deepcheck.csv"))}
    if a.company not in picks:
        sys.exit("Not in to_deepcheck.csv (copy the name exactly from 'todo'): " + a.company)
    if val(a.web_searches) not in ("0", "1", "2"):
        sys.exit("--web-searches is required: 0, 1 or 2 (at most 2 web searches per company): " + str(a.web_searches))
    for k, v in [("--email-source", a.email_source), ("--contact-source", a.contact_source)] + \
            [("--source", x) for x in (a.source or [])]:
        if v is not None and not url_ok(v):
            sys.exit(f"{k} must be the web address (http:// or https://) of the page where it was found: {v}")
    listing = next((c for c in read_csv(os.path.join(a.run, "companies.csv")) if c.get("company") == a.company), {})
    # the website counts only when the deep-check confirms it is the company's own (section 5, step 4)
    if a.website is not None and not clean_site(a.website):
        sys.exit("--website must be the company's own web address (not a directory, social or government page): "
                 + a.website)
    if a.website is not None and not own_site(a.website, listing or {"company": a.company}) and not a.website_is_own:
        sys.exit("This --website looks like a directory entry: if you opened it and the page presents itself as this "
                 "company (its name with its own address, contact or legal details), add --website-is-own; a "
                 "directory page that only repeats the company's details is not its website: " + a.website)
    maps_site = clean_site(listing.get("website"))
    if maps_site and a.website is None and not a.maps_site_not_own:
        sys.exit(f"Google Maps gave a website ({maps_site}): open it and say whether it is this company's own site. "
                 "Repeat it with --website if it is; otherwise add --maps-site-not-own (a directory, another company's "
                 "page, or it would not open) and give the real website with --website if web search 1 finds it.")
    if a.maps_site_not_own and a.website is not None and clean_site(a.website) == maps_site:
        sys.exit("--website repeats the Google Maps website that --maps-site-not-own says is not the company's own")
    site = clean_site(a.website)
    for k in ("email", "contact"):
        if val(getattr(a, k)) and not site and not getattr(a, k + "_source") and not a.source:
            sys.exit(f"--{k} needs the page it was found on: this company has no website, so add --{k}-source URL "
                     "(or --source URL)")
    if val(a.email) and not clean_email(a.email):
        print("NOTE the email is a role mailbox (e.g. careers@, ir@) or not usable: it is saved but will not be listed "
              "or scored; look for a sales or enquiry address instead: " + a.email)
    if val(a.contact) and not contact_ok(a.contact, {norm(val(listing.get("map_name")) or a.company)}):
        print("NOTE the contact is not a named person with a job title: it is saved but will not be listed or scored: "
              + a.contact)
    path = os.path.join(a.run, "deep.csv")
    rows = [r for r in read_csv(path) if r["company"] != a.company]
    new = {k: (getattr(a, k, None) or "") for k in DEEP_COLS}
    new["website_checked"] = "yes"
    new["maps_site_not_own"] = "yes" if a.maps_site_not_own else ""
    new["website_identity_checked"] = "yes" if a.website_is_own else ""
    new["sources"] = "\n".join(a.source or [])
    new["collected"] = datetime.date.today().isoformat()
    rows.append(new)
    write_csv(path, rows, DEEP_COLS)
    if a.blocked:
        with open(os.path.join(a.run, "blocked.txt"), "a", encoding="utf-8") as f:
            for b in a.blocked:
                f.write(b + "\n")
    print("saved:", a.company)


EXCLUDE_CAT = re.compile(r"\b(store|shop|boutique|jewel\w*|supermarket|bakery|restaurant|cafe|coffee|bar|school|"
                         r"kindergarten)\b", re.I)
NEVER_CAT = re.compile(r"\b(hotel|hostel|motel|resort|serviced apartment|lodging|guest ?house|venue|banquet hall|function room|"
                       r"executive suite|gym|fitness|yoga|pilates|personal trainer|martial arts|beauty|salon|spa|"
                       r"massage|atm|pharmacy|drugstore|clinic|hospital|temple|church|mosque|place of worship|"
                       r"coworking|co-working|shared office|serviced office|virtual office|business cent(er|re)|"
                       r"corporate secretar\w*|bookkeeping|government office|office space rental|shopping mall|bus stop|"
                       r"subway station|train station|metro station|train line|railway|post office|bowling|observation deck|"
                       r"art gallery|museum|tourist information|currency exchange|medical cent(er|re)|diagnostic|psycholog\w*|university|"
                       r"physical therap\w*|physiotherap\w*|rehabilitation|chiropract\w*|obstetric\w*|gyn(a)?ecolog\w*|"
                       r"ophthalmolog\w*|optometr\w*|optician|dentist|dental|orthodont\w*|dermatolog\w*|p(a)?ediatric\w*|"
                       r"cardiolog\w*|oncolog\w*|orthop(a)?edic\w*|surgeon|physician|doctor|medical (clinic|laboratory|spa)|"
                       r"tuition|tutor\w*|tutoring|state office|ministry|"
                       r"condominium|apartment|residential|park|repair service|vending machine)\b", re.I)
# a hotel's own Google Maps category in Chinese, e.g. 香港示例酒店 (a category that ends with the word hotel or inn)
CJK_LODGING = re.compile(r"(酒店|飯店|饭店|旅館|旅馆|賓館|宾馆|民宿|度假村|青年旅舍|客棧|客栈)$")
# hotels, transport stops and bare building names, recognised by the name (Google Maps often gives them no category)
NEVER_NAME = re.compile(r"\b(hotel|hostel|motel|resort|inn|suites|parksuites|serviced apartments?|capsule|clinic|hilton|marriott|"
                        r"hyatt|sheraton|westin|pullman|novotel|ibis|intercontinental|four seasons|shangri-la|"
                        r"mandarin oriental|ritz-carlton|conrad|pk|park)\b", re.I)
STOP_NAME = re.compile(r"\b(stn|station|bus stop|bus interchange|exit \d+)\b|^opp\b", re.I)
COUNTER_NAME = re.compile(r"\b((service|drop-?off|pick-?up|collection|parcel) point|post office)\b", re.I)
COUNTER_CAT = re.compile(r"logistics|shipping|courier|delivery|mail|post", re.I)
STOP_CAT = re.compile(r"\b(transport\w*|transit|station|stop|train|bus|rail\w*)\b", re.I)
BARE_BUILDING = re.compile(r"^[\w@&' .-]*\b(building|tower|towers|centre|center|plaza|mall|point|house|square|"
                           r"great world)(\s+([ivx]+|\d+))?$", re.I)
WEDDING_CAT = re.compile(r"wedding|bridal|bride|marriage|gown", re.I)
KEEP_CAT = re.compile(r"training|academy|institute|centre for|business school|consult|association|chamber|management company|agency", re.I)
KEEP_NAME = re.compile(r"training|academy|institute|consult", re.I)
ORG_CAT = re.compile(r"chamber|association|organi[sz]ation|council|society|federation|club|networking|guild|union|institute", re.I)
NOT_SITE = re.compile(r"(^|//|\.)(facebook|instagram|linkedin|twitter|x|youtube|tiktok|yelp|yellowpages|sgpbusiness|recordowl|"
                      r"opengovsg|lawguidesingapore|companieshouse|bizfile)\.[a-z.]+(/|$)|\.gov(\.[a-z]{2})?(/|$)", re.I)
BAD_EMAIL = re.compile(r"^(pv|drugsafety|safety|pharmacovigilance|careers?|jobs?|recruit\w*|privacy|noreply|no-reply|"
                       r"donotreply|complaints?|investors?|ir|dpo|abuse|webmaster)[._@-]|[a-z](19|20)\d\d@", re.I)


URL_OK = re.compile(r"^https?://[a-z0-9-]+(\.[a-z0-9-]+)*\.[a-z]{2,}(:\d+)?([/?#]\S*)?$", re.I)
SITE_OK = re.compile(r"^(https?://)?(www\.)?[a-z0-9-]+(\.[a-z0-9-]+)*\.[a-z]{2,}(:\d+)?([/?#]\S*)?$", re.I)


def url_ok(u):
    """A source must be a real web address (http or https); "None", "Not found" or other text is not a source."""
    return bool(URL_OK.match(val(u)))


GENERIC_WORDS = set("""pte ltd limited llp llc inc corp corporation company group holdings holding international intl
global world asia pacific singapore services service solutions the and for travel tours tour consulting consultants
consultancy law legal events event wedding weddings bridal logistics management associates partners agency trading
enterprise enterprises chamber commerce business association society institute centre center office
hong kong""".split())


LISTING_PATH = re.compile(r"(^|/)([^/]*\d{3,}[^/]*|listings?|directory|directories|compan(y|ies)|business(es)?|members?|"
                          r"profiles?|biz|vendors?|suppliers?|agents?|agenc(y|ies)|firms?|organi[sz]ations?|places?|"
                          r"merchants?|entry|entries|details?|lists?|catalogue?s?)(/|$)", re.I)


def own_site(u, c):
    """The company's own website, or "" for a listing page on another site (e.g. a directory): a page counts as
    the company's own unless its address looks like a listing (a long number, or words such as directory, company,
    member, profile) and its domain has no distinctive word or the initials of the company name."""
    u = clean_site(u)
    if not u:
        return ""
    m = re.match(r"^(?:https?://)?([^/?#]+)(.*)$", u)
    host, rest = m.group(1).lower(), re.sub(r"[?#].*$", "", m.group(2)).strip("/")
    if not rest or not LISTING_PATH.search(rest):  # a home page or an ordinary page counts
        return u
    name = re.sub(r"\(.*?\)|\[\d+\]", " ", val(c.get("map_name")) or val(c.get("company")))
    words = [w for w in re.findall(r"[a-z0-9]+", name.lower()) if len(w) >= 3 and w not in GENERIC_WORDS]
    hostkey = re.sub(r"[^a-z0-9]", "", re.sub(r"^www\.", "", host))
    initials = "".join(w[0] for w in re.findall(r"[a-z0-9]+", name.lower())
                       if w not in ("pte", "ltd", "limited", "llp", "llc", "inc", "the", "and", "of"))
    # initials: the whole name, or its first three or more words (e.g. "pnb" for Philippine National Bank ...)
    abbrevs = {initials} | {initials[:k] for k in range(3, len(initials))}
    if any(w in hostkey for w in words) or any(len(x) >= 2 and x in hostkey for x in abbrevs):
        return u
    return ""  # a listing-like address with nothing of the company name in its domain


def raw_site(u):
    """A web address kept as evidence in Sources even when it can never be the company website (e.g. a directory)."""
    v = val(u)
    return v if v and not empty(v) and SITE_OK.match(v) else ""


def same_site(a, b):
    """Two web addresses on the same website (the same host, www ignored), e.g. / and /contact-us/."""
    def host(u):
        m = re.match(r"^(?:https?://)?(?:www\.)?([^/?#]+)", val(u), re.I)
        return m.group(1).lower() if m else ""
    return bool(host(a)) and host(a) == host(b)


def clean_site(u):
    v = val(u)
    return v if v and not empty(v) and SITE_OK.match(v) and not NOT_SITE.search(v) else ""


def clean_email(e):
    parts = [x.strip() for x in re.split(r"[;,\s]+", val(e)) if "@" in x]
    parts = [x for x in parts if not BAD_EMAIL.search(x)]
    return "; ".join(parts[:2])


def site_url(u):
    """A website as a valid web address: a bare domain gets https:// in front. "" when it is not a usable website."""
    v = clean_site(u)
    return v if not v or re.match(r"https?://", v, re.I) else "https://" + v


def contact_ok(contact, own_names=()):
    """Whether a contact is a usable named person: false for nothing found, a bare job title, a team or sales pitch,
    or the company's own name. own_names are normalised company names (see norm)."""
    contact = val(contact)
    if empty(contact):
        return False
    person = norm(re.sub(r"\(.*?\)", "", contact))
    words = re.sub(r"[^\w ]|[\d_]", " ", re.sub(r"\(.*?\)", "", contact).lower()).split()
    title = " ".join(re.findall(r"\((.*?)\)", contact)).strip().lower()
    return not (BAD_CONTACT.search(contact) or TITLE_ONLY.match(contact) or not re.search(r"[^\W\d_]{2,}", contact)
                or (person and person in own_names) or not words or all(w in TITLE_WORDS for w in words)
                or title in ("", "key executive")
                or re.fullmatch(r"[\u4e00-\u9fff]*(经理|总监|主管|部|部门|总裁|董事|主任|助理|秘书|专员|负责人|老板|前台|客服)",
                                re.sub(r"\(.*?\)|\s", "", contact)))


def has_field(d, col, own_names=()):
    """Whether a deep-check really holds an email or contact, judged the way build shows it: "None", "Not found",
    empty, a role mailbox such as careers@ or a job title alone count as nothing."""
    return bool(clean_email(d.get("email"))) if col == "email" else contact_ok(d.get("contact"), own_names)


def fmt_day(d):
    try:
        x = datetime.date.fromisoformat(val(d)[:10])
        return f"{x.day} {MON[x.month - 1]} {x.year}"
    except ValueError:
        return ""


def fmt_date(d):
    m = re.match(r"(\d{4})-(\d{2})", val(d))
    return f"{MON[int(m.group(2)) - 1]} {m.group(1)}" if m else ""


def street_key(addr):
    """'9 Temasek Blvd' and '9 Temasek Boulevard' give the same key: number + street."""
    for p in [x.strip() for x in val(addr).split(",")]:
        m = re.match(r"^(?:no\.?\s*)?(\d+[a-z]?)\s+(.+)$", p, re.I)
        if m:
            words = [ABBR.get(w, w) for w in re.sub(r"[^a-z0-9 ]", " ", m.group(2).lower()).split()]
            cut = next((i for i, w in enumerate(words)
                        if w in ABBR.values() and w not in ("north", "south", "east", "west")), None)
            if cut is not None:
                return m.group(1).lower() + " " + " ".join(words[:cut + 1])
    return ""


def clean_part(p):
    """Drop unit numbers, postal codes, 'Singapore' and a leading street address from one address part."""
    p = re.sub(r"#\s?\S+(\s*(to|&|/)\s*#?\S+)?|\b[a-z]?\d{1,2}-\d{2,4}[a-z]?\b|\(s\)\s*\d{6}|\b\d{5,6}\b", " ", p, flags=re.I)
    p = re.sub(r"^\s*no\.?\s*\d+[a-z]?\b", " ", p, flags=re.I)
    p = re.sub(r"^\s*\d+[a-z]?\s+([a-z.]+\s+){0,3}?(st|street|rd|road|ave|avenue|blvd|boulevard|ln|lane|dr|drive|"
               r"way|link|walk|quay)\b\.?", " ", p, flags=re.I)
    m = re.match(r"^\s*([a-z.]+\s+){0,3}?(street|road|avenue|boulevard|blvd|lane|drive)\b\.?\s+(.+)$", p, re.I)
    if m and len(m.group(3).split()) >= 2 and BUILDING_WORD.search(m.group(3)):
        p = m.group(3)
    p = " ".join(p.split()).strip(" ,.-")
    return "" if re.fullmatch(r"(singapore|s'pore)?", p, re.I) else p


def canon(b):
    """One spelling per building: title case, number words as digits."""
    small = {"of", "and", "at", "the", "de", "&"}
    b = b.title() if b.isupper() else b
    b = re.sub(r"\bCenter\b", "Centre", re.sub(r"\bcenter\b", "centre", b))
    words = [w.capitalize() if w.islower() and w not in small else w for w in b.split()]
    return " ".join(NUMWORD.get(w.lower(), w) if i and words[i - 1].lower() in ("tower", "block") else w
                    for i, w in enumerate(words))


def building_in(addr, company):
    """The building name written in the address: a part that is not the street, unit, postal code or company."""
    parts = [p.strip() for p in val(addr).split(",") if p.strip()]
    cn = set(norm(company).split())
    for raw in parts:
        p = clean_part(raw)
        if not p or NOT_BUILDING.search(p) or re.match(r"^\d", p) or STREET.search(p) or len(p.split()) < 2:
            continue
        pn = set(norm(p).split())
        if all(BUILDING_WORD.fullmatch(w) or w.isdigit() for w in p.split()):  # "Tower 5", "Centre" alone
            continue
        if ORG_WORD.search(p) and not BUILDING_WORD.search(p):  # an organisation, not a building
            continue
        if not pn or pn <= cn or (pn & cn and len(pn & cn) * 2 >= len(pn) and not BUILDING_WORD.search(p)):
            continue
        return canon(p)
    return ""


def variant(b):
    b = re.sub(r"\bcenter\b", "centre", canon(b).lower())
    b = re.sub(r"\bshopping( complex| centre| mall| arcade)?\b", " ", b)
    return tuple(re.sub(r"\b(the|city|building|office)\b", " ", b).split())


def buildings(comps):
    """Building from the address. The name written in a listing's own address is kept; spelling variants
    (e.g. "Suntec City Tower 1", or "Suntec Tower" missing its number) take the name written most often at the
    same street number, street and postal code; a listing with no name written gets that name too."""
    own = {c["company"]: building_in(c["address"], val(c.get("map_name")) or c["company"]) for c in comps}
    def key(addr):
        m = re.findall(r"\b(\d{5,6})\b", val(addr))
        return street_key(addr), (m[-1] if m else "")
    keys = {c["company"]: key(c["address"]) for c in comps}
    postals = defaultdict(Counter)
    for st, pc in keys.values():
        if st and pc:
            postals[st][pc] += 1
    def group(st, pc):
        if st and pc:
            return (st, pc)
        if st and postals[st]:  # no postal code written: the one most used at this street address
            return (st, postals[st].most_common(1)[0][0])
        if pc and not st:  # no street number written: the only street address using this postal code
            hits = {(s2, p2) for s2, p2 in keys.values() if s2 and p2 == pc}
            return hits.pop() if len(hits) == 1 else None
        return None
    groups = defaultdict(Counter)
    for c in comps:
        g = group(*keys[c["company"]])
        if own[c["company"]] and g:
            groups[g][own[c["company"]]] += 1
    tops = {}
    for g, names in groups.items():
        votes, spell = Counter(), defaultdict(Counter)
        for n, k in names.items():
            votes[variant(n)] += k
            spell[variant(n)][n] += k
        for v in sorted(votes, key=len):  # "Suntec Tower" counts for "Suntec Tower 2" if that is the only longer form
            longer = [w for w in votes if len(w) > len(v) and w[:len(v)] == v]
            if len(longer) == 1:
                votes[longer[0]] += votes.pop(v)
        best = max(votes.items(), key=lambda x: (x[1], len(x[0])))[0]
        tops[g] = (best, max(spell[best].items(),
                             key=lambda x: (bool(BUILDING_WORD.search(x[0].split()[-1])), x[1], -len(x[0])))[0])
    out = {}
    for c in comps:
        g = group(*keys[c["company"]])
        tv, top = tops.get(g, ((), ""))
        mine = own[c["company"]]
        if mine and top and mine != top:
            mv = variant(mine)
            if mv == tv or tv[:len(mv)] == mv:
                mine = top
            elif mv[:len(tv)] != tv and top.lower() in val(c["address"]).lower():
                mine = top
            elif not BUILDING_WORD.search(mine) and BUILDING_WORD.search(top) and groups[g][top] >= 2:
                mine = top  # e.g. a coworking space or hotel inside the building most listings name
        out[c["company"]] = mine or top or "None"
    return out


MAP_KEYWORDS = {
    TYPES[0]: "company, office, consulting, law firm, accounting, technology, trading, logistics, bank, pharmaceutical, engineering",
    TYPES[1]: "travel agency, tour operator, corporate travel",
    TYPES[2]: "event management, conference organiser, exhibition organiser, training",
    TYPES[3]: "wedding planner, bridal",
    TYPES[4]: "chamber of commerce, business association, trade association",
}


def maps_check(text, hotel):
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    # a search that was stopped by a verification page and repeated later: the later line replaces the blocked one
    def search_key(line):
        try:
            row = [x.strip().casefold() for x in next(csv.reader([line], skipinitialspace=True))]
        except (csv.Error, StopIteration):
            return None
        return tuple(row[:3]) if len(row) == 4 and row[0] in ("1", "2") else None
    repeated, kept = set(), []
    for line in reversed(lines):
        key = search_key(line)
        if key is not None and line.rsplit(",", 1)[-1].strip().casefold() == "blocked" and key in repeated:
            continue
        if key is not None:
            repeated.add(key)
        kept.append(line)
    lines = kept[::-1]
    issues = []
    def header(name):
        values = [line.split(":", 1)[1].strip() for line in lines if line.lower().startswith(name + ":")]
        if len(values) != 1:
            issues.append("expected one " + name + " line")
            return ""
        return values[0]

    places = {}
    for item in header("places").split(";"):
        direction, _, place = item.partition("=")
        direction = direction.strip().casefold()
        if direction in places:
            issues.append("duplicate direction: " + direction)
        places[direction] = place.strip().casefold()
    if set(places) != {"north", "east", "south", "west"} or len(set(places.values())) != 4 or "" in places.values():
        issues.append("four distinct named places required")
    types = [t.strip() for t in header("types").split("|")]
    expected = set()
    for t in types:
        if t in MAP_KEYWORDS:
            expected.update(MAP_KEYWORDS[t].split(", "))
        else:
            issues.append("missing or unknown customer type")
    counts, visits, blocked_list = {}, defaultdict(list), []
    for line in lines:
        if line.lower().startswith(("places:", "types:", "hotel_link:")):
            continue
        row = [item.strip() for item in next(csv.reader([line], skipinitialspace=True))]
        blocked_search = len(row) == 4 and row[3].casefold() == "blocked"  # a verification page stopped this search
        if len(row) != 4 or row[0] not in ("1", "2") or not (blocked_search or (row[3].isascii() and row[3].isdigit())):
            issues.append("invalid search record: " + line)
            continue
        round_no, keyword, place, number = row
        keyword, place = keyword.casefold(), place.casefold()
        if blocked_search:
            blocked_list.append(f"round {round_no} {keyword} near {place}"
                                + (" (repeat it: with 50 or more results it also needs the four round 2 searches)"
                                   if round_no == "1" else ""))
            number = "0"
        if keyword not in expected:
            issues.append("unexpected keyword: " + keyword)
        if round_no == "1":
            if keyword in counts or place != hotel.strip().casefold():
                issues.append("duplicate round 1 or wrong hotel: " + keyword)
            counts[keyword] = int(number)
        else:
            visits[keyword].append(place)
    for key in sorted(expected - counts.keys()):
        issues.append("missing round 1: " + key)
    for key in counts.keys() | visits.keys():
        required = list(places.values()) if counts.get(key, 0) >= 50 else []
        if Counter(visits[key]) != Counter(required):
            issues.append("wrong round 2 places: " + key)
    problems = "; ".join(dict.fromkeys(issues))
    if blocked_list:  # recorded as blocked: the list of results for them is not known; never hidden by other problems
        text = (f"NOT CONFIRMED: {len(blocked_list)} search(es) were stopped by a verification page and gave no results, "
                "so the list may be incomplete: " + "; ".join(blocked_list))
        if problems:
            text += ". ALSO: " + problems
        return text[:3000]
    return problems[:3000] if problems else "OK"


def cmd_build(a):
    run = a.run
    all_companies = read_companies(run)
    prior_exclusions = read_csv(os.path.join(run, "excluded.csv"))
    if not all_companies and not prior_exclusions:
        progress = Path(run, "_progress.txt")
        if not progress.is_file() or maps_check(progress.read_text(encoding="utf-8-sig"), a.hotel) != "OK":
            sys.exit("Empty company list: record the completed Maps searches before exporting a zero-result run")
    limit = radius_metres(a.radius)
    ident = hotel_identity(run, a.hotel)
    eligible = [c for c in all_companies if set_types(c) and not is_the_hotel(c, ident)]
    comps = [c for c in eligible if within_radius(c, limit)]
    clash = [n for n, k in Counter(c["company"] for c in comps).items() if k > 1]
    if clash:
        sys.exit("companies.csv has different offices saved under the same name: " + "; ".join(clash)
                 + ". Check which deep-check belongs to which office; build stops instead of copying it to both.")
    outside_count = len(eligible) - len(comps)
    eligible_names = {c["company"] for c in comps}
    if a.registry and not glob.glob(os.path.join(a.registry, "*.csv")):
        sys.exit("No CSV files in the registry folder: " + a.registry)
    reg = {r["company"]: r for r in read_csv(os.path.join(run, "registry_match.csv"))} if not a.registry else {}
    reg_used = bool(a.registry) or any(r.get("matched") in ("yes", "pending") for r in reg.values())
    picked = {r["company"] for r in read_csv(os.path.join(run, "to_deepcheck.csv"))}
    deep = {r["company"]: r for r in read_csv(os.path.join(run, "deep.csv"))}
    picked &= eligible_names
    too_many = [n for n, d in deep.items() if val(d.get("web_searches")) not in ("", "0", "1", "2")]
    if too_many:
        sys.exit("At most 2 web searches per company; fix web_searches with the add command for: " + "; ".join(sorted(too_many)))
    today = datetime.date.today()
    this_year = today.year
    collected = f"{today.day} {MON[today.month - 1]} {this_year}"
    # registration numbers found on websites: match them too
    nums = {name: val(deep.get(name, {}).get("website_reg_no")) for name in eligible_names}
    nums = {name: number for name, number in nums.items() if number}
    if a.registry:
        # match every listed company again with the current rules: registry_match.csv may come from an older
        # version (e.g. a name-only match that is no longer confirmed)
        found = match_registry(comps, a.registry, nums)
        reg = {}
        for c in comps:
            comp = c["company"]
            m = found.get(comp)
            if m and m["status_live"] == "other":
                m = None
            if comp in nums and m:  # a registration number on the website decides
                listing_name = norm(val(c.get("map_name")) or comp)
                registered = [m["name"], *val(m.get("former_names")).split("|")]
                if m["method"] != "registration number" or not listing_name \
                        or all(norm(n) != listing_name for n in registered):
                    m = None
            reg[comp] = registry_row(comp, m)
    else:
        cache = read_csv(os.path.join(run, "registry_match.csv"))
        if cache and "pending_reason" not in cache[0] and any(r.get("matched") == "yes" for r in cache):
            sys.exit("registry_match.csv was made by an older version of this skill: run build with --registry "
                     "(or run select again with --registry first)")
        for comp in nums:
            reg[comp] = {"company": comp, "matched": "no"}
    # same registration number at the same postal code = same company: keep one row (other customer types noted);
    # the same company at another address is another office to visit, so it keeps its own row
    groups = defaultdict(list)
    for i, c in enumerate(comps):
        r = reg.get(c["company"], {})
        if r.get("matched") == "yes" and val(r.get("reg_no")):
            location = postal(c["address"]) or addr_key(c["address"])
            if location:
                groups[(r["reg_no"], location)].append(i)
    drop, merged = set(), []
    for key, idx in groups.items():
        if len(idx) < 2:
            continue
        rank = {"registration number": 0, "name + postal code": 1, "name": 2}
        idx.sort(key=lambda i: (rank.get(reg[comps[i]["company"]].get("method"), 9), dist(comps[i]["distance_m"]) or 10**9))
        keep = comps[idx[0]]
        for i in idx[1:]:
            other = comps[i]
            merge_listing(keep, other)  # each row's types were already checked by set_types
            kn, on = norm(val(keep.get("map_name")) or keep["company"]), norm(val(other.get("map_name")) or other["company"])
            rejected = list(dict.fromkeys(rejected_sites(keep, deep.get(keep["company"])) + rejected_sites(other, deep.get(other["company"]))))
            if len(on) > len(kn) and on.startswith(kn):  # the kept name was cut short
                keep["display_name"] = val(other.get("map_name")) or other["company"]
            if other["company"] in deep:
                if keep["company"] not in deep:
                    deep[keep["company"]] = dict(deep[other["company"]])
                else:
                    deep[keep["company"]] = merge_deep(deep[keep["company"]], deep[other["company"]],
                                                       {kn, on})
                if rejected:
                    deep[keep["company"]]["maps_rejected_sites"] = "\n".join(rejected)
                # the rejection belongs to the website it was made for: the flag moved from a merged record
                # must not mark the kept listing's own, different Google Maps website
                deep[keep["company"]]["maps_site_not_own"] = "yes" if raw_site(keep.get("website")) in rejected else ""
            drop.add(i)
            merged.append(f"{other['company']} -> {keep['company']}")
    comps = [c for i, c in enumerate(comps) if i not in drop]
    missing = sorted(p for p in picked - set(deep) if p not in {m.split(' -> ')[0] for m in merged})
    removed, sheets, cnt = [], defaultdict(list), Counter()
    blds = buildings(comps)
    for c in comps:
        name = c["company"]
        r = reg.get(name, {})
        if r.get("live") == "no":
            removed.append(f"{c['type']}: {val(c.get('map_name')) or name} - {r.get('status_text') or 'not live'}")
            continue
        d = deep.get(name)
        isdeep = d is not None
        row = {"Company": val(c.get("display_name")) or val(c.get("map_name")) or name, "Industry": ("" if bad_category(c) else val(c["category"])) or "None",
               "Distance (m)": dist(c["distance_m"]) if dist(c["distance_m"]) is not None else "Not found",
               "Building": blds[name], "Address": "Not found" if empty(c["address"]) else val(c["address"]),
               "Phone": val(c["phone"]) or "None", "Website": own_site(c["website"], c) or "None",
               "Collected on": fmt_day(val((deep.get(name) or {}).get("collected")) or val(c.get("collected"))) or collected}
        src = [f"Company, address, phone: {val(c['place_link'])}"] if val(c.get("place_link")) else []
        checked = yes((deep.get(name) or {}).get("website_checked"))
        if name not in deep:  # not deep-checked: the Google Maps website is shown for sales to look at, not graded
            if raw_site(c["website"]) and not own_site(c["website"], c):
                src.append(f"Not counted as the company website (a page on another site): {raw_site(c['website'])}")
        src += [f"Also listed: {u}" for u in val(c.get("place_link_more")).split("\n") if u]
        # registry columns (all companies)
        if r.get("matched") == "yes":
            row["Reliable"] = "Yes: registry"
            row["Foreign company"] = "Yes: registry" if r["foreign_branch"] == "yes" else "No"
            row["Incorporated"] = fmt_date(r["incorporated"]) or "None"
            if val(r.get("older_since")):
                row["Incorporated"] += f" (older business since {val(r['older_since'])[:4]})"
            src.append(f"Reliable, Foreign company, Incorporated: registry, {r['reg_no']}")
            if val(r.get("activity_code")) or val(r.get("activity_text")):
                src.append(f"Registry activity code (provisional industry): {val(r.get('activity_code'))} "
                           f"{val(r.get('activity_text'))}".strip())
        elif r.get("matched") == "pending":
            row["Reliable"] = "Not deep-checked"
            row["Foreign company"] = row["Incorporated"] = "Unconfirmed"
            src.append(f"Registry name match not confirmed ({val(r.get('pending_reason')) or 'check'}): {val(r.get('reg_no'))}")
        else:
            row["Reliable"] = "Not deep-checked"
            row["Foreign company"] = row["Incorporated"] = "Not in registry" if reg_used else "No registry"
        if isdeep:
            row["Email"] = clean_email(d.get("email")) or "None"  # old runs wrote "Not found" for "nothing found"
            contact = val(d.get("contact")) or "None"
            if not contact_ok(contact, {norm(val(c.get("map_name")) or name)}):
                contact = "None"
            row["Contact"] = contact
            # only a website the deep-check confirmed as the company's own counts (section 3, step 2). A deep-check
            # made by an older version has no confirmation: its websites stay in Sources, marked not confirmed.
            row["Website"] = (clean_site(d.get("website")) if checked else "") or "None"
            maps_site = raw_site(c["website"])
            rejected = rejected_sites(c, d)  # also the websites of listings merged into this one
            maps_rejected = yes(d.get("maps_site_not_own")) or maps_site in rejected
            if maps_site and maps_site != row["Website"] and not (checked and same_site(maps_site, row["Website"]) and not maps_rejected):
                why_not = "not the company's own" if checked and maps_rejected else "not confirmed"
                src.append(f"Google Maps website, {why_not}: {maps_site}")
            for u in rejected:
                if u != maps_site and u != row["Website"]:
                    src.append(f"Google Maps website, not the company's own: {u}")
            if not checked and raw_site(d.get("website")) not in ("", maps_site):
                src.append(f"Website from the deep-check, not confirmed: {raw_site(d.get('website'))}")
            if val(d.get("phone")) and val(d["phone"]) not in row["Phone"]:
                row["Phone"] = val(d["phone"]) if empty(row["Phone"]) else row["Phone"] + "; " + val(d["phone"])
            if r.get("matched") != "yes":
                row["Reliable"] = "Yes: website" if val(d.get("website_address_matches")).lower() == "yes" \
                    and not empty(row["Website"]) else "Unverified"
            if not empty(row["Website"]):
                src.append(f"Website: {row['Website']}")
            # where the email and contact were found: their own source, else --source (a line labelled
            # "Email: URL" counts for the email only), else the company website (section 5, step 4). Only real
            # web addresses count. An email or contact with no source page is shown but not scored.
            found_on = sources_for(d)
            unsourced = set()
            for col in ("Email", "Contact"):
                if empty(row[col]):
                    continue
                own = val(d.get(col.lower() + "_source"))
                if own == UNSOURCED:  # moved from a merged listing without a source page
                    src.append(f"{col}: URL not recorded (not scored)")
                    unsourced.add(col)
                elif url_ok(own):
                    src.append(f"{col}: {own}")
                elif found_on[col]:
                    src += [f"{col}: {u}" for u in found_on[col]]
                elif site_url(row["Website"]):
                    src.append(f"{col}: {site_url(row['Website'])}")
                else:
                    src.append(f"{col}: URL not recorded (not scored)")
                    unsourced.add(col)
            reach = [k for k in ("Website", "Phone", "Email", "Contact") if not empty(row[k]) and k not in unsourced]
            rel_ok = row["Reliable"].startswith("Yes")
            new = bool(re.search(fr"\b({this_year}|{this_year - 1})\b", row["Incorporated"])) and "older" not in row["Incorporated"]
            foreign = row["Foreign company"].startswith("Yes")
            if len(reach) <= 1:
                g = "C"
            elif len(reach) >= 3 and rel_ok and (foreign or new or not reg_used):
                g = "A"
            else:
                g = "B"
            why = ", ".join(reach) or "No contact details"
            why += "; registry OK" if row["Reliable"] == "Yes: registry" else ("; website OK" if rel_ok else "; unverified")
            if foreign:
                why += "; foreign branch"
            if new:
                why += "; newly incorporated"
            if unsourced:
                why += "; " + " and ".join(sorted(x.lower() for x in unsourced)) + " source not recorded"
            row["Grade"], row["Why"] = g, why
            cnt[g] += 1
        else:
            for k in ("Email", "Contact", "Why"):
                row[k] = "Not deep-checked"
            row["Grade"] = "Not deep-checked"
            cnt["Not deep-checked"] += 1
        row["Sources"] = "\n".join(src) or "None"
        row["Customer type"] = c["type"] + (f" (also: {c['also_types']})" if val(c.get("also_types")) else "")
        sheets[c["type"]].append(row)
    # write workbook
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill, Alignment
    wb = Workbook()
    ws = wb.active
    ws.title = "Prospects"
    notes = wb.create_sheet("Delivery notes")
    head_font, fill = Font(bold=True), PatternFill("solid", fgColor="EEEEEE")
    gone = {x.split(": ", 1)[1].rsplit(" - ", 1)[0] for x in removed}
    deep_n = Counter(c["type"] for c in comps if c["company"] in deep
                     and (val(c.get("map_name")) or c["company"]) not in gone)
    allrows = [r for t in TYPES for r in sheets[t]]
    pct = lambda k: f"{round(100 * sum(1 for r in allrows if not empty(r[k])) / max(1, len(allrows)))}%"
    lines = [("What the grades mean", "A, B and C say how easy a company is to reach and how far its details are verified. "
                                      "They do not rank how many room nights or how much revenue it may bring."),
             ("Hotel", a.hotel), ("Radius", a.radius or "Not given"), ("Excel built on", collected),
             ("Phone / website coverage", f"{pct('Phone')} / {pct('Website')}"),
             *([("Addresses without postal code", f"{sum(1 for r in allrows if not postal(r['Address']))} of {len(allrows)}"
                 " (take the full address from each place card)")]
               if any(postal(r["Address"]) for r in allrows) and any(not postal(r["Address"]) for r in allrows) else []),
             *([("Addresses not found", f"{sum(1 for r in allrows if r['Address'] == 'Not found')} of {len(allrows)}"
                 " (Google Maps showed none; kept because the distance comes from the map link)")]
               if any(r["Address"] == "Not found" for r in allrows) else []),
             ("Excluded (do not list)", str(len(prior_exclusions) + len(all_companies) - len(eligible))),
             ("Outside radius or distance unknown", str(outside_count))]
    for extra in ("_progress.txt", "blocked.txt"):
        fp = os.path.join(run, extra)
        if os.path.exists(fp):
            text = open(fp, encoding="utf-8-sig").read().strip()
            if extra == "_progress.txt":
                rounds = Counter(l.split(",")[0].strip() for l in text.splitlines() if re.match(r"^\s*[12]\s*,", l))
                lines.append(("Google Maps searches", f"round 1: {rounds['1']}, round 2: {rounds['2']}"
                              if rounds else "not recorded by round"))
                check = maps_check(text, a.hotel)
                lines.append(("Google Maps check", check))
                if check != "OK":
                    print("WARNING Google Maps check: " + check)
            else:
                lines.append(("Blocked sites", text[:3000] or "None"))
        elif extra == "_progress.txt":
            lines.append(("Google Maps check", "Not checked: missing _progress.txt"))
            print("WARNING Google Maps check: missing _progress.txt")
    for t in TYPES:
        lines.append((t, f"{len(sheets[t])} listed, {deep_n[t]} deep-checked"))
    lines += [("A / B / C", f"A {cnt['A']}, B {cnt['B']}, C {cnt['C']}; not deep-checked {cnt['Not deep-checked']}"),
              ("Registry matched", f"{sum(1 for c in comps if reg.get(c['company'], {}).get('matched') == 'yes')} of {len(comps)}"
               f"; name match not confirmed {sum(1 for c in comps if reg.get(c['company'], {}).get('matched') == 'pending')}"
               if reg_used else "No free registry used"),
              ("Web searches", f"{sum(int(val(d.get('web_searches'))) for d in deep.values() if val(d.get('web_searches')))}"
               + (f"; not recorded for {sum(1 for d in deep.values() if not val(d.get('web_searches')))} companies"
                  if any(not val(d.get('web_searches')) for d in deep.values()) else "")),
              ("Removed (registry not live)", str(len(removed)))]
    lines += [("Removed", x) for x in removed]
    if nums and not a.registry:
        lines.append(("Not matched", "Registration numbers from websites were not checked: build was run without --registry"))
    if missing:
        lines.append(("Not deep-checked although picked", "; ".join(missing)))
    if merged:
        lines.append(("Merged (same registration number)", "; ".join(merged)))
    notes.append(["Item", "Value"])
    for l in lines:
        notes.append(list(l))
    # one list for everything: A first, then B, C, not deep-checked; nearest first within each grade
    order = {"A": 0, "B": 1, "C": 2, "Not deep-checked": 3}
    ws.append(COLS)
    allrows.sort(key=lambda x: (order.get(x["Grade"], 9),
                                x["Distance (m)"] if isinstance(x["Distance (m)"], int) else 1e9))
    for i, r in enumerate(allrows, 1):
        r["No."] = i
        ws.append([r.get(k) if not (r.get(k) is None or str(r.get(k)).strip() == "") else "None" for k in COLS])
    ws.auto_filter.ref = ws.dimensions
    ws.freeze_panes = "C2"
    for sheet in wb.worksheets:  # text from web pages, CSV files and registries is always stored as text
        for row in sheet.iter_rows():
            for cell in row:
                if isinstance(cell.value, str):
                    cell.data_type = "s"
                    if cell.value[:1] in ("=", "+", "-", "@", "\t", "\r"):
                        cell.quotePrefix = True
    for ws in wb.worksheets:
        for cell in ws[1]:
            cell.font, cell.fill = head_font, fill
        for col in ws.columns:
            ws.column_dimensions[col[0].column_letter].width = 18
        for row in ws.iter_rows(min_row=2):
            for cell in row:
                cell.alignment = Alignment(wrap_text=True, vertical="top")
    if os.path.dirname(a.out):
        os.makedirs(os.path.dirname(a.out), exist_ok=True)
    wb.save(a.out)
    print(f"saved {a.out}: A {cnt['A']} B {cnt['B']} C {cnt['C']}, not deep-checked {cnt['Not deep-checked']}, removed {len(removed)}"
          + (f"\nWARNING {len(missing)} picked companies are missing in deep.csv:\n" + "\n".join(missing) if missing else ""))


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(errors="replace")
    except Exception:
        pass
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("select"); s.add_argument("run"); s.add_argument("--registry"); s.add_argument("--per-type", type=int, default=20); s.add_argument("--radius", default="1 km")
    b = sub.add_parser("build"); b.add_argument("run"); b.add_argument("--hotel", required=True); b.add_argument("--out", required=True); b.add_argument("--registry"); b.add_argument("--radius", default="1 km")
    t = sub.add_parser("todo"); t.add_argument("run")
    d = sub.add_parser("add"); d.add_argument("run"); d.add_argument("--company", required=True)
    v = sub.add_parser("v3run", help="v3 run: locate, source-attributed recall, nearest-first selection and deep-check queue")
    v.add_argument("--hotel", required=True); v.add_argument("--country", default="")
    v.add_argument("--city", default=""); v.add_argument("--official-url")
    v.add_argument("--root", required=True); v.add_argument("--band", default="1 km")
    v.add_argument("--cap", type=int, default=200)
    v.add_argument("--recall", choices=["csv", "overture", "none"], default="csv")
    v.add_argument("--premises"); v.add_argument("--whole-range", action="store_true"); v.add_argument("--deepcheck-cap", type=int, default=100)
    v.add_argument("--recall-plan", help="AI-prepared CSV plan before recall")
    v.add_argument("--location-evidence", help="AI-prepared JSON with sourced property evidence")
    v.add_argument("--pilot", action="store_true", help="Limited pilot; cannot receive COMPLETE")
    v.add_argument("--customer-type", action="append", choices=["Corporate accounts", "Travel agencies and groups", "Meetings and exhibitions", "Weddings", "Chambers and associations"])
    for k in DEEP_COLS[1:]:
        if k not in ("sources", "collected", "website_checked", "maps_site_not_own", "website_identity_checked"):
            d.add_argument("--" + k.replace("_", "-"), dest=k)
    d.add_argument("--source", action="append", help="where both the email and contact were found, only if not on the company website")
    d.add_argument("--blocked", action="append", help="a site that would not open; repeat for more")
    d.add_argument("--maps-site-not-own", action="store_true",
                   help="the Google Maps website is not this company's own (a directory, another company's page, "
                        "or it would not open)")
    d.add_argument("--website-is-own", action="store_true",
                   help="the --website address looks like a directory entry, but the page presents itself as this company")
    a = p.parse_args()
    base = Path(__file__).resolve().parents[1]
    for target in (a.run if hasattr(a, "run") else None, getattr(a, "out", None),
                   getattr(a, "root", None), getattr(a, "premises", None),
                   getattr(a, "recall_plan", None), getattr(a, "location_evidence", None)):
        if target:
            resolved = Path(target).resolve()
            if resolved.is_relative_to(base) and not resolved.is_relative_to(base / "_data"):
                p.error("Keep run data and workbooks under the skill's _data folder: " + target)
    if a.cmd == "v3run":
        import v3_pipeline
        data, out = v3_pipeline.run(a.hotel, a.country, a.city, a.official_url, a.root, a.band,
                                    a.cap, a.recall, a.premises, None, a.customer_type or ["Corporate accounts"],
                                    a.recall_plan, a.location_evidence, a.pilot, a.whole_range, a.deepcheck_cap)
        print(json.dumps({"run_dir": out["run_dir"], "queue": out["queue"], "manifest": out["manifest"],
                          "rows": out["rows"], "capped": out["capped"], "excluded": out["excluded"],
                          "pending": out["pending"], "location": out["location"].get("status"),
                          "recall": out["recall"].get("status"), "next": "deepcheck, finalize, validate"},
                         ensure_ascii=False, indent=1))
        sys.exit(0)
    {"select": cmd_select, "build": cmd_build, "todo": cmd_todo, "add": cmd_add}[a.cmd](a)
