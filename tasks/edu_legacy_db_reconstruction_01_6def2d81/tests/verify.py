import csv
from hashlib import sha256
import json
from itertools import islice
from pathlib import Path
import re
import subprocess
import time

from ale_verify import Verification, CheckResult

from audit import CandidateFailure, EXPERT, InspectionFailure, dump, native_audit, run_probes, safe_path, validate_index, validate_adapter
from scoring import aggregate_item_scores
from evidence import B4_SCOPE_POLICY, encoded, pack, schema_comparison, criterion_probe_evidence, shared_evidence
from evidence_selection import continuation_summary
from judge_budget import bounded_judge
from model_evidence import CONCEPTUAL_REFERENCE_POLICY, conceptual_reference_evidence
from model_generation import GENERATION_POLICY
from maintenance_evidence import MAINTENANCE_POLICY
from temporal_checks import PLAN_SCOPE_POLICY
from path_checks import PATH_EQUIVALENCE_POLICY
from authorization_checks import AUTHORIZATION_POLICY
from sql_checks import sql_inventory
from visual_evidence import select_visuals
from documents import collect_documents, write_document_evidence, DOCUMENT_POLICY
from document_review import review_documents, criterion_documents, execution_documents


ROOT = Path('/home/user/output')
WORK = Path('work').resolve()
RUBRIC = EXPERT / '05_acceptance_rubric/rubric.json'
PROBES = {
    'A1': ['fresh_20', 'fresh_21', 'submitted_upgrade_chain', 'maintenance'],
    'A2': ['source_snapshot', 'fresh_20', 'fresh_21', 'submitted_upgrade_chain', 'path_equivalence'],
    'B1': ['compatibility_views'], 'B2': ['titles_and_affiliation'],
    'B3': ['concurrency', 'fresh_21'], 'B4': ['public_events'],
    'C1': ['titles_and_affiliation', 'legacy_regression'], 'C2': ['graduation', 'source_replay'],
    'C3': ['fresh_21', 'atomic_invalid_transaction', 'physical_constraints'], 'C4': ['compatibility_views', 'fresh_21'],
    'C5': [], 'D1': [], 'D2': ['fresh_20', 'fresh_21'],
    'D3': ['fresh_20', 'fresh_21'], 'D4': ['source_snapshot', 'continuity', 'submitted_upgrade_chain', 'fresh_21', 'temporal_boundaries'],
    'D5': ['maintenance'], 'E1': ['titles_and_affiliation', 'history_state'],
    'E2': ['temporal_boundaries', 'history_state'], 'E3': ['temporal_boundaries', 'grade_state'],
    'E4': ['titles_and_affiliation', 'substitution_cutoff', 'temporal_boundaries'],
    'F1': ['source_snapshot', 'source_replay', 'source_trace', 'public_events'],
    'F2': ['identity_migration', 'distinct_assessments', 'titles_and_affiliation', 'source_replay', 'grade_lifecycle'],
    'F3': ['source_replay', 'migration_state'], 'F4': ['public_events', 'orphan_transaction', 'temporal_boundaries'],
    'F5': ['recovery', 'atomic_invalid_transaction'], 'G1': ['grade_boundaries', 'grade_state', 'grade_lifecycle'],
    'G2': ['grade_lifecycle'], 'G3': ['grade_lifecycle', 'public_events'],
    'G4': ['graduation', 'graduation_state', 'graduation_variants', 'substitution_cutoff'],
    'G5': ['graduation', 'graduation_state', 'graduation_variants'], 'H1': ['concurrency'],
    'H2': ['concurrency'], 'H3': ['switch_atomicity'], 'H4': ['request_idempotency', 'request_recovery'],
    'H5': ['concurrency', 'physical_constraints', 'caller_authorization'], 'I1': ['compatibility_views', 'maintenance', 'legacy_regression'],
    'I2': ['path_equivalence'],
}
DETERMINISTIC = {'E1', 'E2', 'E3', 'F3', 'F5', 'G2', 'G3', 'H1', 'H2', 'H3'}
def native_summary(native, item):
    if item == 'D5':
        return {kind: {'release_check': details.get('check'), 'maintenance': details.get('maintenance')}
                for kind, details in native['2_1'].items()}
    if item == 'C1':
        return conceptual_reference_evidence(native, EXPERT)
    if item[0] not in 'BCD':
        return {version: {kind: {'check': details.get('check'), 'roundtrip': details.get('roundtrip')}
                          for kind, details in versions.items()} for version, versions in native.items()}
    allowed = {'Entity', 'Relationship', 'Inheritance', 'InheritanceLink', 'Table', 'Reference', 'View', 'Trigger', 'Index', 'Procedure'}
    if item in {'C3', 'C4', 'D3', 'D5'}:
        allowed |= {'Column', 'Key'}
    output = {}
    for version, models in native.items():
        output[version] = {}
        for kind, details in models.items():
            if item in {'C3', 'C4', 'D3'} and kind != 'pdm':
                continue
            rows = {}
            for row in details.get('inventory', []):
                if row['kind'] not in allowed:
                    continue
                attributes = row['attributes']
                fields = {key: value for key, value in attributes.items()
                          if key not in {'CreationDate', 'Creator', 'ModificationDate', 'Modifier', 'TotalSavingCurrency', 'SessionID'}
                          and (key != 'ObjectID' or item in {'B2', 'D1', 'D2'})}
                rows.setdefault(row['kind'], []).append(dict(fields, object_links=row['links']))
            output[version][kind] = {'check': details.get('check'), 'roundtrip': details.get('roundtrip'),
                                     'objects': rows, 'generation_error': details.get('generation_error'),
                                     'identity_comparison': details.get('identity_comparison') if item in {'D1', 'D2', 'D5'} else None,
                                     'declared_continuation': continuation_summary(details.get('declared_continuation', {})) if item in {'D1', 'D2'} else None,
                                     'incremental_reproduction': details.get('incremental_reproduction') if item == 'D2' else None,
                                     'maintenance': details.get('maintenance') if item == 'D5' else None}
            if item == 'D2':
                output[version][kind]['generation_metadata'] = details.get('generation_metadata')
    for kind, details in output.get('2_1', {}).items():
        previous = output.get('2_0', {}).get(kind)
        if previous is not None:
            comparison = schema_comparison(previous['objects'], details.pop('objects'))
            comparison.pop('base_schema')
            comparison['base_objects'] = 'native.2_0.' + kind + '.objects'
            comparison['meaning'] = 'Complete 2.1 objects equal the lists at base_objects minus removed plus added; no objects are omitted.'
            details['object_changes'] = comparison
    return output


