#!/usr/bin/env python3
"""Run-specific H06 acceptance gate. Never reads historical developer test logs.

Exit codes: 0 = COMPLETE, 2 = PARTIAL (honest deliverables may be shared with limits),
1 = FAILED (do not claim a complete run or release final files).
"""
from __future__ import annotations
import argparse
import csv
import json
import re
import sys
from pathlib import Path
from urllib.parse import urlparse
from openpyxl import load_workbook
from docx import Document
import hashlib
import v3_deepcheck
import v3_pipeline
import v3_rules
import deliver_v3
import v334_checks as checks

CHANNEL_PURPOSES = {'discovery', 'premises', 'registry', 'operating_evidence', 'contact', 'demand'}
VALID_CHANNEL_STATUS = {'Completed', 'No result', 'Blocked', 'Unavailable', 'Not authorized', 'Skipped'}
PLACEHOLDERS = {'', 'unknown', 'none', 'not found', 'not available', 'not published', 'not applicable'}


def read_csv(path):
    p = Path(path)
    if not p.exists():
        return None
    with p.open(encoding='utf-8-sig', newline='') as f:
        return list(csv.DictReader(f))


def valid_url(value):
    try:
        u = urlparse(str(value or '').strip())
        return u.scheme in {'http', 'https'} and bool(u.netloc) and '.' in u.netloc
    except Exception:
        return False


