# v3.3.2 Implementation and Test Map

This is the integrated v3.3.7 workflow, based on v3.3.6.

## Runtime sequence

1. `scripts/prospects.py v3run` resolves the hotel, reads a source-attributed premises CSV, normalizes/deduplicates/scope-filters candidates, sorts by raw distance, applies the 200 unique-premise cap, and writes the run manifest, candidate-selection record and deep-check queue. It does not create final Excel/Word files.
2. `scripts/v3_deepcheck.py log-channel` records actual recall channel attempts in the current run. Country profiles are plans only.
3. The executing AI researches each selected premise and writes one evidence JSON file per Premise ID. `scripts/v3_deepcheck.py add` validates run ID, queue membership, source records, scale basis, demand facts and per-premise channel attempts before writing back.
4. `scripts/v3_deepcheck.py finalize` refuses to create final files when selected queue results are missing, unless a partial delivery was explicitly requested. It applies `v3_rules.py` and generates Excel/Word.
5. `scripts/validate_run.py` validates only this run's manifest, candidate ranking, channel attempts, deep-check results and reopened final files. It writes `acceptance_result.json` and `acceptance_result.md`.

## Key modules

- `prospects.py`: legacy v2.13 commands plus v3run entry point. Legacy functions are retained for compatibility.
- `v3_pipeline.py`: hotel location, source-attributed premise ingestion, nearest-first cap, unique-premise deep-check queue and run manifest.
- `locate.py`: hotel location and optional country inference; ambiguous properties are not guessed.
- `country_profiles.py`: 18-market channel profiles. A profile is not proof of a live request.
- `v3_rules.py`: rating, signal window, scale evidence, distance and deep-check selection primitives.
- `v3_deepcheck.py`: actual channel logging, evidence write-back, final rating and final document generation.
- `validate_run.py`: current-run acceptance gate; does not inspect historical developer test logs.
- `deliver_v3.py`: Excel and Word renderer.

## Required current-run artifacts

`run_manifest.json`, `recall_clues.json`, `candidate_selection.csv`, `prospects_internal.csv`, `deepcheck_queue.csv`, `deepcheck_results.jsonl`, `channel_attempts.csv`, `excluded.csv`, `pending.csv`, `capped.csv`, `acceptance_result.json`, `acceptance_result.md`, final `.xlsx` and `.docx`.

## Test coverage

- `test_v3_integration.py`: end-to-end synthetic run, nearest-first cap, optional country input, customer-type handling, evidence write-back, current-run validation, missing-evidence negative control, partial status and budget enforcement.
- `test_v3_pipeline.py`, `test_v3_rules.py`, `test_round3_regressions.py`, `test_open_places.py`, `test_premise_fields.py`, `test_v32_rules.py`: focused pipeline/rules/adapter/address regressions.
- `test_regression.py` and `test_website_sweep.py`: legacy regression and website-sweep suites. Their completion status must be reported from the actual current execution; do not copy a previous run's test log into a new run.

## Known limits

- Internal hotel account analysis is not part of H06.
- Country-source profiles need live verification in the relevant market.
- The scripts do not perform web research; the executing AI must search permitted sources and record evidence.
- The validator cannot prove source-page truth. Independent review must inspect source content.


## Integrated workflow and validation

The release includes the integrated `prospects.py` v3run entry, `v3_pipeline.py`, `v3_deepcheck.py`, `deliver_v3.py` and `validate_run.py`. B1 (distance sort before candidate cap), B2 (country optional; resolve from hotel name), B3 (per-premise deep-check writeback and re-rating) and B4 (Skill/CLI alignment) are implemented in the integrated workflow. Review the code and current-run evidence.

The current-run validator was strengthened after author self-check to compare actual Excel cells and IDs to the internal ledger, verify Overview counts, reconcile Evidence/Excluded sheets, inspect Word contents, and reject final-file paths outside the run. Building-group extraction now preserves Singapore MBFC tower numbers. Negative-control tests cover altered Excel, Word, Evidence and path-escape cases.

Version 3.3.7 preserves the v3.3.6 business workflow with presentation-only corrections. Historical tests do not certify a new business run. A representative bounded market run remains separate from offline evidence replay; registry access and exhaustive geographic recall are not mandatory gates.
