"""Country profiles for source selection and address rules (no network, no credentials).

Each profile lists the four functional groups from references/country-sources.md:
(1) discovery, (2) premises/coordinates, (3) operating/industry/demand evidence,
(4) public business contact. A named source is a candidate, not a guarantee that it is
free, exportable or machine-readable. Countries not listed use the generic profile and
must report the data gap instead of inventing a local source.
"""

GENERIC_NOTE = ('No preconfigured profile. Use the official government business registry or data portal, '
                'local chambers/trade associations, business-park or building tenant pages and local-language '
                'corporate sources; verify terms, access and coordinate precision before use. Report the gap.')

COMMON = {
    'map_policy': 'Google Maps: interactive orientation and single identity check only; no bulk export or scraping. '
                  'No Nominatim. Overture optional and only as an unverified discovery clue.',
    'privacy': 'No personal contact data; public business channels only.',
}

PROFILES = {
    'SG': {
        'name': 'Singapore', 'languages': ['English', 'Chinese'], 'postcode': 'SG',
        'address_style': 'Unit/floor, building, street number, street, 6-digit postcode',
        'registry': {'authority': 'ACRA', 'path': 'data.gov.sg ACRA corporate entities open data (monthly, '
                     'alphabetically split CSV collection)', 'identifier': 'UEN', 'activity_code': 'SSIC',
                     'status_field': 'entity_status_description', 'terms': 'Singapore Open Data Licence'},
        'discovery': ['ACRA corporate entities open data (SSIC-filtered)', 'MAS Financial Institutions Directory',
                      'building/industrial-park tenant lists', 'SBF directory'],
        'coordinates': ['Exact building + street + 6-digit postal + unit from official property/tenant pages',
                        'eligible open building points/footprints', 'Wikidata premises point',
                        'OneMap Search requires a token: optional only with prior authorized setup'],
        'evidence': ['ACRA UEN/status/SSIC', 'GeBIZ procurement', 'MyCareersFuture/JobStreet vacancies',
                     'company news and official event pages'],
        'contact': ['local office website Contact page', 'MAS institutional public contact', 'verified switchboard',
                    'published business WhatsApp or enquiry form'],
    },
    'HK': {
        'name': 'Hong Kong', 'languages': ['Traditional Chinese', 'English'], 'postcode': None,
        'address_style': 'Floor/unit, building, street number, street, district; no postcode',
        'registry': {'authority': 'Companies Registry', 'path': 'HK Companies Registry name lookup (verification '
                     'only; particulars paid)', 'identifier': 'Company number', 'activity_code': None,
                     'status_field': 'company status', 'terms': 'Registry terms; no bulk export'},
        'discovery': ['building tenant directories', 'HKMA authorized institutions', 'SFC public register '
                      '(institutions, not individuals)', 'HKTDC directory'],
        'coordinates': ['Building/street/district plus floor/unit from official pages',
                        'HK Address Lookup Service (data.gov.hk) and GeoAddress Finder (check precision/reuse)',
                        'verified building point from an eligible open dataset'],
        'evidence': ['Companies Registry status', 'InvestHK', 'HKTDC', 'public tenders', 'JobsDB',
                     'company news'],
        'contact': ['local office website', 'regulator institutional switchboard', 'public enquiry form'],
    },
    'MO': {
        'name': 'Macau', 'languages': ['Traditional Chinese', 'Portuguese'], 'postcode': None,
        'address_style': 'Floor/unit, building, street, district; no postcode',
        'registry': {'authority': 'Macao SAR commercial registry', 'path': 'commercial registry (check access)',
                     'identifier': 'registration number', 'activity_code': None, 'status_field': 'status',
                     'terms': 'check access'},
        'discovery': ['official trade/investment promotion lists', 'trade/association lists',
                      'commercial-building tenant lists'],
        'coordinates': ['government public-data portal candidates', 'building/street/floor from official pages'],
        'evidence': ['commercial registry status', 'IPIM/trade events', 'employer announcements'],
        'contact': ['company website', 'trade association public business contact'],
    },
    'TW': {
        'name': 'Taiwan', 'languages': ['Traditional Chinese'], 'postcode': None,
        'address_style': 'City/district/road/section/lane/number/floor',
        'registry': {'authority': 'MOEA', 'path': 'findbiz.nat.gov.tw and linked official open data',
                     'identifier': 'UBN', 'activity_code': 'MOEA activity code', 'status_field': 'status',
                     'terms': 'check reuse'},
        'discovery': ['MOEA registration', 'science park and building lists', 'TAITRA'],
        'coordinates': ['government open address/point data candidate (data.gov.tw)',
                        'official property/tenant pages'],
        'evidence': ['MOEA UBN/activity/status', 'TAITRA', 'TaiwanJobs/104', 'public procurement'],
        'contact': ['local company website', 'public corporate LINE', 'enquiry channels'],
    },
    'JP': {
        'name': 'Japan', 'languages': ['Japanese', 'English'], 'postcode': 'JP',
        'address_style': 'Block/lot/building/floor; 3-4 digit postcode',
        'registry': {'authority': 'NTA', 'path': 'Corporate Number regional CSV and search; gBizINFO',
                     'identifier': 'Corporate Number', 'activity_code': 'JSIC (where published)',
                     'status_field': 'registration status', 'terms': 'check terms'},
        'discovery': ['NTA Corporate Number CSV/search', 'official building floor guides', 'gBizINFO',
                      'regional chambers'],
        'coordinates': ['Digital Agency Address Base Registry / ABR Geocoder (check granularity and terms)',
                        'GSI/official building point', 'office floor guide'],
        'evidence': ['NTA legal name/head office', 'gBizINFO', 'JETRO', 'employer vacancies', 'tenders',
                     'event pages'],
        'contact': ['local-language official office page', 'publicly listed corporate phone/form'],
    },
    'GB': {
        'name': 'United Kingdom', 'languages': ['English'], 'postcode': 'GB',
        'address_style': 'Unit/building, street number, street, postcode',
        'registry': {'authority': 'Companies House', 'path': 'free bulk snapshot / data products',
                     'identifier': 'Company number', 'activity_code': 'SIC', 'status_field': 'company status',
                     'terms': 'Open Government Licence v3'},
        'discovery': ['Companies House free bulk snapshot (SIC-filtered)', 'local office/business-park tenants',
                      'Overture optional candidate (validate the area)'],
        'coordinates': ['verified operating site with exact full address', 'eligible building/address data',
                        'ONS postcode centroids: coarse discovery only, never an exact premise'],
        'evidence': ['Companies House SIC/status', 'Contracts Finder', 'Find a Tender', 'Reed', 'chambers'],
        'contact': ['official local website', 'company reception/email/form'],
    },
    'AU': {
        'name': 'Australia', 'languages': ['English'], 'postcode': 'AU',
        'address_style': 'Unit/building, street number, street, 4-digit postcode',
        'registry': {'authority': 'ABR/ASIC', 'path': 'ABN Lookup bulk extract', 'identifier': 'ABN',
                     'activity_code': 'ANZSIC (where published)', 'status_field': 'ABN status',
                     'terms': 'check terms'},
        'discovery': ['ABN Lookup bulk extract', 'chambers', 'business-park directories'],
        'coordinates': ['eligible official G-NAF/address-point data (verify licence and precision)'],
        'evidence': ['ABN status', 'ASIC where permitted', 'SEEK', 'AusTender', 'company news'],
        'contact': ['local website', 'public reception/form'],
    },
    'KR': {
        'name': 'South Korea', 'languages': ['Korean'], 'postcode': 'KR',
        'address_style': 'Road-name address, building/floor, 5-digit postcode',
        'registry': {'authority': 'DART/FSC', 'path': 'DART/OpenDART disclosures (not comprehensive)',
                     'identifier': 'corporate registration number', 'activity_code': 'KSIC (where published)',
                     'status_field': 'status', 'terms': 'keys/access check'},
        'discovery': ['KOTRA', 'industry/tenant directories', 'official public entity services if allowed'],
        'coordinates': ['government road-name address/open-data portal candidates', 'office address/building'],
        'evidence': ['DART', 'JobKorea', 'Saramin', 'KONEPS'],
        'contact': ['local site', 'public business KakaoTalk/form'],
    },
    'MY': {
        'name': 'Malaysia', 'languages': ['English', 'Malay', 'Chinese'], 'postcode': None,
        'address_style': 'Unit, building, street, 5-digit postcode',
        'registry': {'authority': 'SSM', 'path': 'SSM company information (fees; skip paid profiles by default)',
                     'identifier': 'registration number', 'activity_code': 'MSIC', 'status_field': 'status',
                     'terms': 'skip paid by default'},
        'discovery': ['MATRADE directory', 'industrial-park/tenant lists', 'chambers'],
        'coordinates': ['MyGDI Explorer (https://mygdix.mygeoportal.gov.my/; check dataset access/licence)', 'individually checked OpenStreetMap building points with ODbL attribution (https://www.openstreetmap.org/copyright)', 'official building/office address; verify approximate point and source rights'],
        'evidence': ['SSM', 'JobStreet', 'tenders', 'employer pages'],
        'contact': ['company website', 'permitted MATRADE details', 'corporate WhatsApp'],
    },
    'TH': {
        'name': 'Thailand', 'languages': ['Thai', 'English'], 'postcode': None,
        'address_style': 'Building/floor, street, sub-district, district, province, 5-digit postcode',
        'registry': {'authority': 'DBD', 'path': 'DBD public business search if permitted', 'identifier': 'registration number',
                     'activity_code': 'TSIC', 'status_field': 'status', 'terms': 'check access'},
        'discovery': ['DBD', 'BOI', 'industrial-estate tenant lists'],
        'coordinates': ['official government open-data/address candidates', 'building/office page'],
        'evidence': ['DBD', 'BOI', 'Thai chambers', 'JobsDB', 'procurement'],
        'contact': ['local company website', 'corporate LINE/form'],
    },
    'ID': {
        'name': 'Indonesia', 'languages': ['Indonesian', 'English'], 'postcode': None,
        'address_style': 'Building/floor, street, kelurahan, district, city, 5-digit postcode',
        'registry': {'authority': 'AHU', 'path': 'AHU lookup if permitted', 'identifier': 'registration number',
                     'activity_code': 'KBLI', 'status_field': 'status', 'terms': 'check access'},
        'discovery': ['industrial-estate tenant pages', 'chambers', 'business associations'],
        'coordinates': ['government spatial/open-data candidates', 'exact estate/building/office'],
        'evidence': ['AHU', 'JobStreet', 'public procurement', 'employer news'],
        'contact': ['company website', 'corporate WhatsApp/form'],
    },
    'VN': {
        'name': 'Vietnam', 'languages': ['Vietnamese'], 'postcode': None,
        'address_style': 'Building/floor, street, ward, district, province',
        'registry': {'authority': 'National Business Registration Portal', 'path': 'national portal if permitted',
                     'identifier': 'enterprise code', 'activity_code': 'VSIC', 'status_field': 'status',
                     'terms': 'check access'},
        'discovery': ['national business registration portal', 'industrial-park tenants', 'trade directories'],
        'coordinates': ['local government address/open-data candidates', 'verified office/site'],
        'evidence': ['registration and branch tax IDs', 'VietnamWorks', 'chambers', 'procurement'],
        'contact': ['local company website', 'official business contact/form'],
    },
    'PH': {
        'name': 'Philippines', 'languages': ['English', 'Filipino'], 'postcode': None,
        'address_style': 'Unit/floor, building, street, barangay, city, 4-digit postcode',
        'registry': {'authority': 'SEC/DTI', 'path': 'eligible public lookup', 'identifier': 'SEC/DTI number',
                     'activity_code': 'PSIC', 'status_field': 'status', 'terms': 'check access'},
        'discovery': ['PEZA locators/park directories', 'SEC/DTI eligible public lookup', 'chambers'],
        'coordinates': ['official government spatial/open-data candidates', 'business park/building/unit'],
        'evidence': ['SEC vs DTI entity type/status', 'JobStreet', 'PhilGEPS', 'employer news'],
        'contact': ['local company website', 'published institutional switchboard/form'],
    },
    'IN': {
        'name': 'India', 'languages': ['English', 'local languages'], 'postcode': None,
        'address_style': 'Unit/floor, building, plot, street, city, 6-digit PIN',
        'registry': {'authority': 'MCA', 'path': 'MCA public entity data if usable', 'identifier': 'CIN/LLPIN',
                     'activity_code': 'NIC', 'status_field': 'status', 'terms': 'check access'},
        'discovery': ['MCA public entity data', 'SEZ/business-park tenants', 'local chambers'],
        'coordinates': ['official open spatial/address sources candidate', 'office building/plot/unit'],
        'evidence': ['MCA master data', 'Naukri', 'government procurement', 'employer pages'],
        'contact': ['local office website', 'corporate phone/email/form'],
    },
    'US': {
        'name': 'United States', 'languages': ['English', 'Spanish'], 'postcode': 'US',
        'address_style': 'Suite/floor, building, street number, street, city, state, ZIP',
        'registry': {'authority': 'State business registry', 'path': 'eligible state business registration',
                     'identifier': 'state entity ID', 'activity_code': 'NAICS (where published)',
                     'status_field': 'status', 'terms': 'varies by state'},
        'discovery': ['state/city business licences where open', 'local chambers',
                      'economic-development/tenant directories', 'eligible state registration'],
        'coordinates': ['municipal/county/state open address-point data', 'eligible building footprints',
                        'verified actual site'],
        'evidence': ['state registry', 'SEC public filers only', 'SAM.gov', 'Indeed', 'employer news'],
        'contact': ['official local website', 'public company contact/form'],
    },
    'CA': {
        'name': 'Canada', 'languages': ['English', 'French'], 'postcode': 'CA',
        'address_style': 'Suite/building, street number, street, city, province, postal code',
        'registry': {'authority': 'Corporations Canada/provincial', 'path': 'federal/provincial registry if permitted',
                     'identifier': 'corporation number', 'activity_code': 'NAICS', 'status_field': 'status',
                     'terms': 'check access'},
        'discovery': ['Corporations Canada/provincial registry', 'chambers', 'business parks'],
        'coordinates': ['municipal/provincial open address data candidates', 'official tenant/office address'],
        'evidence': ['federal/provincial entity status', 'Job Bank', 'CanadaBuys', 'company announcements'],
        'contact': ['company website', 'local published business phone/form'],
    },
    'AE': {
        'name': 'United Arab Emirates', 'languages': ['Arabic', 'English'], 'postcode': None,
        'address_style': 'Office/floor, building, street, area/emirate; no postcode',
        'registry': {'authority': 'Emirate/free-zone authority', 'path': 'business lookup if permitted',
                     'identifier': 'licence number', 'activity_code': 'licence activity', 'status_field': 'status',
                     'terms': 'check access'},
        'discovery': ['emirate/mainland/free-zone business lookup', 'free-zone tenant lists', 'chambers',
                      'trade directory'],
        'coordinates': ['municipal government geodata candidate', 'specific emirate/free-zone/office building'],
        'evidence': ['relevant licensing authority', 'public events/trade', 'Bayt/employer announcements'],
        'contact': ['local office site', 'public business WhatsApp/phone/form'],
    },
    'EU': {
        'name': 'European Union (generic)', 'languages': ['local language(s)'], 'postcode': None,
        'address_style': 'varies by member state',
        'registry': {'authority': 'National business register', 'path': 'actual national register and open data',
                     'identifier': 'national registration number', 'activity_code': 'national activity code',
                     'status_field': 'status', 'terms': 'varies'},
        'discovery': ['actual national register and open data (e.g. France SIRENE, Germany register portal, '
                      'Italy Registro Imprese, Netherlands KVK subject to terms)', 'tenant/chamber directories'],
        'coordinates': ['actual national/municipal address-point datasets (e.g. France BAN)',
                        'operating location from official pages'],
        'evidence': ['national register/business classification', 'TED and national procurement',
                     'employer careers', 'local chambers'],
        'contact': ['official local company site', 'public business phone/email/form'],
    },
}

