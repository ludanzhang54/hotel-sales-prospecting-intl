# Deep-check Evidence JSON Schema (v3.3.4)

Create one JSON file for each `Premise ID` in `deepcheck_queue.csv`. The `run_id` and `premise_id` must match the current run manifest and queue row.

Required top-level fields:

- `run_id`, `premise_id`, `company`
- `status`: `Completed`, `Partial` or `Blocked`
- `collected_on`: ISO date `YYYY-MM-DD`
- `identity_status`, `operating_address`, `industry`, `main_business`
- `scale`: `Large`, `Medium`, `Small` or `Unknown`
- `scale_basis`: one of the allowed substantive bases in `v3_rules.py`, or `unknown`
- `provisional_scale_clue`: boolean
- `public_contact_verified`: boolean
- `verification`: `Two sources agree`, `Single source` or `Needs verification`
- `phone`, `business_messaging`, `email`, `contact_or_department`, `contact_source`, `website`, `website_verified`, `public_enquiry_form`, `preferred_contact_route`, `other_city_offices`, `visit_reason`
- `demand_facts`: list of dated, sourced signals
- `source_records`: field-level evidence list
- `channel_attempts`: actual per-premise searches and page reads

Each `source_records` item:

```json
{
  "field": "operating_address",
  "value": "Verified local operating address, or explicit Not found result",
  "source_url": "https://official-or-public-source.example/page",
  "collected_on": "2026-12-14",
  "source_type": "registry | company_website | tenant_directory | official | local_public_source",
  "note": "What this page actually establishes"
}
```

For a Completed retained-prospect result, source records are required for all of these fields: `identity_status`, `operating_address`, `industry`, `main_business`, `scale`, `phone`, `business_messaging`, `email`, `contact_or_department`, `website`, `demand_signals`, `verification`, `visit_reason`. A field that was not found must still record the source/page checked and the negative result. Never invent values or sources.

Each `demand_facts` item:

```json
{
  "signal": "documented_inbound_local_project",
  "date": "2026-10-02",
  "documented_current": false,
  "announced_future": false,
  "source_url": "https://source.example/evidence"
}
```

Signal names must be from `v3_rules.py`. The program applies 24 months for a corporate new_branch and 12 months for other dated events, with supported current facts as described in SKILL §6.2; expired signals are not scored. A signal without a valid date or source is not scored.

Each `channel_attempts` item:

```json
{
  "purpose": "operating_evidence",
  "provider": "Official business registry",
  "query": "Company legal identity and local operating address",
  "status": "Completed",
  "source_url": "https://registry.example/record",
  "result_count": 1,
  "pages_read": 1,
  "collected_on": "2026-12-14",
  "note": "Premise-specific outcome"
}
```

Purpose values: `discovery`, `premises`, `registry`, `operating_evidence`, `contact`, `demand`. Status values: `Completed`, `No result`, `Blocked`, `Unavailable`, `Not authorized`, `Skipped`. Completed/No result/Blocked attempts need the actual URL. A completed retained-prospect deep-check needs at least one `operating_evidence` attempt and one `contact` attempt. Confirmed exclusions follow the separate exclusion envelope below. The script enforces at most seven attempts and ten page reads per premise.

A Completed retained-prospect result requires confirmed local identity and verified operating address. `Two sources agree` requires two distinct source hosts. `Large` or `Medium` requires a substantive scale basis; branch-only or foreign-registration-only clues do not establish scale. Do not include private hotel account fields. Registry facts are optional source records, not required results or list columns.

If an actual `public_enquiry_form` is provided, include a field-level record for it. A department name alone is not a public contact channel.

## Confirmed exclusion

For a confirmed exclusion, use `status=Completed`, the same run/premise/company identifiers, date, the neutral classification fields shown below, and the `exclusion` object. At least **two field-level source records** are mandatory; one must match the exclusion `basis` and `source_url`. Cite the actual evidence of the former operating premise and the current status or address; do not duplicate or invent a record to reach two. `Two sources agree` still requires two distinct hosts; use `Needs verification` for the neutral classification if not applicable. The confirmed exclusion itself must have no identity/status conflict. A Completed exclusion requires at least one actual per-premise `operating_evidence` attempt with `Completed` or `No result` status; do not require contact/demand searches, grading fields or other non-applicable prospect fields. Do not report a merely registered address elsewhere or a future move as a confirmed exclusion. An effective date must not be in the future; use `confirmed_current=true` only when the current status is confirmed but the date is genuinely unknown. For a move, the verified new address must differ from the former address. Finalization retains the excluded ID, evidence and original deep-check slot. If identity or status conflicts, retain for verification, not confirmed exclusion.

Minimal illustrative move result (fictional names and URLs; replace with actual run values and evidence):