def number(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def validate_run(run_dir):
    run = Path(run_dir).resolve()
    base = Path(__file__).resolve().parents[1] / '_data'
    if not run.is_relative_to(base.resolve()):
        return {'status': 'FAILED', 'errors': ['run directory is outside the skill _data folder'], 'partial': []}
    errors, partial = [], []
    manifest_path = run / 'run_manifest.json'
    if not manifest_path.is_file():
        return {'status': 'FAILED', 'errors': ['missing run_manifest.json'], 'partial': []}
    try:
        manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
    except Exception as e:
        return {'status': 'FAILED', 'errors': [f'invalid run_manifest.json: {type(e).__name__}'], 'partial': []}

    if manifest.get('schema_version') != '3.3.4':
        errors.append('unsupported run schema version')
    if not manifest.get('run_id'):
        errors.append('missing run_id')
    hotel = manifest.get('hotel') or {}
    location = manifest.get('location') or {}
    if not hotel.get('name'):
        errors.append('missing hotel name')
    if location.get('status') != 'Located':
        partial.append('hotel location is not verified; no formal distance-based list can be complete')
    if manifest.get('coverage_mode') == 'limited_pilot':
        partial.append('limited pilot: only a deliberately selected sample was investigated')
    for key, filename in [('recall_plan_input','recall_plan_input.csv'), ('location_input','location_input.json')]:
        info = manifest.get(key)
        if info and (info.get('file') != filename or not (run / filename).is_file() or
                     hashlib.sha256((run / filename).read_bytes()).hexdigest() != info.get('sha256')):
            errors.append(f'{key} missing or hash mismatch')
    if manifest.get('location_input') and (run / 'location_input.json').is_file():
        try:
            import locate
            expected = locate.from_evidence(hotel['name'], hotel.get('country',''), json.loads((run / 'location_input.json').read_text(encoding='utf-8'))).as_dict()
            if expected != location:
                errors.append('property evidence does not match manifest location')
        except Exception as exc:
            errors.append(f'invalid property evidence: {exc}')
    if not hotel.get('country'):
        partial.append('hotel country is unresolved; no country-specific channel profile was selected')

    clues_path = run / 'recall_clues.json'
    clues = []
    if not clues_path.is_file():
        errors.append('missing current-run recall_clues.json')
    else:
        try:
            clues = json.loads(clues_path.read_text(encoding='utf-8'))
            if not isinstance(clues, list):
                errors.append('recall_clues.json must contain a list')
                clues = []
        except Exception as e:
            errors.append(f'invalid recall_clues.json: {type(e).__name__}')
            clues = []
    if len(clues) != (manifest.get('counts') or {}).get('recall_clues'):
        errors.append('recall_clues.json count does not match run manifest')
    input_info = manifest.get('premises_input')
    if input_info:
        input_path = run / str(input_info.get('file') or '')
        if not input_path.is_file():
            errors.append('missing copied source-attributed premises input for this run')
        elif hashlib.sha256(input_path.read_bytes()).hexdigest() != input_info.get('sha256'):
            errors.append('premises input SHA-256 does not match the current-run manifest')
    internal = read_csv(run / 'prospects_internal.csv')
    queue = read_csv(run / 'deepcheck_queue.csv')
    selection = read_csv(run / 'candidate_selection.csv')
    attempts = read_csv(run / 'channel_attempts.csv')
    if internal is None:
        errors.append('missing prospects_internal.csv')
        internal = []
    if queue is None:
        errors.append('missing deepcheck_queue.csv')
        queue = []
    if selection is None:
        errors.append('missing candidate_selection.csv')
        selection = []
    if attempts is None:
        errors.append('missing channel_attempts.csv')
        attempts = []

    counts = manifest.get('counts') or {}
    post_excluded = read_csv(run / 'post_deepcheck_excluded.csv') or []
    post_ids = {r.get('Premise ID') for r in post_excluded}
    if len(post_ids)!=len(post_excluded) or len(post_ids)!=counts.get('post_deepcheck_excluded',0):
        errors.append('post-deep-check exclusion count/IDs mismatch')
    initial = run / 'selected_initial.csv'
    if not initial.is_file() or hashlib.sha256(initial.read_bytes()).hexdigest()!=manifest.get('selected_initial_sha256'):
        errors.append('initial selection snapshot missing or hash mismatch')
    original_rows = read_csv(initial) or []
    try:
        errors.extend(checks.queue_errors(run, manifest, original_rows, queue))
    except Exception as exc:
        errors.append('cannot validate original queue: ' + str(exc))
    if len(internal) + len(post_ids) != counts.get('selected'):
        errors.append('retained plus confirmed excluded rows do not match original selected count')
    if len(queue) > int(manifest.get('deepcheck_cap',100)):
        errors.append('deep-check queue exceeds requested shared cap')
    if len(queue) != counts.get('deepcheck_planned'):
        errors.append('deepcheck_queue.csv row count does not match run manifest plan')
    if len(selection) != counts.get('candidates_before_cap'):
        errors.append('candidate_selection.csv row count does not match candidates_before_cap')
    plan = read_csv(run / 'recall_plan.csv')
    location_resolved = location.get('status') == 'Located' and bool(hotel.get('country'))
    if location_resolved and plan is None:
        partial.append('no current-run recall_plan.csv: actual source/query plan was not recorded')
        plan = []
    if plan is None:
        plan = []
    if location_resolved and not plan:
        partial.append('current-run recall plan is empty; required search steps cannot be verified')
    if location_resolved:
        planned_purposes = {r.get('purpose') for r in plan if str(r.get('required', 'Yes')).casefold() not in {'no', 'false', '0'}}
        for purpose in ('discovery', 'premises'):
            if purpose not in planned_purposes:
                partial.append(f'recall plan has no required {purpose} query')
    if location_resolved and not manifest.get('recall_plan_input'):
        partial.append('no pre-recall intake plan; cannot establish that the plan preceded discovery')
    if manifest.get('recall_plan_input') and (run / 'recall_plan_input.csv').is_file():
        original_plan = read_csv(run / 'recall_plan_input.csv') or []
        if any(r not in plan for r in original_plan):
            errors.append('original pre-recall plan items were removed or changed')
    plan_keys = [(r.get('purpose'), str(r.get('provider') or '').casefold(), str(r.get('query') or '').casefold()) for r in plan]
    if len(plan_keys) != len(set(plan_keys)):
        errors.append('duplicate recall plan items')
    if len(plan) > 100:
        errors.append('recall plan exceeds the 100-operation cap')

    # Verify that the 200-row cap is nearest-first, after eligibility/dedup/scope.
    selected = [r for r in selection if str(r.get('Selected', '')).casefold() == 'yes']
    capped = [r for r in selection if str(r.get('Selected', '')).casefold() == 'no']
    cap = int(manifest.get('candidate_cap') or 200)
    if len(selected) > cap:
        errors.append('selected candidates exceed candidate cap')
    ranked = sorted(selection, key=lambda r: (number(r.get('Raw distance')) if number(r.get('Raw distance')) is not None else float('inf'),
                                               r.get('Premise ID', '')))
    expected_selected = {r.get('Premise ID') for r in ranked[:cap]}
    actual_selected = {r.get('Premise ID') for r in selected}
    if expected_selected != actual_selected:
        errors.append('candidate cap did not retain the nearest eligible candidates first')
    if len(capped) != counts.get('capped'):
        errors.append('capped candidate count does not match run manifest')

    try:
        scope = v3_pipeline.scope_from_hotel(hotel)
    except (ValueError, TypeError):
        errors.append('invalid actual scope in manifest'); scope = v3_rules.Scope()
    ids = [r.get('Premise ID') for r in internal]
    if len(ids) != len(set(ids)):
        errors.append('duplicate Premise IDs in selected rows')
    if set(ids) & post_ids or actual_selected != set(ids) | post_ids:
        errors.append('prospects_internal.csv Premise IDs do not match selected candidate_selection.csv IDs')
    selection_by_id = {r.get('Premise ID'): r for r in selection}
    clue_ids = [str(c.get('source_id') or c.get('id') or '') for c in clues if c.get('source_id') or c.get('id')]
    if len(clue_ids) != len(set(clue_ids)):
        errors.append('duplicate source IDs in current-run recall clues')
    clue_by_id = {str(c.get('source_id') or c.get('id') or ''): c for c in clues if c.get('source_id') or c.get('id')}
    for r in internal:
        sel = selection_by_id.get(r.get('Premise ID'))
        if not sel or sel.get('Selected', '').casefold() != 'yes':
            errors.append(f"internal prospect {r.get('Premise ID')} is not selected in candidate_selection.csv")
        elif (sel.get('Company') != r.get('Company') or sel.get('Source ID') != r.get('Source ID')
              or sel.get('Source URL') != r.get('Source URL')):
            errors.append(f"internal prospect {r.get('Premise ID')} does not match its candidate selection/source row")
        clue = clue_by_id.get(str(r.get('Source ID') or ''))
        if not clue:
            errors.append(f"internal prospect {r.get('Premise ID')} has no matching current-run recall clue")
        elif clue.get('name') != r.get('Company') or clue.get('source_url') != r.get('Source URL'):
            errors.append(f"internal prospect {r.get('Premise ID')} does not match its current-run recall clue")
        d = number(r.get('Raw distance'))
        if d is None or not scope.contains(d):
            errors.append(f"invalid/out-of-scope distance for {r.get('Premise ID')}")
        if not valid_url(r.get('Source URL')):
            errors.append(f"missing recall source URL for {r.get('Premise ID')}")

    # The profile is a plan; a run only counts a channel when an actual attempt is recorded.
    optional_keys = {(r.get('purpose'), str(r.get('provider') or '').casefold(), str(r.get('query') or '').casefold()) for r in plan if str(r.get('required','Yes')).casefold() in {'no','false','0'}}
    good_attempts = []
    terminal_recall = []
    for a in attempts:
        if a.get('phase') not in {'recall', 'deepcheck'}:
            errors.append('invalid channel attempt phase')
            continue
        if a.get('purpose') not in CHANNEL_PURPOSES or a.get('status') not in VALID_CHANNEL_STATUS:
            errors.append('invalid channel attempt row')
            continue
        if checks.unknown_demand_checks(a): errors.append('unrecognised demand_checks: '+', '.join(checks.unknown_demand_checks(a)))
        optional = a.get('phase') == 'recall' and (a.get('purpose'), str(a.get('provider') or '').casefold(), str(a.get('query') or '').casefold()) in optional_keys
        if a.get('status') in {'Completed', 'No result', 'Blocked'}:
            if not valid_url(a.get('source_url')):
                errors.append(f"channel attempt has no valid source URL: {a.get('provider')}")
            else:
                good_attempts.append(a)
                if a.get('phase') == 'recall' and a.get('status') in {'Completed', 'No result'}:
                    terminal_recall.append(a)
                if a.get('status') == 'Blocked' and not optional and a.get('phase') == 'recall':
                    partial.append(f"channel {a.get('provider')} was blocked; coverage is limited")
        else:
            if not str(a.get('note') or '').strip():
                partial.append(f"channel {a.get('provider')} was unavailable/not authorized without an explanatory note")
            elif not optional and a.get('phase') == 'recall':
                partial.append(f"channel {a.get('provider')} status is {a.get('status')}")
    recall_attempts = [a for a in good_attempts if a.get('phase') == 'recall']
    deep_attempts = [a for a in good_attempts if a.get('phase') == 'deepcheck']
    actual_recall_keys = {(a.get('purpose'), str(a.get('provider') or '').casefold(), str(a.get('query') or '').casefold()) for a in attempts if a.get('phase') == 'recall'}
    for item in plan:
        key = (item.get('purpose'), str(item.get('provider') or '').casefold(), str(item.get('query') or '').casefold())
        if key not in actual_recall_keys and str(item.get('required', 'Yes')).casefold() not in {'no', 'false', '0'}:
            partial.append(f"required planned recall query was not executed: {item.get('provider')} / {item.get('query')}")
    attempt_key_counts = {}
    for a in attempts:
        if a.get('phase') == 'recall':
            key = (a.get('purpose'), str(a.get('provider') or '').casefold(), str(a.get('query') or '').casefold())
            attempt_key_counts[key] = attempt_key_counts.get(key, 0) + 1
            if key not in set(plan_keys):
                errors.append(f"recall attempt was not in the recorded plan: {a.get('provider')} / {a.get('query')}")
    if any(n > 1 for n in attempt_key_counts.values()):
        errors.append('a planned recall operation was logged more than once; use a distinct page/cursor query key')
    if len([a for a in attempts if a.get('phase') == 'recall']) > 100:
        errors.append('recall operation cap exceeded (maximum 100)')
    if location_resolved:
        for purpose in ('discovery', 'premises'):
            if not any(a.get('purpose') == purpose and a.get('status') in {'Completed', 'No result'} for a in recall_attempts):
                partial.append(f'no successful or true-zero recall {purpose} source attempt is recorded; blocked/configured sources do not count')
    for purpose in ('operating_evidence', 'contact'):
        if queue and not (purpose=='contact' and {q.get('Premise ID') for q in queue} <= post_ids) and not any(a.get('purpose') == purpose and a.get('status') in {'Completed', 'No result'} for a in deep_attempts):
            partial.append(f'no actual per-premise deep-check {purpose} source attempt is recorded')
    by_premise_attempts = {}
    for a in attempts:
        if a.get('phase') == 'deepcheck':
            by_premise_attempts.setdefault(a.get('premise_id'), 0)
            by_premise_attempts[a.get('premise_id')] += 1
    for pid, count in by_premise_attempts.items():
        if count > 7:
            errors.append(f'deep-check query cap exceeded for {pid}')
        page_total = 0
        for a in attempts:
            if a.get('phase') == 'deepcheck' and a.get('premise_id') == pid:
                try:
                    page_total += int(a.get('pages_read') or 0)
                except (TypeError, ValueError):
                    errors.append(f'invalid pages_read count for {pid}')
        if page_total > 10:
            errors.append(f'deep-check page-read cap exceeded for {pid}')
    coverage_text, coverage_issues = checks.scope_coverage(run, manifest, attempts)
    if location_resolved: partial.extend(coverage_issues)
    if not attempts and location_resolved:
        partial.append('no current-run channel attempts recorded; no source coverage can be claimed')

    result_path = run / 'deepcheck_results.jsonl'
    results = []
    if result_path.is_file():
        for line_no, line in enumerate(result_path.read_text(encoding='utf-8').splitlines(), 1):
            if not line.strip():
                continue
            try:
                results.append(json.loads(line))
            except Exception:
                errors.append(f'invalid deepcheck_results.jsonl line {line_no}')
    else:
        if queue:
            errors.append('missing deepcheck_results.jsonl for planned deep checks')
    result_ids = [r.get('premise_id') for r in results]
    if len(result_ids) != len(set(result_ids)):
        errors.append('duplicate deep-check result Premise IDs')
    queue_ids = {r.get('Premise ID') for r in queue}
    result_set = set(result_ids)
    missing = queue_ids - result_set
    extra = result_set - queue_ids
    if missing:
        if manifest.get('allow_partial_delivery'):
            partial.append('selected deep-checks not executed: ' + ', '.join(sorted(missing)))
        else:
            errors.append('selected deep-checks not executed: ' + ', '.join(sorted(missing)))
    if extra:
        errors.append('deep-check results exist for IDs not in this run queue: ' + ', '.join(sorted(extra)))
    expected_post = {}
    completed = 0
    for r in results:
        if r.get('run_id') != manifest.get('run_id'):
            errors.append(f"deep-check {r.get('premise_id')} belongs to a different run_id")
        if r.get('status') == 'Completed':
            completed += 1
        else:
            partial.append(f"deep-check for {r.get('premise_id')} is {r.get('status')}")
        queue_row = next((q for q in queue if q.get('Premise ID') == r.get('premise_id')), None)
        if queue_row:
            for issue in v3_deepcheck._validate_result(r, queue_row, manifest):
                errors.append(f"deep-check {r.get('premise_id')}: {issue}")
        if r.get('exclusion'):
            try:
                ex = v3_deepcheck.exclusion_row(r, v3_deepcheck.date.fromisoformat(r['collected_on'][:10]))
                expected_post[r['premise_id']] = ex
            except (ValueError, TypeError, KeyError) as exc:
                errors.append(f'invalid exclusion: {exc}')
        records = r.get('source_records') or []
        if len(records) < 2:
            errors.append(f"deep-check {r.get('premise_id')} has fewer than two field-level source records")
        premise_attempts = [a for a in attempts if a.get('phase') == 'deepcheck' and a.get('premise_id') == r.get('premise_id')]
        if not r.get('exclusion'):
            if checks.local_visit_caution(r) and not r.get('visit_hold'):
                partial.append(f"{r.get('premise_id')}: possible local closure or relocation requires manual verification")
            types = str(next((x.get('Customer type(s)') for x in original_rows if x.get('Premise ID') == r.get('premise_id')), '') or '').split('; ')
            covered, missing_checks, hosts = checks.demand_coverage(premise_attempts, types)
            if not covered:
                partial.append(f"{r.get('premise_id')}: incomplete demand investigation (missing {sorted(missing_checks)}, sources {hosts})")
            for fact in r.get('demand_facts') or []:
                if fact.get('signal') in v3_rules.EXPLICIT_SIGNALS | v3_rules.POSSIBLE_SIGNALS and not checks.positive_fact_supported(fact, records, premise_attempts):
                    errors.append(f"{r.get('premise_id')}: positive demand fact not linked to actual search and evidence")
        if not premise_attempts:
            errors.append(f"deep-check {r.get('premise_id')} has no per-premise channel execution record")
        for purpose in (('operating_evidence',) if r.get('exclusion') else ('operating_evidence','contact')):
            if not any(a.get('purpose') == purpose and a.get('status') in {'Completed', 'No result'} for a in premise_attempts):
                if r.get('status') == 'Completed':
                    errors.append(f"completed deep-check {r.get('premise_id')} missing {purpose} channel evidence")
                else:
                    partial.append(f"partial deep-check {r.get('premise_id')} missing {purpose} channel attempt")
        for ev in records:
            if not valid_url(ev.get('source_url')) or not ev.get('field') or not ev.get('value'):
                errors.append(f"deep-check {r.get('premise_id')} has incomplete source evidence")
        if r.get('verification') == 'Two sources agree':
            hosts = {urlparse(e.get('source_url', '')).netloc.casefold().removeprefix('www.')
                     for e in records if valid_url(e.get('source_url'))}
            if len(hosts) < 2:
                errors.append(f"Two sources agree claim unsupported for {r.get('premise_id')}")

    try:
        as_of = v3_deepcheck.date.fromisoformat(manifest['rating_as_of'])
        rebuilt, expected_post = v3_deepcheck.rebuild_final_rows(original_rows, queue, results, manifest, as_of, attempts)
        fields = [x for x in deliver_v3.INTERNAL_COLUMNS if x != '_demand_facts']
        def canonical(row):
            return tuple(str(deliver_v3.clean(row.get(k))) for k in fields)
        if [canonical(r) for r in rebuilt] != [canonical(r) for r in internal]:
            errors.append('final prospect rows, scores, reasons, distances or ranking differ from independently rebuilt evidence-based rows')
        if {r.get('Premise ID'):r for r in post_excluded} != expected_post:
            errors.append('post-deep-check exclusion ledger does not match verified results')
        if any(str(r.get('Reason')).startswith('Withheld:') for r in post_excluded):
            partial.append('corrected operating point remains unverified')
        reasons = [checks.norm(r.get('Visit reason')) for r in rebuilt if r.get('Grade')=='A' and r.get('Check status')=='Deep-checked' and checks.supported(r.get('Visit reason'))]
        if any(r.get('Grade')=='A' and r.get('Check status')=='Deep-checked' and not checks.supported(r.get('Visit reason')) for r in rebuilt):
            partial.append('deep-checked A prospect lacks specific sourced visit reason')
        if len(reasons) != len(set(reasons)):
            partial.append('duplicate A visit reasons require specific factual review')
    except Exception as exc:
        errors.append('cannot rebuild evidence-based output: ' + str(exc))
    if len(internal) and not queue:
        errors.append('selected prospects exist but no deep-check queue was generated')
    if len(queue) and not results:
        if manifest.get('allow_partial_delivery'):
            partial.append('no deep-check results were completed for the planned queue; partial delivery only')
        else:
            errors.append('zero deep checks completed despite a non-empty deep-check queue')
    if counts.get('deepcheck_completed', 0) != completed:
        errors.append('manifest deepcheck_completed count does not match current-run results')

    # Final deliverables must belong to this run, reopen successfully, and match its data.
    final_files = manifest.get('final_files') or {}
    def run_file(key):
        value = str(final_files.get(key) or '').strip()
        if not value:
            errors.append(f'missing final {key.upper()} filename in current-run manifest')
            return None
        candidate = (run / value).resolve()
        if not candidate.is_relative_to(run.resolve()):
            errors.append(f'final {key.upper()} path escapes the current run directory')
            return None
        if not candidate.is_file():
            errors.append(f'missing final {key.upper()} deliverable for this run')
            return None
        return candidate

    def text_value(value):
        if value is None:
            return ''
        if isinstance(value, float) and value.is_integer():
            return str(int(value))
        return str(value).strip()

    def cell_matches(actual, expected, header):
        expected = 'Unknown' if expected is None or str(expected).strip() == '' else expected
        if header in {'No.', 'Score', 'Distance (m)'}:
            a, e = number(actual), number(expected)
            if a is not None and e is not None:
                return abs(a - e) <= 1e-9
        return text_value(actual) == text_value(expected)

    xlsx_path = run_file('xlsx')
    docx_path = run_file('docx')
    results = []
    if result_path.is_file():
        for line in result_path.read_text(encoding='utf-8').splitlines():
            if line.strip():
                try:
                    results.append(json.loads(line))
                except Exception:
                    pass
    excluded_rows = read_csv(run / 'excluded.csv') or []
    if any(r not in excluded_rows for r in post_excluded):
        errors.append('confirmed exclusion missing from final exclusion list')
    pending_rows = read_csv(run / 'pending.csv') or []
    expected_evidence = []
    for result in results:
        for item in result.get('source_records') or []:
            expected_evidence.append([result.get('premise_id'), result.get('company'), item.get('field'),
                                      item.get('value'), item.get('source_url'),
                                      item.get('collected_on') or result.get('collected_on'),
                                      item.get('source_type') or 'public source'])

    expected_evidence.extend([[r.get(h) for h in deliver_v3.EVIDENCE_COLUMNS] for r in checks.demand_detail(original_rows,results,attempts)+checks.scope_evidence(run,manifest)+deliver_v3.relocated_evidence(internal)])
    if xlsx_path is not None:
        try:
            wb = load_workbook(xlsx_path, data_only=False)
            required_sheets = {'Overview', 'Prospects', 'Evidence', 'Excluded'}
            if not required_sheets <= set(wb.sheetnames):
                errors.append('Excel missing required sheets')
            if required_sheets <= set(wb.sheetnames):
                # Overview values must describe this run, not a previous workbook.
                overview = {}
                for row in wb['Overview'].iter_rows(min_row=2, values_only=True):
                    if row and row[0] is not None:
                        overview[str(row[0]).strip()] = row[1]
                expected_limits=checks.sales_limits(manifest,queue,results,checks.demand_detail(original_rows,results,attempts),post_excluded)
                actual_limits=[row[1] for row in wb['Overview'].iter_rows(min_row=2,values_only=True) if row[0]=='Scope and limits']
                if actual_limits!=expected_limits: errors.append('Excel business limitations do not match run evidence')
                grades = {g: sum(1 for r in internal if r.get('Grade') == g) for g in ('A', 'B', 'C')}
                deep_done = sum(1 for r in internal if str(r.get('Check status', '')).casefold() == 'deep-checked')
                provisional = len(internal) - deep_done
                expected_overview = {
                    'Run': manifest.get('run_id'),
                    'Hotel': hotel.get('name'),
                    'Search band': hotel.get('band_label'),
                    'Hotel point': location.get('status'),
                    'Discovery coverage': coverage_text,
                    'Verified phone coverage': f"{checks.contact_counts(internal, results)['Phone']} of {len(internal)}" if internal else 'Not applicable',
                    'Verified email coverage': f"{checks.contact_counts(internal, results)['Email']} of {len(internal)}" if internal else 'Not applicable',
                    'Deep-field completeness (checked rows)': f"{sum(checks.supported(r.get(f)) for r in internal if r.get('Check status')=='Deep-checked' for f in deliver_v3.DEEP_FIELDS)} of {deep_done * len(deliver_v3.DEEP_FIELDS)}" if deep_done else 'Not applicable',
                    'Formal prospects': len(internal),
                    'A / B / C': f"A {grades['A']}, B {grades['B']}, C {grades['C']}",
                    'Provisional rows': provisional,
                    'Deep-checked rows': deep_done,
                    'Excluded / withheld': len(excluded_rows),
                    'Pending location': len(pending_rows),
                    'Actual channel attempts': len(attempts),
                }
                for key, expected in expected_overview.items():
                    if key not in overview or text_value(overview.get(key)) != text_value(expected):
                        errors.append(f'Excel Overview value does not match this run: {key}')
                missing_ids = set()
                ws = wb['Prospects']
                headers = [text_value(c.value) for c in ws[1]]
                required_core = {'No.', 'Premise ID', 'Company', 'Grade', 'Distance (m)', 'Operating address'}
                if not required_core <= set(headers):
                    errors.append('Excel Prospects is missing required core columns')
                if ws.max_row - 1 != len(internal):
                    errors.append('Excel Prospects row count does not match current run')
                internal_by_id = {r.get('Premise ID'): r for r in internal}
                actual_ids = []
                for row in ws.iter_rows(min_row=2, values_only=True):
                    record = dict(zip(headers, row))
                    pid = text_value(record.get('Premise ID'))
                    actual_ids.append(pid)
                    expected_row = internal_by_id.get(pid)
                    if expected_row is None:
                        errors.append(f'Excel contains an unknown Premise ID: {pid}')
                        continue
                    if not isinstance(record.get('Distance (m)'), (int,float)):
                        errors.append(f'Excel distance is not numeric for {pid}')
                    for header in headers:
                        if header not in expected_row:
                            errors.append(f'Excel contains an unexpected Prospects column: {header}')
                            break
                        if not cell_matches(record.get(header), expected_row.get(header), header):
                            errors.append(f'Excel Prospects value mismatch for {pid} / {header}')
                            break
                if len(actual_ids) != len(set(actual_ids)):
                    errors.append('Excel Prospects contains duplicate Premise IDs')
                if actual_ids != [text_value(r.get('Premise ID')) for r in internal]:
                    errors.append('Excel Prospects row order/IDs do not match current-run internal rows')
                # Any omitted non-core field must be disclosed as a constant in Overview.
                for header in deliver_v3.PROSPECT_COLUMNS:
                    if header in headers or header in required_core:
                        continue
                    values = {text_value(r.get(header) if r.get(header) not in (None, '') else 'Unknown') for r in internal}
                    # Columns containing only controlled missing-value placeholders are
                    # intentionally suppressed, not treated as meaningful constants.
                    meaningful = {v for v in values if deliver_v3.supported(v)}
                    if not meaningful:
                        continue
                    if len(values) > 1:
                        errors.append(f'Excel omitted a non-constant Prospects field: {header}')
                    elif values:
                        label = f'Omitted constant - {header}'
                        if label not in overview or text_value(overview.get(label)) not in values:
                            errors.append(f'Excel Overview does not disclose omitted constant field: {header}')
                # Evidence rows must match the field-level records used for this run.
                ev = wb['Evidence']
                evidence_headers = [text_value(c.value) for c in ev[1]]
                actual_evidence = [[text_value(v) for v in row] for row in ev.iter_rows(min_row=2, values_only=True)]
                expected_evidence_text = [[text_value(v) for v in row] for row in expected_evidence]
                if evidence_headers != deliver_v3.EVIDENCE_COLUMNS or actual_evidence != expected_evidence_text:
                    errors.append('Excel Evidence sheet does not match current-run deep-check source records')
                # Excluded rows must match the current run's excluded ledger.
                ex = wb['Excluded']
                excluded_headers = [text_value(c.value) for c in ex[1]]
                expected_excluded = [[text_value(r.get(h) or 'Unknown') for h in deliver_v3.EXCLUDED_COLUMNS]
                                     for r in excluded_rows]
                actual_excluded = [[text_value(v) for v in row] for row in ex.iter_rows(min_row=2, values_only=True)]
                if excluded_headers != deliver_v3.EXCLUDED_COLUMNS or actual_excluded != expected_excluded:
                    errors.append('Excel Excluded sheet does not match current-run excluded ledger')
            formulas = [c.coordinate for ws in wb.worksheets for row in ws.iter_rows()
                        for c in row if c.data_type == 'f' or (isinstance(c.value, str) and c.value.startswith('='))]
            if formulas:
                errors.append('Excel contains formula cells')
        except Exception as e:
            errors.append(f'Excel could not be reopened or reconciled: {type(e).__name__}: {e}')
    if docx_path is not None:
        try:
            doc = Document(docx_path)
            text_parts = [p.text for p in doc.paragraphs]
            for table in doc.tables:
                for row in table.rows:
                    text_parts.extend(cell.text for cell in row.cells)
            doc_text = '\n'.join(text_parts)
            for limit in checks.sales_limits(manifest,queue,results,checks.demand_detail(original_rows,results,attempts),post_excluded):
                if limit not in doc_text: errors.append('Word missing business limitation: '+limit)
            if coverage_text not in doc_text:
                errors.append('Word missing actual discovery coverage and stop reason')
            if 'Hotel Visit Guide' not in doc_text:
                errors.append('Word guide missing title')
            if hotel.get('name') and hotel.get('name') not in doc_text:
                errors.append('Word guide missing current hotel name')
            if manifest.get('run_id') and manifest.get('run_id') not in doc_text:
                errors.append('Word guide missing current run ID')
            if internal and 'Priority visits' not in doc_text:
                errors.append('Word guide missing Priority visits section')
            if internal:
                for row in internal:
                    for field in ('Company', 'Grade', 'Distance (m)'):
                        value = text_value(row.get(field))
                        if value and value not in doc_text:
                            errors.append(f'Word guide missing current-run {field}: {row.get("Premise ID")}')
                            break
                priority = deliver_v3.priority_rows(internal)
                for row in priority:
                    for field in ('Operating address', 'Visit reason', 'Preferred contact route'):
                        value = text_value(row.get(field))
                        if value and value not in doc_text:
                            errors.append(f'Word priority section missing {field}: {row.get("Premise ID")}')
                            break
            else:
                empty_reason = manifest.get('empty_reason') or ''
                if empty_reason and empty_reason not in doc_text:
                    errors.append('Word empty-result explanation does not match current-run manifest')
            if pending_rows:
                if 'Pending-location leads' not in doc_text:
                    errors.append('Word guide missing pending-location section')
                for item in pending_rows:
                    if item.get('Company') and item['Company'] not in doc_text:
                        errors.append('Word guide missing a current-run pending lead')
        except Exception as e:
            errors.append(f'Word could not be reopened or reconciled: {type(e).__name__}: {e}')

    if errors:
        status = 'FAILED'
    elif partial:
        status = 'PARTIAL'
    else:
        status = 'COMPLETE'
    return {'status': status, 'errors': errors, 'partial': partial,
            'counts': {'candidates': len(selection), 'selected': len(internal), 'capped': len(capped),
                       'deepcheck_planned': len(queue), 'deepcheck_results': len(results),
                       'deepcheck_completed': completed, 'channel_attempts': len(attempts)},
            'run_id': manifest.get('run_id'), 'hotel': hotel.get('name')}


def write_acceptance(run_dir):
    result = validate_run(run_dir)
    run = Path(run_dir).resolve()
    base = Path(__file__).resolve().parents[1] / '_data'
    if not run.is_relative_to(base.resolve()) or not run.is_dir():
        return result
    (run / 'acceptance_result.json').write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    manifest_path = run / 'run_manifest.json'
    if manifest_path.is_file():
        manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
        manifest['run_status'] = result['status'].casefold()
        manifest['acceptance_result'] = 'acceptance_result.json'
        manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=1), encoding='utf-8')
    lines = [f"# Current-run acceptance: {result['status']}", '',
             f"Run: {result.get('run_id')}", f"Hotel: {result.get('hotel')}", '', '## Counts']
    lines.extend(f"- {k}: {v}" for k, v in result.get('counts', {}).items())
    lines += ['', '## Errors'] + ([f'- {x}' for x in result['errors']] or ['- None'])
    lines += ['', '## Partial limitations'] + ([f'- {x}' for x in result['partial']] or ['- None'])
    (run / 'acceptance_result.md').write_text('\n'.join(lines) + '\n', encoding='utf-8')
    return result


def main():
    p = argparse.ArgumentParser(description='Validate one H06 run from its own evidence and outputs')
    p.add_argument('--run', required=True)
    args = p.parse_args()
    result = write_acceptance(args.run)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    sys.exit(0 if result['status'] == 'COMPLETE' else 2 if result['status'] == 'PARTIAL' else 1)

if __name__ == '__main__':
    main()