ALIASES = {'UK': 'GB', 'EN': 'GB', 'SC': 'GB', 'WL': 'GB', 'NIR': 'GB', 'DE': 'EU', 'FR': 'EU',
           'IT': 'EU', 'NL': 'EU', 'ES': 'EU', 'BE': 'EU', 'AT': 'EU', 'IE': 'EU', 'JP ': 'JP'}


def profile_for(country):
    """Return (profile, configured). Unknown countries get the generic profile, flagged."""
    code = (country or '').strip().upper()
    code = ALIASES.get(code, code)
    if code in PROFILES:
        return dict(PROFILES[code], code=code, configured=True), True
    generic = {'name': code or 'Unspecified country', 'languages': [], 'postcode': None,
               'address_style': 'local conventions; verify the original address',
               'registry': {'authority': 'Unknown', 'path': 'official government registry/data portal to be checked',
                            'identifier': 'Unknown', 'activity_code': 'Unknown', 'status_field': 'Unknown',
                            'terms': 'Unknown'},
               'discovery': ['official government business registry/data portal',
                             'local chamber/trade association', 'business-park/building tenant pages',
                             'local-language corporate sources'],
               'coordinates': ['official property/tenant page', 'eligible official address-point/building data'],
               'evidence': ['official registry/status', 'public procurement', 'local recruitment',
                            'company news'],
               'contact': ['local company website', 'published business phone/form'],
               'code': code, 'configured': False}
    return generic, False


def channel_plan(country):
    """Four functional groups plus explicit gaps, for the run manifest."""
    profile, configured = profile_for(country)
    plan = {
        'country': profile['code'], 'country_name': profile['name'], 'configured': configured,
        'languages': profile['languages'], 'postcode': profile['postcode'],
        'address_style': profile['address_style'], 'registry': profile['registry'],
        'groups': {
            '1_discovery': profile['discovery'],
            '2_premises_coordinates': profile['coordinates'],
            '3_operating_industry_demand': profile['evidence'],
            '4_public_business_contact': profile['contact'],
        },
        'policies': COMMON,
        'gaps': [] if configured else [GENERIC_NOTE],
    }
    return plan