```json
{
  "run_id": "EXAMPLE-RUN",
  "premise_id": "P000001",
  "company": "Example Company",
  "status": "Completed",
  "collected_on": "2026-12-15",
  "scale": "Unknown",
  "scale_basis": "unknown",
  "provisional_scale_clue": false,
  "public_contact_verified": false,
  "verification": "Needs verification",
  "exclusion": {
    "reason": "Moved away",
    "same_entity_and_local_premise": true,
    "conflicting_evidence": false,
    "former_address": "1 Example Road, Old Building",
    "new_address": "2 Example Road, New Building",
    "effective_date": "2026-11-01",
    "basis": "Company notice confirms the local office moved from Old Building to New Building on 1 November 2026.",
    "source_url": "https://company.example/office-move"
  },
  "source_records": [
    {
      "field": "exclusion",
      "value": "Company notice confirms the local office moved from Old Building to New Building on 1 November 2026.",
      "source_url": "https://company.example/office-move",
      "collected_on": "2026-12-15",
      "source_type": "company_website"
    },
    {
      "field": "exclusion",
      "value": "Current directory confirms the same company is at New Building.",
      "source_url": "https://directory.example/current-office",
      "collected_on": "2026-12-15",
      "source_type": "local_public_source"
    }
  ],
  "channel_attempts": [
    {
      "purpose": "operating_evidence",
      "provider": "Company website",
      "query": "Example Company office move and local address",
      "status": "Completed",
      "source_url": "https://company.example/office-move",
      "result_count": 1,
      "pages_read": 1,
      "collected_on": "2026-12-15",
      "note": "Move notice inspected"
    },
    {
      "purpose": "operating_evidence",
      "provider": "Public directory",
      "query": "Example Company current local operating address",
      "status": "Completed",
      "source_url": "https://directory.example/current-office",
      "result_count": 1,
      "pages_read": 1,
      "collected_on": "2026-12-15",
      "note": "Current address corroborated"
    }
  ]
}
```

Use `Ceased operations`, `Deregistered`, or `Excluded customer type` instead of `Moved away` when actually established; `new_address` is required only for a move. The sample omits non-applicable contact, demand and normal-rating fields; do not manufacture them. The evidence intake and acceptance gate both enforce the same two-record minimum.

## v3.3.4 audit controls
- Use `normalized_value` only with genuine supporting source text for semantic categories such as industry and visit reason; a matching normalized label cannot override contrary evidence. Scale evidence must state the supported size, contacts must match the actual published value. For a positive demand source record include `signal` and `event_date` (null for a supported current fact), matching the demand fact. Also log its actual `purpose=demand` attempt at the same URL with `status=Completed`. Use `customer_type` on a demand fact to select its applicable time window. `demand_checks` is a list (JSON) or semicolon-separated string (CLI), using the applicable category keys in `v334_checks.DEMAND_CHECKS`; log only classes actually checked. Zero is not a blocked search.
- `operating_point` is optional when the original building is unchanged. For a changed point use `{"address":"verified operating address","lat":3.1,"lon":101.7,"source_url":"https://source.example/building","precision":"approximate building centroid; licence and attribution"}` with an `operating_point` source record including `normalized_value:[3.1,101.7]`. If not established, withhold a changed premises until its new point is verified. Do not fabricate the point.
- `visit_hold` is an optional source-backed explanation, with a field-level `visit_hold` record of the same value; held prospects must not be priority visits. Do not use this flag to manipulate the score.
- `record-coverage --run ... --input coverage.json` accepts an object containing nonempty lists `searched_areas`, `keywords`, `unsearched_areas`, and a `stop_reason` string. For a fully searched preplanned scope, state exactly what is excluded/unverified, not `all businesses found`. No recorded coverage or incomplete applicable demand checks => PARTIAL, never a complete run.
- `request_input.json`, `selected_initial.csv` and `deepcheck_queue.csv` are original run snapshots; do not edit these or their hashes during finalization. Start a new run when the requested inputs change. Old-schema run files must not be silently upgraded or represented as new research.


## Demand investigation category keys (v3.3.5)
These keys describe searches actually conducted, not positive facts. A fact uses the separate `signal` vocabulary in `v3_rules.py` (e.g. `local_tender` is a fact; `tender` is a search category). Use the union for mixed customer types. Unknown keys are rejected, not silently discarded.

| Customer type | Required investigation categories |
|---|---|
| Corporate accounts | `cross_region`, `new_branch`, `relocation`, `new_opening`, `tender`, `meeting_training` |
| Travel agencies and groups | `new_store`, `new_route`, `tourism_exhibition` |
| Meetings and exhibitions | `local_event_organised`, `tender` |
| Weddings | `wedding_exhibition`, `new_store` |
| Chambers and associations | `association_transition`, `association_event`, `new_committee` |

An explicit local office closure/relocation caution in visit or identity/address evidence without a supported `visit_hold` causes a provisional automatic visit hold and PARTIAL; investigate and record a sourced decision. This keyword safeguard is not a semantic judgment or proof of closure and never changes the score. It can flag positive office openings or moves into a local premise and miss differently worded closures (such as will close, ceased operations or shut down). Manually check the current specific operating location and record source-backed cautions; never rely on absence of the flag as confirmation or reword evidence to bypass it. Positive expansion/relocation demand facts alone do not trigger a hold. A confirmed positive opening remains a demand fact, not an automatic exclusion. For actual no-result demand attempts, identify the site actually searched, query and date; an unrelated information page does not establish a search. Priority visits are A-grade only; B remains a warm-up list. The run schema remains 3.3.4-compatible; regenerated files must pass the current validator.