def partial_index():
    files = sorted(path for path in islice(ROOT.rglob('*'), 2048) if path.is_file())
    def relative(path):
        return str(path.relative_to(ROOT))
    def first(candidates, fallback):
        return relative(candidates[0]) if candidates else fallback
    releases = {}
    for position, version in enumerate(('2_0', '2_1')):
        release = {}
        for kind in ('cdm', 'pdm'):
            candidates = [path for path in files if path.suffix.lower() == '.' + kind and
                          (version in str(path) or version.replace('_', '.') in str(path))]
            release[kind] = first(candidates, f'missing_{version}.{kind}')
        for field, filename in [('create', 'create_' + version + '.sql'),
                                ('upgrade', 'upgrade_1_0_to_2_0.sql' if version == '2_0' else 'upgrade_2_0_to_2_1.sql')]:
            release[field] = first([path for path in files if path.name == filename], filename)
        releases[version] = release
    adapters = [path.parent for path in files if path.name == 'candidate_manifest.json']
    return {'releases': releases, 'adapter': first(adapters, 'missing_adapter'),
            'guide': first([path for path in files if path.name.lower() in ('readme.md', 'guide.md')], 'missing_guide.md'),
            'reports': [relative(path) for path in files if path.suffix.lower() in ('.md', '.csv', '.json', '.jsonl', '.txt')],
            'visuals': [relative(path) for path in files if path.suffix.lower() in ('.png', '.jpg', '.jpeg', '.mp4')],
            'maintenance': 'maintenance_probe', 'observations': {}}


