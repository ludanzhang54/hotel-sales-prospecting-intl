# Delivery and Schema - v3.3.4

## Final files

Each finalized run produces:

1. An English Excel prospect workbook with `Overview`, `Prospects`, `Evidence` and `Excluded` sheets.
2. An English Word visit guide with hotel/run scope, priority visits, contact details, visit reasons, remaining prospects, pending-location leads and verification notes.
3. Internal run evidence under the run directory. These files are not customer-facing unless specifically requested.

## Candidate and deep-check records

- `candidate_selection.csv` records every eligible premise before the cap, raw distance, selected flag, source provider and source URL.
- `deepcheck_queue.csv` records each selected unique premise once, even if it matches more than one customer type.
- `deepcheck_results.jsonl` stores one validated write-back per selected Premise ID.
- `channel_attempts.csv` records actual recall and per-premise channel attempts; configured profiles alone do not count.
- `prospects_internal.csv` stores raw distance, source metadata, evidence and rating inputs for reproducibility.

## Excel rules

- The 200-row candidate cap is applied after eligibility, deduplication and exact distance filtering, sorted nearest-first by raw distance then stable Premise ID.
- The final displayed list is sorted by grade, score, scale evidence and distance; the candidate-selection record preserves the nearest-first selection decision.
- Missing values are explicit. A missing phone/email/website is not silently replaced by an invented value.
- Formula-like imported text is stored as text.
- All sheets are landscape. The compact Prospects sheet prints over horizontal pages with repeated identification columns, rather than forcing the whole sheet onto one tiny page. Long evidence, scoring reasons and supplementary details stay in Evidence.
- Overview reports actual channel attempts, candidate count, capped count, planned/completed deep checks and limitations.

## Word rules

- If deep-checked A-grade prospects with a specific sourced visit reason and no visit hold exist, show them first.
- If no visit-ready A exists, state that explicitly. B prospects remain in the warm-up/remaining list; held A and provisional rows require verification before a visit. Summarize investigation limitations once; show the full scope and company-specific gaps in Evidence.
- Each priority item includes operating address, distance, contact route, phone, email, website, contact/department and evidence-backed visit reason. Preserve the full address, reason and contact route (including long URLs); allow wrapping rather than truncating or weakening the acceptance comparison.
- Pending-location leads are never graded or assigned a distance.
- Do not write "no demand" when the correct state is "not investigated" or "no public signal found after checking".

## Run status

`validate_run.py` writes `acceptance_result.json` and `acceptance_result.md`:

- `COMPLETE`: all required current-run evidence, selected deep checks and final files passed.
- `PARTIAL`: outputs exist but a documented source/identity/deep-check limitation remains.
- `FAILED`: required evidence is missing, inconsistent or files fail reopening.

Only COMPLETE may be described as a complete delivery. PARTIAL must be described as partial. FAILED must not be presented as completed.

Only public prospecting fields are delivered. Registry details, where useful, belong to the Evidence sheet, not extra prospect-list columns.
