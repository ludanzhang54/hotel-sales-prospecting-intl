# H06 International Hotel Sales Prospecting v3.3.7

This release adds a real, per-run execution workflow to the v2.13 baseline. Version 3.3.7 is a presentation-only patch to v3.3.6: complete-word scope previews and a separate list for unconfirmed buildings. Building tenant lists are leads, not verified operating premises.

## What this package does

- Accepts a hotel name as the only required user input. The executing AI resolves the hotel, country and verified point; it asks one clarification only if the property remains ambiguous.
- Uses the 18-market country source profiles as discovery guidance. A configured source is not treated as executed; every actual attempt is logged.
- Uses Google Maps interactively for hotel/property orientation and individual checks within its terms. It does not bulk-export Google Maps results, use private endpoints, or require a Maps API key.
- Uses a source-attributed premises CSV for candidate intake. Overture is optional and is not the default.
- Retains the nearest eligible premises first when applying the 200-candidate cap.
- Creates one deep-check queue for up to 100 unique premises across requested customer types.
- Requires field-level source evidence and per-premise channel attempts before deep-check results can be written back.
- Generates Excel and Word only after deep-check write-back and finalization.
- Validates the current run from its own manifest, selection file, channel log, deep-check results and reopened deliverables. It never uses old developer logs as proof of a new run.

## Main commands

Prepare a uniquely named `premises.csv` under `_data/_intake/` (the run folder is created by `v3run`) with columns:

`source_id,name,lat,lon,address,category,source_url,provider,collected_on,coordinate_source`

Then run:

```bash
python scripts/prospects.py v3run --hotel "Hotel Name" --root "_data" --band "1 km" --cap 200 --recall csv --premises "_data/_intake/Hotel_YYYYMMDD_01.csv" --recall-plan "_data/_intake/Hotel_recall_plan.csv"
```

If the automatic resolver is unavailable, the executing AI may supply `--location-evidence` (JSON with name, country, lat, lon, property_url, coordinate_url, address, note, collected_on), verified against published property and coordinate sources; never ask the user for this technical file. Use `--pilot` for deliberately limited samples. COMPLETE means the required steps for the actual band and caps are executed, not a census; optional registry access is not a release gate. `--band "6-10 km"`, `--band "over 5 to 10 km"`, `--band "10 km"` (first 0-5 km), `--whole-range` only on explicit request; `--deepcheck-cap N` for a smaller requested queue. `--country` and `--city` are optional when the resolver can establish them. Add one or more `--customer-type` flags when requested. Default: `Corporate accounts`.

Before any recall search, save the exact plan CSV (purpose,provider,query,required,rationale; required is Yes or No). Execute permitted sources and keep their real results. Supply this CSV to v3run; use plan-recall only for new searches not yet performed. Log the actual attempts:

```bash
python scripts/v3_deepcheck.py plan-recall --run "_data/<run_dir>" --purpose discovery --provider "Local directory" --query "..." --rationale "..."
python scripts/v3_deepcheck.py log-channel --run "_data/<run_dir>" --phase recall --purpose discovery --provider "Local tenant directory" --query "..." --status Completed --source-url "https://..." --result-count 25 --collected-on YYYY-MM-DD
```

For each Premise ID in `deepcheck_queue.csv`, create one evidence JSON and write it back:

```bash
python scripts/v3_deepcheck.py add --run "_data/<run_dir>" --input "_data/<run_dir>/deepcheck/<PremiseID>.json"
```

Only after every selected queue item has a result:

```bash
python scripts/v3_deepcheck.py finalize --run "_data/<run_dir>"
python scripts/validate_run.py --run "_data/<run_dir>"
```

Exit code 0 = COMPLETE; 2 = PARTIAL; 1 = FAILED. Only COMPLETE may be described as a complete delivery. See `../SKILL.md` section 11 and `references/deepcheck-evidence-schema.md` for the exact workflow and evidence schema.

## Important limitations

- Internal hotel account data is outside H06; use public prospecting evidence only.
- The scripts do not perform web research themselves. The executing AI must use permitted country-specific sources, plan each recall query, record actual attempts and write evidence. The run copies and hashes the exact premises CSV it used.
- A cited URL is not proof that the page content supports the claim. The author and independent reviewer must inspect source content.
- Live pilot evidence, when present, is internal under `_data/`; synthetic test results are separate. A deliberately selected limited pilot cannot establish completion of the planned business run. A bounded normal run is not required to establish exhaustive geographic coverage.
- No new API key or paid service is required by the basic workflow.

## Package layout

- `SKILL.md`: complete operating instructions.
- `scripts/`: legacy-compatible tools plus the integrated v3 run, deep-check intake and current-run validator.
- `tests/`: baseline regression tests and v3 integration/negative-control tests.
- `references/`: 18-market source profiles, recall guidance, delivery schema and evidence schema.
- `agents/openai.yaml`: agent metadata.
- `licenses/`: retained upstream license files.


## Current-run execution and acceptance

- `scripts/prospects.py v3run` creates an isolated run from the hotel name and a source-attributed premises CSV; country is optional and resolved by the AI/location step.
- `scripts/v3_deepcheck.py plan-recall` / `log-channel` record the actual recall plan and attempts. `add` writes each completed or partial company investigation back to the current run.
- `scripts/v3_deepcheck.py finalize` creates the English Excel and Word deliverables only after deep-check results have been written.
- `scripts/validate_run.py --run <RUN_DIR>` validates the current run, not historical test logs. It reconciles the workbook and visit guide to the current internal rows, evidence ledger, exclusion ledger and manifest. Status values are `COMPLETE`, `PARTIAL` or `FAILED`.
- The checker has negative controls in `tests/test_v3_integration.py` for altered Excel cells, altered Word content, path escape and Evidence-sheet mismatch.

Run tests from this folder with Python 3.11+:

```text
python -m pip install pytest pytest-subtests
python -m pytest -q tests
python -m unittest discover -s tests -p "test_open_places.py"
python -m unittest discover -s tests -p "test_premise_fields.py"
python tests/test_regression.py
python tests/test_website_sweep.py
```

`_data/` is internal run data and is excluded from the release package.