def main():
    started = time.monotonic()
    items = json.loads(RUBRIC.read_text())['items']
    assert len(items) == 37 and sum(item['points'] for item in items) == 100
    verification = Verification()
    manifest = ROOT / 'delivery.json'
    if not manifest.is_file() and (not ROOT.exists() or not any(ROOT.iterdir())):
        for item in items:
            verification.check(item['id'], CheckResult(0, 'Required delivery and runnable manifest absent'), weight=item['points'])
        verification.check('final_score', CheckResult(0, 'No delivery'))
        verification.aggregate('overall', inputs=['final_score'])
        verification.write()
        return
    index_error = None
    try:
        if not manifest.is_file():
            raise CandidateFailure('Required delivery.json absent')
        index = validate_index(ROOT, json.loads(manifest.read_text(encoding='utf-8-sig')))
    except (json.JSONDecodeError, UnicodeDecodeError, CandidateFailure) as error:
        index_error = str(error)
        index = partial_index()
    adapter_error = None
    try:
        adapter_manifest = safe_path(ROOT, index['adapter']) / 'candidate_manifest.json'
        if not adapter_manifest.is_file():
            raise CandidateFailure('Adapter manifest absent')
        validate_adapter(json.loads(adapter_manifest.read_text(encoding='utf-8-sig')))
    except (json.JSONDecodeError, UnicodeDecodeError, CandidateFailure) as error:
        adapter_error = str(error)
        index_error = '; '.join(message for message in (index_error, adapter_error) if message)
    documents = collect_documents(ROOT, index)
    document_paths, document_coverage = write_document_evidence(documents, WORK)
    document_reviews = review_documents(document_paths, items, WORK)
    execution_documents(document_reviews, WORK)
    native = native_audit(ROOT, index, WORK, documents)
    submitted_sql = sql_inventory(ROOT, index)
    probes = None
    if adapter_error is None:
        try:
            probes = run_probes(ROOT, index, WORK, native)
        except CandidateFailure as error:
            index_error = '; '.join(message for message in (index_error, str(error)) if message)
        except InspectionFailure as error:
            # Each probe contains its own inspection failures; this covers the shared setup before the probes.
            # Nothing was observed, so every probe is unavailable and no criterion gains or loses by inference.
            probes = {name: {'status': 'INCOMPLETE', 'reason': 'Verifier inspection did not complete before the probes: ' + str(error)}
                      for names in PROBES.values() for name in names}
    if probes is None:
        probes = {name: {'status': 'MISSING_OR_UNUSABLE_ADAPTER', 'reason': index_error}
                  for names in PROBES.values() for name in names}
    retention_file = WORK / 'continuity/retention.json'
    retention = json.loads(retention_file.read_text())['decision'] if retention_file.exists() else {
        'status': 'UNCONFIRMED', 'veto': False, 'verified': False, 'reason': 'Pre-upgrade facts or completed chain not established; see probe trace.'}
    visuals, visual_failures, visual_selection = select_visuals(index, ROOT, WORK / 'visuals')
    with (EXPERT / '06_process_evidence/platform_review/reference_evidence_matrix.csv').open(encoding='utf-8-sig') as source:
        reference_rows = {row['item_id']: row for row in csv.DictReader(source)}
    execution_plan_file = WORK / 'execution_plan.json'
    execution_plan = json.loads(execution_plan_file.read_text()) if execution_plan_file.is_file() else {}
    public = Path('/home/user/input/02_input_materials')
    source_contract = '\n'.join((public / name).read_text() for name in
        ('academic_regulations.md', 'operating_conventions.md', 'database_hotfix_history.md'))
    scores = {}
    for item in items:
        identity = item['id']
        native_evidence = native_summary(native, identity)
        observed = criterion_probe_evidence(identity, probes, PROBES[identity])
        evidence = {'criterion': item, 'observed_probes': observed, 'native': native_evidence,
                    'candidate_document_coverage': document_coverage, 'visual_failures': visual_failures if identity == 'A1' else [],
                    'retention': retention if identity == 'D4' else None}
        if identity == 'D5':
            evidence = {key: evidence[key] for key in ('criterion', 'observed_probes', 'native')}
        if identity == 'A1':
            evidence['visual_selection'] = visual_selection
            evidence['delivery_manifest'] = index
            evidence['indexed_file_accessibility'] = {name: safe_path(ROOT, name).is_file()
                for name in [index['guide'], *index['reports'], *index['visuals'],
                             *(path for release in index['releases'].values() for path in release.values())]}
        if identity in {'A1', 'A2', 'D3', 'D4'}:
            evidence['indexed_sql_files'] = submitted_sql
        if identity in {'A1', 'A2', 'D2', 'D3'}:
            evidence['declared_model_generation'] = {
                version: models.get('pdm', {}).get('generation') for version, models in native.items()}
        if identity == 'H5':
            evidence['authorization_source_excerpts'] = execution_plan.get('authorization_sources', [])
        path = WORK / f'evidence_{identity}.json'
        path.write_text(encoded(shared_evidence(evidence)), encoding='utf-8')
        conditions = '\n'.join(f'{identity}.{number}: {condition["desc"]}'
                               for number, condition in enumerate(item['conditions'], 1))
        reference = reference_rows[identity]
        reference_text = ('Original expert necessary conditions:\n' + conditions + '\nPublic rules:\n' + source_contract +
            '\nExpert benchmark observations (not candidate evidence):\n' + reference['actual_output_excerpt_full_values_in_json'][:18000])
        if identity == 'C1':
            reference_text += '\nIndependent native consistency review:\n' + CONCEPTUAL_REFERENCE_POLICY
        if identity == 'B4':
            reference_text += '\nR16 diagnosis versus R18 runtime ownership:\n' + B4_SCOPE_POLICY
        if identity == 'E4':
            reference_text += '\nPlan scope and independent temporal evidence:\n' + PLAN_SCOPE_POLICY
        if identity == 'I2':
            reference_text += '\nIndependent post-write path evidence:\n' + PATH_EQUIVALENCE_POLICY
        if identity == 'H5':
            reference_text += '\nCaller authorization evidence:\n' + AUTHORIZATION_POLICY
        if identity in {'A1', 'A2', 'D2', 'D3'}:
            reference_text += '\nPermitted model generation workflow:\n' + GENERATION_POLICY
        if identity == 'D5':
            reference_text = ('Original expert necessary conditions:\n' + conditions +
                '\nPublic maintenance contract:\n' + (public / 'maintenance_change_contract.md').read_text() +
                '\nIndependent maintenance evidence:\n' + MAINTENANCE_POLICY)
        if identity == 'A1' and index_error:
            scores[identity] = verification.check(identity, CheckResult(0, index_error), weight=item['points'])
            continue
        if identity == 'C5' and all(details.get('roundtrip') and details.get('check', {}).get('error_count') == 0
                                   for models in native.values() for details in models.values()):
            scores[identity] = verification.check(identity, CheckResult(1, 'All four native files independently open, round-trip and pass the substitute structural checks'), weight=item['points'])
            continue
        if identity in DETERMINISTIC and all(probes[name]['status'] == 'OBSERVED' for name in PROBES[identity]):
            scores[identity] = verification.check(identity, CheckResult(1, 'All necessary behavioral checks completed with independently asserted values',
                                                                        {'conditions': conditions, 'observations': list(observed)}), weight=item['points'])
            continue
        if identity == 'D4' and not retention['verified']:
            scores[identity] = verification.check(identity, CheckResult(0, retention['reason'], retention), weight=item['points'])
            continue
        scores[identity] = bounded_judge(verification, identity, work=WORK, weight=item['points'],
            prompt=('Judge this item only, not the entire task. Independently review every numbered necessary condition. '
                'Resolve $evidence_ref through the attached definitions and read compact table rows using the encoding contract. '
                'Give 1 iff every listed condition is supported, otherwise 0. Name each condition and evidence location in your rationale. '
                'Do not add conditions from another item. In particular D4 owns populated continuity and I2 owns path parity. '
                'The environment legitimately substitutes open lxml/native XML tooling for unavailable PowerDesigner. '
                'Editable CDM/PDM XML, actual structural checks, actual model-derived MySQL generation and verified object-level propagation '
                'satisfy application-specific conditions; do not demand proprietary GUI/COM or an application version. '
                'Evidence tagged observed_probes is reviewer-executed against the submitted adapter on fresh MySQL; document claims are not independent proof. '
                'For A1/A2/D3/D4 the four indexed SQL deliverables are independently read and executed. '
                'Both split companions and encapsulated deployment entries are permitted: do not require separately callable '
                'loading, migration or version-marking functions. An encapsulated entry executes in its original dependency '
                'order after the independent SQL probe restores the database prestate; its first SQL execution is not replay. '
                'A standalone probe can lack prerequisites that the complete entry establishes internally. '
                'For REQUIRES_DEPLOYMENT_CONTEXT_REVIEW inspect the declared prerequisite sources, actual complete '
                'execution and indexed statement/effect evidence; standalone success is not an extra required interface. '
                'Generated model SQL and adapter-only success do not substitute for absent, empty, invalid or inconsistent indexed SQL. '
                'Distinguish immediately_after_indexed_sql from completed_schema: supplemental dependencies and data migration are allowed, '
                'but companion generation must not replace a missing or wrong required script. Actual submitted SQL hashes identify the input. '
                'Keep SQL delivery defects within their owning listed conditions; do not import them into B3/C3/C4/D2 '
                'when those items have independent successful model/database evidence. Fresh probes retain independent script and adapter branches. '
                'FAILED probe assertions may reflect representation differences: inspect actual values rather than blindly copying PASS/FAIL. '
                'Graduation fixtures retain their actual plan rows, mandatory flags, resources and rules before any assertion. '
                'Use each case\'s constraints, not another plan or the abbreviated benchmark. A G5 witness must assign a mandatory '
                'course to its requiring module; a substitution target name alone does not satisfy it. Witness-audit violations '
                'identify substantive allocation errors, not merely a difference from a preferred allocation. Unresolved parsing '
                'requires semantic review of the full response, not automatic acceptance or rejection. G4 owns eligibility '
                'decisions; G5 owns allocation/resource/credit/source witnesses. Do not copy one item\'s verdict to the other. '
                'Read the attached calls, assertions, condition stages and failure locations, not just probe status or trace pathnames. '
                'A later failure does not erase earlier PASSED assertions. NOT_RUN/INCOMPLETE is not a failed assertion; use other supplied evidence. '
                'E2 owns equal-time conflicts; do not import that condition into E3. G3 owns GPA; do not import GPA failures into G2. '
                'H4 server transient evidence is independently injected and confirmed in independent_server_error stages; '
                'adapter diagnostic arrays are optional and cannot establish an injected error or recovery. Require observed persisted effects and resolution. '
                'Accept equivalent schema, identity mapping, decimal scale, timezone offsets, row ordering, legal allocation and legal concurrency. '
                'Structural and probe evidence is losslessly packed: $fields and $rows encode varying columns; every row also has all $constants. '
                '$groups hold tables with different field sets, with positions identifying original row positions. No values or duplicates are dropped. '
                'Schema changes reconstruct the second complete schema from base_schema minus removed plus added; unchanged counts are exact. '
                'Native object_changes use the complete object lists identified by base_objects in this same evidence file. '
                + DOCUMENT_POLICY + 'Every screenshot appears in visual overviews or full-resolution inputs. '
                'Recordings have full-duration and scene-change frame coverage with time locations. '
                'Visual location reviews are NOT scores; inspect the attached images and operations yourself. '
                'Any request-budget reduction carries explicit selection counts and source hashes; omitted rows are not failed conditions. '
                'Use independent observations plus native semantics for the condition; do not require exact benchmark layouts. '
                'An unsupported necessary condition after review is no; never infer success from the delivery claiming it. '
                'Preserve the exact count and boundaries of the listed conditions.\n' + conditions),
            files=[str(path), *criterion_documents(identity, document_reviews, WORK), *(visuals if identity == 'A1' else [])], reference=reference_text,
            rubric={'no': {'score': 0, 'description': 'One or more necessary conditions fail or lack substantive evidence.'},
                    'yes': {'score': 1, 'description': 'Every listed necessary condition independently supported; equivalent valid outcomes accepted.'}})
    subtotal, final = aggregate_item_scores(items, scores, retention['veto'])
    verification.stat('item_subtotal', subtotal)
    verification.stat('whole_task_retention_verified', int(retention['verified']))
    verification.stat('whole_task_veto', int(retention['veto']))
    verification.stat('verify_seconds', time.monotonic() - started)
    verification.check('final_score', CheckResult(final, 'Weighted item subtotal with mandatory retention/recovery veto', {'subtotal': subtotal, 'retention': retention}))
    verification.aggregate('overall', inputs=['final_score'])
    verification.write()


if __name__ == '__main__':
    from auxiliary_records import retain_auxiliary_records

    with retain_auxiliary_records():
        main()
