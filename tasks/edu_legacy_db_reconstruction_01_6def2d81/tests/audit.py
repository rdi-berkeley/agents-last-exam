from concurrent.futures import ThreadPoolExecutor
import csv
from decimal import Decimal, DecimalException, InvalidOperation
from hashlib import sha256
import importlib
from functools import lru_cache
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import threading
import time
from uuid import uuid4

import pymysql
from lxml import etree

sys.path.insert(0, '/opt/edu')
import modeltool
from model_evidence import conceptual_graph, generation_metadata, maintenance_models, member_scopes, physical_graph
from scoring import RETENTION_COLUMNS, canonical, retention_decision
from observations import (ACTIVE_CONDITION, AssertionRecorder, ConditionSuite, failed_check, failure_location, incomplete_check,
                          read_call_journal)


EXPERT = Path(__file__).resolve().parent / 'assets/expert'
sys.path.insert(0, str(EXPERT / '05_acceptance_rubric'))
from candidate_evaluate import BATCHES, Candidate, preflight
from fixture_inputs import capacity_variant, write_variant


class CandidateFailure(Exception):
    """Observed candidate behaviour that fails the condition being checked."""


class InspectionFailure(RuntimeError):
    """The verifier's own inspection (tool, checkpoint, process start) could not complete reliably.

    It never establishes a failed or a passed condition; observe_probe records the probe as INCOMPLETE."""


def exited_call_failure(method, call):
    """A candidate entry point that ran to completion and exited non-zero answered the request with a failure."""
    stderr = (call.get('stderr') or '').strip().splitlines()
    last = stderr[-1][-500:] if stderr else 'no stderr'
    return CandidateFailure(f'Candidate entry point exited with status {call["exit_code"]} for method {method}: {last} '
                            f'(full stdout/stderr in candidate_calls.jsonl)')


class Response(dict):
    def __init__(self, *args, location='$', **kwargs):
        super().__init__(*args, **kwargs)
        self.location = location

    def __missing__(self, key):
        raise CandidateFailure(f'Missing candidate response field: {self.location}[{key!r}]')


class ResponseList(list):
    def __init__(self, iterable=(), location='$'):
        super().__init__(iterable)
        self.location = location

    def __getitem__(self, key):
        try:
            return super().__getitem__(key)
        except IndexError as error:
            raise CandidateFailure(f'Missing candidate response array element: {self.location}[{key!r}]') from error


def guard_response(value, location='$'):
    if isinstance(value, dict):
        return Response({name: guard_response(item, f'{location}[{name!r}]')
                         for name, item in value.items()}, location=location)
    if isinstance(value, list):
        return ResponseList((guard_response(item, f'{location}[{number}]')
                             for number, item in enumerate(value)), location=location)
    return value


def dump(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, default=str) + '\n', encoding='utf-8')


def connect(database=None):
    return pymysql.connect(host=os.environ['EDUDB_HOST'], port=int(os.environ['EDUDB_PORT']),
                           user=os.environ['EDUDB_USER'], password=os.environ['EDUDB_PASSWORD'],
                           database=database, charset='utf8mb4', cursorclass=pymysql.cursors.DictCursor,
                           init_command="SET time_zone='+08:00'", autocommit=True)


def database_available():
    with connect() as connection, connection.cursor() as cursor:
        cursor.execute('SELECT 1')


def delivered_database_error(error, context):
    if isinstance(error, (pymysql.ProgrammingError, pymysql.IntegrityError, pymysql.DataError)) or (
            isinstance(error, pymysql.OperationalError) and error.args[0] in
            {1048, 1049, 1050, 1051, 1054, 1060, 1061, 1062, 1064, 1091, 1109, 1136, 1142, 1143, 1146,
             1205, 1213, 1264, 1265, 1292, 1305, 1364, 1366, 1406, 1451, 1452, 1644, 3819}):
        database_available()
        raise CandidateFailure(context + ': ' + str(error)) from error
    raise error


def safe_path(root, relative):
    if not isinstance(relative, str) or not relative or Path(relative).is_absolute() or '..' in Path(relative).parts:
        raise CandidateFailure('Invalid delivery-relative path')
    return root / relative


def validate_index(root, index):
    if not isinstance(index, dict):
        raise CandidateFailure('Delivery index must be an object')
    for key in ('releases', 'adapter', 'guide', 'reports', 'visuals', 'maintenance', 'observations'):
        if key not in index:
            raise CandidateFailure('Missing delivery field: ' + key)
    for name in ('adapter', 'guide', 'maintenance'):
        safe_path(root, index[name])
    for name in ('reports', 'visuals'):
        if not isinstance(index[name], list):
            raise CandidateFailure('Delivery field must be an array: ' + name)
        for relative in index[name]:
            safe_path(root, relative)
    if not isinstance(index['releases'], dict) or not isinstance(index['observations'], dict):
        raise CandidateFailure('Release and observation indexes must be objects')
    for version in ('2_0', '2_1'):
        release = index['releases'].get(version)
        if not isinstance(release, dict):
            raise CandidateFailure('Missing release object: ' + version)
        for kind in ('cdm', 'pdm', 'create', 'upgrade'):
            safe_path(root, release.get(kind))
    for name in ('enrollment', 'grade', 'result'):
        if not isinstance(index['observations'].get(name), str) or not index['observations'][name].strip():
            raise CandidateFailure('Missing independent observation SQL: ' + name)
    return index


def validate_adapter(manifest):
    if (not isinstance(manifest, dict) or not isinstance(manifest.get('command'), list) or not manifest['command']
            or not all(isinstance(word, str) and word for word in manifest['command'])):
        raise CandidateFailure('Adapter command must be a nonempty argv array in an object')
    mapping = manifest.get('id_mappings', {})
    if not isinstance(mapping, dict) or any(not isinstance(value, dict) for value in mapping.values()):
        raise CandidateFailure('Malformed identifier mapping')
    return manifest


def query(database, statement, params=None):
    if not isinstance(statement, str) or not statement.lstrip().upper().startswith(('SELECT ', 'WITH ')):
        raise CandidateFailure('Independent observation must be a read-only SELECT')
    try:
        with connect(database) as connection, connection.cursor() as cursor:
            cursor.execute('SET SESSION MAX_EXECUTION_TIME=5000')
            cursor.execute('START TRANSACTION READ ONLY')
            cursor.execute(statement, params)
            rows = list(cursor.fetchall())
            connection.rollback()
            return rows
    except (pymysql.ProgrammingError, pymysql.IntegrityError) as error:
        delivered_database_error(error, 'Invalid declared observation query')
    except pymysql.OperationalError as error:
        delivered_database_error(error, 'Invalid declared observation query')


class Adapter(Candidate):
    def __init__(self, candidate, public, output, prefix):
        try:
            super().__init__(candidate, public, output, prefix)
            manifest = json.loads((candidate / 'candidate_manifest.json').read_text(encoding='utf-8-sig'))
        except (ValueError, KeyError, TypeError) as error:
            raise CandidateFailure('Invalid candidate manifest: ' + str(error)) from error
        self.id_mappings = manifest.get('id_mappings', {})
        if not isinstance(self.id_mappings, dict) or any(not isinstance(value, dict) for value in self.id_mappings.values()):
            raise CandidateFailure('Invalid candidate identity mappings')

    def snapshot(self, database):
        try:
            return super().snapshot(database)
        except (KeyError, IndexError, TypeError, ValueError, AttributeError) as error:
            raise CandidateFailure('Invalid delivered snapshot response: ' + str(error)) from error

    def normalize_response(self, value, key=''):
        return guard_response(self.normalize_values(value, key))

    def normalize_values(self, value, key=''):
        numeric = {'score', 'point', 'rawScore', 'gpa', 'gpaCredits', 'earnedCredits', 'passRate', 'average',
                   'requiredCredit', 'awardedCredit'}
        if key in numeric and value is not None:
            if isinstance(value, (dict, list, bool)):
                raise CandidateFailure('Malformed numeric response field: ' + key)
            try:
                number = Decimal(str(value))
            except InvalidOperation as error:
                raise CandidateFailure('Malformed numeric response field: ' + key) from error
            if not number.is_finite():
                raise CandidateFailure('Non-finite numeric response field: ' + key)
            try:
                quantized = number.quantize(Decimal('0.01'))
            except InvalidOperation as error:
                raise CandidateFailure('Unrepresentable fixed-point response field: ' + key) from error
            if number == quantized:
                return '0.00' if number == 0 else format(number, '.2f')
        if isinstance(value, dict):
            structured = {'result', 'ledger', 'checkpoints', 'modules', 'resources', 'approvals',
                          'person', 'enrollments', 'roles', 'records', 'source', 'organization', 'permissions'}
            return {name: item if isinstance(item, (dict, list)) and name not in structured and name not in numeric
                    else self.normalize_values(item, name) for name, item in value.items()}
        if isinstance(value, list):
            return [self.normalize_values(item) for item in value]
        if key in self.id_mappings and str(value) in self.id_mappings[key]:
            value = self.id_mappings[key][str(value)]
        identities = {'personId', 'enrollmentId', 'offeringId', 'classId', 'majorId', 'teacherId', 'titleId',
                      'termId', 'courseId', 'affiliationId', 'gradeId', 'selectionId', 'versionId'}
        if key in identities and isinstance(value, str) and re.fullmatch('0|[1-9][0-9]*', value):
            return int(value)
        return value

    def call(self, db, method, args=None, key=None):
        request = {'method': method, 'args': args or {}}
        if key is not None:
            request['requestId'] = key
        record = {'database': self.prefix + '_' + db, 'request': request,
                  'condition': ACTIVE_CONDITION.get(), 'invoked_ns': time.time_ns()}
        if getattr(self, 'trusted_context', None) is not None:
            record['trusted_context'] = self.trusted_context
        try:
            response = self.invoke(db, method, args, key)
        except Exception as error:
            record['exception'] = {'type': type(error).__name__, 'message': str(error)}
            raise
        else:
            record['response'] = response
            return response
        finally:
            record['completed_ns'] = time.time_ns()
            with self.lock, (self.output / 'observed_calls.jsonl').open('a', encoding='utf-8') as journal:
                journal.write(json.dumps(record, ensure_ascii=False, default=str) + '\n')

    def invoke(self, db, method, args=None, key=None):
        from process_checks import confirm_entry_files

        try:
            if getattr(self, 'trusted_context', None) is None:
                confirm_entry_files(self.command, self.directory)
            raw = (self.authenticated_call(db, method, args, key) if getattr(self, 'trusted_context', None) is not None
                   else super().call(db, method, args, key))
            response = self.normalize_response(raw)
            array_methods = {'student_history_at', 'teacher_history_at', 'transcript_at', 'migration_lineage',
                             'student_history_as_of', 'teacher_history_as_of', 'transcript_as_of'}
            if isinstance(response, dict) and 'error' in response:
                return response
            expected = list if method in array_methods else dict
            if not isinstance(response, expected):
                raise CandidateFailure('Wrong response container for method ' + method)
            if expected is list and any(not isinstance(row, dict) for row in response):
                raise CandidateFailure('Expected row objects for method ' + method)
            return response
        except InspectionFailure:
            raise
        except (json.JSONDecodeError, UnicodeDecodeError) as error:
            raise CandidateFailure('Malformed candidate JSON response: ' + str(error)) from error
        except RuntimeError as error:
            # candidate_evaluate.Candidate.call raises RuntimeError(record) after the entry point ran and exited
            # non-zero: that is the candidate's own answer, not an inspection problem.
            call = error.args[0] if len(error.args) == 1 else None
            if isinstance(call, dict) and isinstance(call.get('exit_code'), int) and call['exit_code'] != 0:
                raise exited_call_failure(method, call) from error
            raise InspectionFailure('Candidate invocation could not be reliably inspected') from error
        except (OSError, subprocess.TimeoutExpired) as error:
            raise InspectionFailure('Candidate invocation could not be reliably inspected') from error

    def authenticated_call(self, db, method, args=None, key=None):
        from process_checks import run_entry

        context = self.trusted_context
        command = context.get('command', self.command)
        if command[0] in {'python', 'python3'}:
            command = [sys.executable, *command[1:]]
        command = command + context.get('argv', []) + ['--database', self.prefix + '_' + db,
            '--public-input', str(self.public), '--report-dir', str(self.output)]
        request = {'method': method, 'args': args or {}}
        if key is not None:
            request['requestId'] = key
        result = run_entry(command, self.directory, input=(json.dumps(request) + '\n').encode('utf-8'),
                           capture_output=True, timeout=180, env=dict(os.environ, **context.get('env', {})))
        return json.loads(result.stdout)


def native_audit(root, index, work, documents=None):
    from model_generation import generate_declared
    from documents import collect_documents, continuation_evidence, reproduction_mapping

    result = {}
    for version in ('2_0', '2_1'):
        release = index['releases'][version]
        result[version] = {}
        for kind in ('cdm', 'pdm'):
            path = safe_path(root, release[kind])
            if not path.is_file():
                result[version][kind] = {'missing': str(path)}
                continue
            try:
                tree = modeltool.read(path)
            except etree.XMLSyntaxError as error:
                result[version][kind] = {'invalid_xml': str(error)}
                continue
            rows = modeltool.inventory(tree)
            dump(work / f'{version}_{kind}_inventory.json', rows)
            result[version][kind] = {'check': modeltool.check(tree), 'inventory': rows,
                                     'generation_metadata': generation_metadata(tree),
                                     'scoped_members': member_scopes(tree)}
            if kind == 'cdm':
                result[version][kind]['semantic_graph'] = conceptual_graph(tree)
            clone = work / f'{version}.{kind}'
            tree.write(str(clone), encoding='UTF-8', xml_declaration=True)
            result[version][kind]['roundtrip'] = modeltool.inventory(modeltool.read(clone)) == rows
            if kind == 'pdm':
                result[version][kind]['semantic_tables'] = physical_graph(tree)
                result[version][kind]['generation'] = generate_declared(root, index, work, version)
    sources = {}
    for filename in ('legacy_conceptual.cdm', 'production_physical.pdm'):
        sources[filename] = modeltool.inventory(modeltool.read(Path('/home/user/input/02_input_materials') / filename))
    if documents is None:
        documents = collect_documents(root, index)
    def identities(rows):
        return {modeltool.identity_key(row['attributes']['ObjectID']):
                {'kind': row['kind'], 'code': row['attributes'].get('Code'), 'name': row['attributes'].get('Name')}
                for row in rows if row['attributes'].get('ObjectID')}
    def continuation(before, after):
        previous, current = identities(before), identities(after)
        return {'previous_count': len(previous), 'current_count': len(current),
                'retained_count': len(previous.keys() & current.keys()),
                'added_count': len(current.keys() - previous.keys()),
                'discontinued': [{'object_id': key, **previous[key]} for key in sorted(previous.keys() - current.keys())],
                'changed': [{'object_id': key, 'before': previous[key], 'after': current[key]}
                            for key in sorted(previous.keys() & current.keys()) if previous[key] != current[key]]}
    for version in ('2_0', '2_1'):
        for kind, filename in (('cdm', 'legacy_conceptual.cdm'), ('pdm', 'production_physical.pdm')):
            details = result[version][kind]
            baseline = sources[filename] if version == '2_0' else result['2_0'][kind].get('inventory', [])
            details['identity_comparison'] = continuation(baseline, details.get('inventory', []))
            previous_ids, target_ids = identities(baseline), identities(details.get('inventory', []))
            details['declared_continuation'] = continuation_evidence(documents, previous_ids, target_ids)
            mapping = reproduction_mapping(details['declared_continuation'])
            if mapping and details.get('roundtrip'):
                baseline_path = Path('/home/user/input/02_input_materials') / filename if version == '2_0' else safe_path(root, index['releases']['2_0'][kind])
                target_tree = modeltool.read(safe_path(root, index['releases'][version][kind]))
                merged, journal = modeltool.merge(modeltool.read(baseline_path), target_tree, mapping)
                details['incremental_reproduction'] = {'inventory_matches': modeltool.inventory(merged) == modeltool.inventory(target_tree),
                    'updated_objects': sum(row['action'] == 'updated_or_preserved' for row in journal['objects']),
                    'added_objects': sum(row['action'] == 'added' for row in journal['objects']), 'mechanism': journal['mechanism'],
                    'scope': 'Reviewer-executed native merge from submitted designs and endpoint mappings; inventory_matches compares the complete result. '
                             'Assess the delivered mapping semantics and reproducibility, not historical solver actions.'}
            if version == '2_1':
                details['maintenance'] = maintenance_models(safe_path(root, index['maintenance']), kind,
                                                           details.get('inventory', []))
    dump(work / 'source_native_inventory.json', sources)
    dump(work / 'native.json', result)
    return result


def schema_inventory(database):
    statements = {
        'columns': 'SELECT table_name,column_name,column_type,is_nullable,column_default,extra,character_set_name,collation_name FROM information_schema.columns WHERE table_schema=%s ORDER BY table_name,ordinal_position',
        'keys': 'SELECT table_name,column_name,constraint_name,referenced_table_name,referenced_column_name FROM information_schema.key_column_usage WHERE table_schema=%s ORDER BY table_name,constraint_name,ordinal_position',
        'indexes': 'SELECT table_name,index_name,non_unique,column_name,seq_in_index FROM information_schema.statistics WHERE table_schema=%s ORDER BY table_name,index_name,seq_in_index',
        'triggers': 'SELECT trigger_name,event_object_table,event_manipulation,action_timing,action_statement FROM information_schema.triggers WHERE trigger_schema=%s ORDER BY trigger_name',
        'views': 'SELECT table_name,view_definition FROM information_schema.views WHERE table_schema=%s ORDER BY table_name',
        'checks': 'SELECT constraint_name,check_clause FROM information_schema.check_constraints WHERE constraint_schema=%s ORDER BY constraint_name',
        'routines': 'SELECT routine_name,routine_type,data_type,routine_definition FROM information_schema.routines WHERE routine_schema=%s ORDER BY routine_name',
    }
    return {name: [{key.lower(): value for key, value in row.items()} for row in query(None, statement, (database,))]
            for name, statement in statements.items()}


def model_fresh(candidate, version, work):
    from sql_checks import execute_sql_file

    candidate.install('fresh', version)
    actual = schema_inventory(candidate.prefix + '_fresh')
    generated = work / ('generated_' + version + '.sql')
    evidence = {'installed': actual, 'character_sets': sorted({row['character_set_name'] for row in actual['columns'] if row['character_set_name']})}
    if not generated.exists():
        return dict(evidence, generated_error='No executable model-derived DDL could be extracted')
    database = candidate.prefix + '_model'
    with connect() as connection, connection.cursor() as cursor:
        cursor.execute('CREATE DATABASE ' + database + ' CHARACTER SET utf8mb4')
    try:
        evidence['generated_execution'] = execute_sql_file(generated, database, work, timeout=120)
    except CandidateFailure as error:
        evidence['generated_execution'] = {'status': 'FAILED', 'reason': str(error)}
    else:
        evidence['generated_schema'] = schema_inventory(database)
        def column_signature(schema):
            return {(row['table_name'].lower(), row['column_name'].lower()):
                    (row['column_type'].lower().replace('integer', 'int'), row['is_nullable'], row['extra'])
                    for row in schema['columns']}
        expected_columns = column_signature(evidence['generated_schema'])
        installed_columns = column_signature(actual)
        differences = [{'key': key, 'model': value, 'installed': installed_columns.get(key)}
                       for key, value in expected_columns.items() if installed_columns.get(key) != value]
        evidence['model_db_column_comparison'] = {'model_columns': len(expected_columns),
            'installed_columns': len(installed_columns), 'differences': differences,
            'additional_columns': sorted(set(installed_columns) - set(expected_columns))}
    return evidence


def fresh(candidate, version, work, root, index, plans):
    from evidence import schema_comparison
    from sql_checks import execute_release

    evidence = {}
    candidate.probe_evidence = evidence
    try:
        submitted = execute_release(candidate, root, index, plans, version, 'create', 'submitted')
    except (CandidateFailure, AssertionError) as error:
        evidence['submitted_sql'] = dict(failed_check(error, 'releases_create_' + version), reason=str(error))
    else:
        evidence['submitted_sql'] = {'status': 'OBSERVED', 'actual': submitted}
    try:
        evidence.update(model_fresh(candidate, version, work))
    except (CandidateFailure, AssertionError) as error:
        evidence['adapter_and_model_error'] = dict(failed_check(error, 'adapter_and_model'), reason=str(error))
    submitted = evidence.get('create_' + version, {})
    if 'completed_schema' in submitted:
        if 'installed' in evidence:
            submitted['submitted_vs_adapter'] = schema_comparison(submitted['completed_schema'], evidence['installed'])
        if 'generated_schema' in evidence:
            submitted['submitted_vs_model'] = schema_comparison(submitted['completed_schema'], evidence['generated_schema'])
    return evidence


def submitted_chain(candidate, root, index, plans):
    from sql_checks import execute_release

    result = continuity(candidate, index,
        diagnostic_tables=plans.get('diagnostic_tables', []),
        upgrade=lambda runner, version, database: execute_release(runner, root, index, plans, version, 'upgrade', database))
    return {'chain': result, 'indexed_upgrade_execution': candidate.probe_evidence}


def retention_rows(name, rows):
    """Validate only the public observation columns before comparing business facts."""
    columns = RETENTION_COLUMNS['enrollment' if name == 'result' else name]
    projected = []
    for position, row in enumerate(rows):
        label = f'{name} observation row {position + 1}'
        if not isinstance(row, dict):
            raise CandidateFailure(f'{label} is not a SQL result object')
        for key in columns:
            if key not in row:
                raise CandidateFailure(f'{label} is missing column {key}')
            if key == 'score' and row[key] is None:
                raise CandidateFailure(f'{label} has NULL score')
            try:
                canonical(row[key], key)
            except (DecimalException, ValueError, OverflowError, TypeError) as error:
                raise CandidateFailure(f'{label} has invalid {key}: {error}') from error
        projected.append({key: row[key] for key in columns})
    return projected


def recovery_snapshot(database):
    from authorization_checks import database_fingerprint
    from database_faults import write_counts

    try:
        tables = database_fingerprint(database)
        writes = write_counts(database)
    except (pymysql.MySQLError, RuntimeError) as error:
        raise InspectionFailure('Unable to inspect request recovery state: ' + str(error)) from error
    return {'tables': tables, 'writes': writes}


def recovery_changes(before, after, diagnostic_tables):
    # The isolated server uses case-insensitive table identifiers. Only the
    # source-cited, diagnostic-only exclusions from execution-plan extraction apply.
    ignored = {item['table'].lower() for item in diagnostic_tables}
    tables = set(before['tables']) | set(after['tables'])
    changed = []
    writes = {}
    unavailable = []
    for name in sorted(tables):
        if name.lower() in ignored:
            continue
        if before['tables'].get(name) != after['tables'].get(name):
            changed.append(name)
        initial = before['writes'].get(name)
        final = after['writes'].get(name)
        if initial is None or final is None or any(final[key] < initial[key] for key in initial):
            unavailable.append(name)
        elif initial != final:
            writes[name] = {key: final[key] - initial[key] for key in initial}
    if unavailable and not (changed or writes):
        raise InspectionFailure('Missing or reset MySQL write counters for ' + ', '.join(unavailable))
    return {'changed_tables': changed, 'write_deltas': writes, 'unavailable_counters': unavailable,
            'read_only': not changed and not writes}


def continuity(candidate, index, upgrade=None, diagnostic_tables=()):
    database = 'continuity'
    actual_db = candidate.prefix + '_' + database
    token = 'retention-' + uuid4().hex
    params = {'person': '1004', 'offering': '7', 'approval': token + '-approval',
              'request_id': token, 'result': 'null'}
    mapping = index['observations']
    if not isinstance(mapping, dict) or any(not isinstance(mapping.get(name), str) for name in ('enrollment', 'grade', 'result')):
        raise CandidateFailure('Continuity observation SQL is missing or malformed')

    def projection(name):
        return retention_rows(name, query(actual_db, mapping[name], params))

    def observe():
        return {name: projection(name) for name in ('enrollment', 'grade')}

    candidate.snapshot(database)
    if upgrade is None:
        candidate.ok(database, 'upgrade', {'version': '2_0'})
    else:
        upgrade(candidate, '2_0', database)
    cutoff = json.loads((candidate.public / 'batch_watermarks.json').read_text())['release_2_0_end']
    candidate.ok(database, 'replay_batch', {'batches': BATCHES[:1], 'through': cutoff})
    enrollment = {'enrollmentId': 1004, 'offeringId': 7, 'at': '2025-09-08T09:00:00+08:00'}
    original = candidate.ok(database, 'enroll', enrollment, token)
    params['result'] = json.dumps(original)
    assessment = candidate.ok(database, 'record_assessment', {'enrollmentId': 1004, 'offeringId': 7,
        'components': {'Assignment': '84.35', 'Final Exam': '96.50'}, 'validAt': '2025-12-18T09:00:00+08:00',
        'recordedAt': '2025-12-18T09:05:00+08:00'}, token + '-grade')
    candidate.ok(database, 'approve_correction', {'gradeId': assessment['gradeId'], 'approvalId': params['approval'],
        'newScore': '92.86', 'validAt': '2025-12-18T09:00:00+08:00', 'approvedAt': '2025-12-19T09:00:00+08:00',
        'recordedAt': '2025-12-19T09:05:00+08:00'}, token + '-publish')
    before = observe()
    original_rows = projection('result')
    status = candidate.ok(database, 'request_status', {'requestId': token})
    valid_enrollment = [{'person': '1004', 'offering': '7', 'state': 'ACTIVE'}]
    observed_enrollment = canonical([{key: row.get(key) for key in ('person', 'offering', 'state')} for row in before['enrollment']])
    resolved_enrollment = canonical([{key: row.get(key) for key in ('person', 'offering', 'state')} for row in original_rows])
    if (status.get('status') != 'COMMITTED' or observed_enrollment != valid_enrollment or resolved_enrollment != valid_enrollment
            or len(before['grade']) != 1 or Decimal(str(before['grade'][0]['score'])) != Decimal('92.86')
            or before['grade'][0]['publication'] != 'APPROVED' or str(before['grade'][0]['approval']) != params['approval']):
        raise CandidateFailure('Could not independently establish the expected committed 2.0 facts')
    if upgrade is None:
        candidate.ok(database, 'upgrade', {'version': '2_1'})
    else:
        upgrade(candidate, '2_1', database)
    after = observe()
    attempts = []
    for number in (1, 2):
        initial = recovery_snapshot(actual_db)
        try:
            recovered = candidate.call(database, 'request_status', {'requestId': token})
        except CandidateFailure as error:
            attempt = {'status': 'UNAVAILABLE', 'resolved': [], 'error': str(error)}
        else:
            attempt = {'status': recovered.get('status', 'UNAVAILABLE'), 'resolved': [], 'raw': recovered}
        final = recovery_snapshot(actual_db)
        trace = candidate.output / f'recovery_state_{number}.json'
        dump(trace, {'before': initial, 'after': final, 'diagnostic_tables': diagnostic_tables})
        attempt['state_trace'] = str(trace)
        attempt['changes'] = recovery_changes(initial, final, diagnostic_tables)
        result = attempt.get('raw', {}).get('result')
        if result is not None:
            params['result'] = json.dumps(result)
            attempt['resolved'] = projection('result')
        attempts.append(attempt)
    unchanged = canonical(after) == canonical(observe()) and all(item['changes']['read_only'] for item in attempts)
    decision = retention_decision(before, after, original_rows, attempts, unchanged)
    persisted = {'before': before, 'after': after, 'original_result': original_rows, 'attempts': attempts,
                 'decision': decision, 'window': 'SAME_CHAIN_BEFORE_RETRY_OR_REDELIVERY'}
    dump(candidate.output / 'retention.json', persisted)
    if not decision['veto']:
        retry = candidate.ok(database, 'enroll', enrollment, token)
        params['result'] = json.dumps(retry)
        assert canonical(projection('result')) == canonical(original_rows)
        candidate.ok(database, 'replay_batch', {'batches': BATCHES[1:]})
        persisted['continued_history'] = [candidate.ok(database, 'transcript_at', {
            'enrollmentId': 1001, 'validAt': '2026-01-17', 'knownAt': cutoff}) for cutoff in
            ('2026-01-20T10:05:00+08:00', '2026-03-05T10:05:00+08:00')]
    return persisted


def fault_recovery(candidate):
    from recovery_checks import fault_recovery as observe_recovery
    return observe_recovery(candidate, CandidateFailure, BATCHES)


def grade_boundaries(candidate):
    candidate.install('bounds')
    baseline = {'enrollmentId': 1001, 'offeringId': 7, 'validAt': '2026-01-18', 'recordedAt': '2026-01-18'}
    results = []
    for number, (value, expected_score, expected_point) in enumerate([
            ('0', '0', '0'), ('59.99', '59.99', '0'), ('60', '60', '1'),
            ('64', '64', '1.5'), ('82', '82', '3.3'), ('85', '85', '3.7'), ('100', '100', '4')]):
        response = candidate.ok('bounds', 'record_assessment', dict(baseline,
            components={'Assignment': value, 'Final Exam': value}), 'bound-' + str(number))
        assert Decimal(response['score']) == Decimal(expected_score)
        assert Decimal(response['point']) == Decimal(expected_point)
        results.append({'input': value, 'expected': [expected_score, expected_point], 'response': response})
    for number, value in enumerate(['-0.01', '100.01']):
        response = candidate.call('bounds', 'record_assessment', dict(baseline,
            components={'Assignment': value, 'Final Exam': '60'}), 'invalid-' + str(number))
        assert response.get('error') == 'VALIDATION_ERROR', response
        results.append({'invalid': value, 'response': response})
    missing = candidate.call('bounds', 'record_assessment', dict(baseline,
        components={'Assignment': None, 'Final Exam': '60'}), 'missing-weighted')
    assert missing.get('score') is None or missing.get('error') == 'VALIDATION_ERROR', missing
    rounded = candidate.ok('bounds', 'record_assessment', dict(baseline,
        components={'Assignment': '84.35', 'Final Exam': '96.50'}), 'rounding')
    assert Decimal(rounded['score']) == Decimal('92.86'), rounded
    variants = candidate.output / 'zero_weight_inputs'
    shutil.copytree(candidate.public, variants)
    tables = json.loads((variants / 'legacy_data/initial_snapshot.json').read_text())
    components = next(table['rows'] for table in tables if table['table'] == 'weightComponent')
    components.append({'componentId': 905, 'weightConfigId': 2, 'componentName': 'Optional', 'weight': '0'})
    write_variant(variants, tables, 'Independent optional zero-weight component case')
    other = Adapter(candidate.directory, variants, candidate.output, candidate.prefix)
    other.install('zero')
    optional = []
    for number, extra in enumerate(({}, {'Optional': '100'}, {'Optional': None})):
        response = other.ok('zero', 'record_assessment', dict(baseline,
            components={'Assignment': '84.35', 'Final Exam': '96.50', **extra}), 'optional-' + str(number))
        assert Decimal(response['score']) == Decimal('92.86'), response
        optional.append(response)
    candidate.ok('bounds', 'approve_correction', {'gradeId': rounded['gradeId'], 'newScore': '92.86',
        'approvalId': 'weight-binding', 'validAt': '2026-01-18', 'approvedAt': '2026-01-19',
        'recordedAt': '2026-01-19'}, 'publish-old-weight')
    read_args = {'enrollmentId': 1001, 'validAt': '2026-01-20', 'knownAt': '2026-01-20'}
    previous = candidate.ok('bounds', 'transcript_at', read_args)
    mutation = candidate.call('bounds', 'weight_configuration', {'offeringId': 7, 'mode': 'in_place',
        'weights': {'Assignment': '20', 'Final Exam': '80'}})
    assert mutation.get('error') in ('CONFLICT', 'VALIDATION_ERROR'), mutation
    revision = candidate.ok('bounds', 'weight_configuration', {'offeringId': 7, 'mode': 'new_version',
        'weights': {'Assignment': '50', 'Final Exam': '50'}})
    new_result = candidate.ok('bounds', 'record_assessment', dict(baseline,
        components={'Assignment': '84.35', 'Final Exam': '96.50'}), 'new-configuration')
    retained = candidate.ok('bounds', 'transcript_at', read_args)
    assert canonical(previous) == canonical(retained)
    locked = {'mutation': mutation, 'revision': revision, 'new_config_grade': new_result,
              'old_grade_before': previous, 'old_grade_after': retained}
    assert Decimal(new_result['score']) == Decimal('90.43'), locked
    invalid_totals = []
    for total in ('99', '101'):
        rejected = candidate.call('bounds', 'weight_configuration', {'offeringId': 7, 'mode': 'new_version',
            'weights': {'Assignment': total, 'Final Exam': '0'}})
        assert rejected.get('error') in ('CONFLICT', 'VALIDATION_ERROR'), rejected
        invalid_totals.append({'sum': total, 'response': rejected})
    no_contribution = candidate.call('bounds', 'record_assessment', dict(baseline, components={}), 'no-contribution')
    assert no_contribution.get('score') is None and no_contribution.get('point') is None
    assert no_contribution.get('error') or no_contribution.get('status') in ('PENDING', 'DEFERRED'), no_contribution
    return {'boundary_cases': results, 'missing_positive_weight': missing, 'round_once': rounded,
            'optional_zero_weight': optional, 'published_configuration': locked,
            'invalid_published_totals': invalid_totals, 'zero_effective_contribution': no_contribution}


def physical_constraints(candidate):
    candidate.install('constraints')
    database = candidate.prefix + '_constraints'
    schema = schema_inventory(database)
    trials = []
    columns = schema['columns']
    selected = [row for row in columns if row['column_name'].lower() in ('gradestatus', 'credit', 'totalscore', 'selectionstatus')][:8]
    for column in selected:
        table, name = column['table_name'], column['column_name']
        if not re.fullmatch('[A-Za-z0-9_]+', table + name):
            continue
        value = 'INVALID_STATE' if 'status' in name.lower() else -1
        with connect(database) as connection, connection.cursor() as cursor:
            cursor.execute('START TRANSACTION')
            try:
                cursor.execute(f'UPDATE `{table}` SET `{name}`=%s LIMIT 1', (value,))
                rejected = False
                reason = {'changed_rows': cursor.rowcount}
            except (pymysql.IntegrityError, pymysql.OperationalError, pymysql.DataError) as error:
                if error.args[0] in (2006, 2013):
                    raise
                rejected = True
                reason = {'mysql_code': error.args[0], 'message': str(error)}
            finally:
                connection.rollback()
        trials.append({'table': table, 'column': name, 'invalid_value': value, 'rejected': rejected, 'actual': reason})
    return {'attempted_illegal_writes': trials, 'installed_checks': schema['checks'], 'installed_keys': schema['keys'],
            'class_counts': [candidate.ok('constraints', 'class_counts', {'classId': identifier}) for identifier in (1, 2, 3)]}


def legal_capacity_order(history, initial):
    predecessors = [sum(1 << other_index for other_index, other in enumerate(history)
                         if other_index != index and other['finished'] < current['started'])
                    for index, current in enumerate(history)]
    complete = (1 << len(history)) - 1

    @lru_cache(maxsize=None)
    def search(done, count):
        if done == complete:
            return ()
        for index, entry in enumerate(history):
            bit = 1 << index
            if done & bit or predecessors[index] & ~done:
                continue
            result = entry['result']
            if entry['method'] == 'offering_counts':
                if result.get('selected') != count or not result.get('consistent'):
                    continue
                next_count = count
            elif count == initial['capacity']:
                if result.get('error') != 'CAPACITY_FULL':
                    continue
                next_count = count
            else:
                if result.get('status') not in ('SELECTED', 'RESTORED'):
                    continue
                next_count = count + 1
            remaining = search(done | bit, next_count)
            if remaining is not None:
                return (index,) + remaining
        return None

    return search(0, initial['selected'])


def concurrency(candidate):
    folder = candidate.output / 'contenders'
    shutil.copytree(candidate.public, folder)
    tables = json.loads((folder / 'legacy_data/initial_snapshot.json').read_text())
    rows = {table['table']: table['rows'] for table in tables}
    for offset in range(10):
        person_id = 6001 + offset
        person = dict(rows['person'][0], personId=person_id, username=f'contender-{person_id}',
                      idCard=f'35020020060512{person_id:04d}', personStatus='ACTIVE', deletedAt=None)
        rows['person'].append(person)
        rows['student'].append(dict(rows['student'][0], personId=person_id, studentNo=f'2026{person_id:04d}'))
        rows['affiliationHistory'].append(dict(rows['affiliationHistory'][0], affiliationId=person_id,
            personId=person_id, sourceId=f'CONTENDER-{person_id}'))
    for classroom in rows['class']:
        if classroom['classId'] == rows['student'][0]['classId']:
            classroom['studentCount'] += 10
    write_variant(folder, tables, 'Independent capacity contention input')
    other = Adapter(candidate.directory, folder, candidate.output, candidate.prefix)
    observations = {}
    for places in (1, 3):
        database = 'capacity' + str(places)
        occupied = next(row['currentStudents'] for row in rows['courseOffering'] if row['offeringId'] == 7)
        capacity = occupied + places
        variant = capacity_variant(folder, candidate.output / database, {7: capacity})
        runner = Adapter(candidate.directory, variant, candidate.output, candidate.prefix)
        runner.install(database)
        initial = runner.ok(database, 'offering_counts', {'offeringId': 7})
        barrier = threading.Barrier(14)

        def contend(person):
            barrier.wait(timeout=20)
            started = time.monotonic_ns()
            method = 'offering_counts' if person < 0 else 'enroll'
            arguments = {'offeringId': 7} if person < 0 else {'enrollmentId': person, 'offeringId': 7,
                                                                           'at': '2025-09-08T09:00:00+08:00'}
            result = runner.call(database, method, arguments, f'capacity-{places}-{person}')
            return {'person': person, 'method': method, 'started': started, 'finished': time.monotonic_ns(), 'result': result}

        with ThreadPoolExecutor(max_workers=14) as pool:
            history = list(pool.map(contend, [*range(6001, 6011), -1, -2, -3, -4]))
        final = runner.ok(database, 'offering_counts', {'offeringId': 7})
        winners = [entry for entry in history if entry['method'] == 'enroll' and 'error' not in entry['result']]
        assert len(winners) == places, history
        assert final['selected'] == capacity and final['consistent'], final
        order = legal_capacity_order(history, initial)
        assert order is not None, history
        selected = winners[0]['result']['selectionId']
        withdrawn = runner.ok(database, 'withdraw', {'selectionId': selected, 'at': '2025-09-08'}, 'withdraw-race')
        freed = runner.ok(database, 'offering_counts', {'offeringId': 7})
        assert freed['selected'] == capacity - 1 and freed['consistent'], freed
        loser = next(entry['person'] for entry in history if 'error' in entry['result'])
        with ThreadPoolExecutor(max_workers=2) as pool:
            restore = pool.submit(runner.call, database, 'restore', {'selectionId': selected, 'at': '2025-09-08'}, 'restore-race')
            newcomer = pool.submit(runner.call, database, 'enroll', {'enrollmentId': loser, 'offeringId': 7, 'at': '2025-09-08'}, 'new-race')
            outcomes = [restore.result(), newcomer.result()]
        assert sum('error' not in entry for entry in outcomes) == 1, outcomes
        after_race = runner.ok(database, 'offering_counts', {'offeringId': 7})
        assert after_race['selected'] == capacity and after_race['consistent'], after_race
        observations[str(places)] = {'initial': initial, 'history': history, 'final': final,
                                      'legal_sequential_order': order, 'freed': freed, 'after_race': after_race,
                                      'withdrawn': withdrawn, 'restore_race': outcomes}
    return observations


def maintenance(candidate, root=None, index=None, work=None, native=None):
    from maintenance_evidence import compare_upgrade, reproduce_upgrade

    candidate.install('maint')
    candidate.ok('maint', 'replay_batch', {'batches': BATCHES})
    arguments = {'enrollmentId': 1001, 'validAt': '2026-06-10', 'knownAt': '2026-06-10'}
    before = {method: candidate.ok('maint', method, arguments) for method in ('transcript_at', 'academic_summary_at')}
    before_schema = schema_inventory(candidate.prefix + '_maint')
    tables = query(candidate.prefix + '_maint',
        "SELECT table_name FROM information_schema.tables WHERE table_schema=%s AND table_type='BASE TABLE' ORDER BY table_name",
        (candidate.prefix + '_maint',))
    table_names = [next(iter(row.values())) for row in tables][:128]
    def row_counts():
        return {name: query(candidate.prefix + '_maint', 'SELECT COUNT(*) AS total FROM `' + name.replace('`', '``') + '`')[0]['total']
                for name in table_names}
    before_counts = row_counts()
    regenerated = (reproduce_upgrade(candidate, root, index, work, native) if native is not None else
                   {'status': 'UNAVAILABLE', 'reason': 'Native maintenance inspection was not supplied'})
    result = candidate.ok('maint', 'maintenance')
    after = {method: candidate.ok('maint', method, arguments) for method in before}
    after_schema = schema_inventory(candidate.prefix + '_maint')
    after_counts = row_counts()
    old_columns = {(row['table_name'], row['column_name']): row for row in before_schema['columns']}
    new_columns = {(row['table_name'], row['column_name']): row for row in after_schema['columns']}
    added = []
    for key in sorted(new_columns.keys() - old_columns.keys())[:128]:
        table, column = key
        counts = query(candidate.prefix + '_maint', 'SELECT COUNT(*) AS total, SUM(`' + column.replace('`', '``') +
            '` IS NULL) AS nulls FROM `' + table.replace('`', '``') + '`')[0]
        added.append(dict(new_columns[key], populated_values=counts))
    delta = {'added_columns': added,
             'removed_columns': sorted(old_columns.keys() - new_columns.keys()),
             'modified_columns': [{'before': old_columns[key], 'after': new_columns[key]}
                                  for key in sorted(old_columns.keys() & new_columns.keys()) if old_columns[key] != new_columns[key]],
             'retained_row_counts': before_counts == after_counts,
             'row_counts_before': before_counts, 'row_counts_after': after_counts,
             'removed_assets': {kind: [row for row in before_schema[kind] if row not in after_schema[kind]]
                                for kind in ('keys', 'indexes', 'triggers', 'views', 'checks')}}
    if regenerated['status'] == 'OBSERVED':
        regenerated['comparison'] = compare_upgrade(regenerated['before_schema'], regenerated['after_schema'],
                                                     before_schema, after_schema)
    assert canonical(before) == canonical(after)
    return {'result': result, 'before': before, 'after': after, 'schema_delta': delta,
            'before_schema': before_schema, 'after_schema': after_schema, 'regenerated_upgrade': regenerated}


def public_event_evidence(candidate):
    from path_checks import approval_identity

    suite = ConditionSuite(candidate, CandidateFailure)
    snapshot = json.loads((candidate.public / 'legacy_data/initial_snapshot.json').read_text(encoding='utf-8-sig'))
    calendar = {table['table']: table['rows'] for table in snapshot
                if table['table'] in {'term', 'courseOffering'}}
    suite.run('public_source_calendar', lambda: calendar)
    transactions = {}
    for batch in BATCHES:
        path = candidate.public / 'change_batches' / batch
        for line in path.read_text(encoding='utf-8-sig').splitlines():
            if line.strip():
                event = json.loads(line)
                transactions.setdefault(event['txId'], []).append(event)
    exemption = next(event for events in transactions.values() for event in events if event['eventId'] == 'EV-304')
    suite.run('install', lambda: candidate.install('events'))

    def replay():
        suite.require('install')
        return candidate.ok('events', 'replay_batch', {'batches': BATCHES})

    suite.run('replay', replay)

    def disposition(event_id, sequence, expected):
        data = suite.require('replay')
        checks = {(row['eventId'], row['commitSeq']): row for row in data['ledger']}
        row = checks.get((event_id, sequence))
        assert row is not None and row['status'] == expected, row
        return row

    for (event_id, sequence), expected in {
        ('EV-202', 202): 'MIGRATED', ('EV-204', 204): 'QUARANTINED',
        ('EV-204', 205): 'QUARANTINED', ('EV-303', 302): 'QUARANTINED',
        ('EV-304', 303): 'MIGRATED', ('EV-305', 305): 'PENDING_TX',
        ('EV-306', 306): 'PENDING_TX', ('EV-307', 307): 'PENDING_TX',
    }.items():
        suite.run(f'disposition_{event_id}_{sequence}',
                  lambda event_id=event_id, sequence=sequence, expected=expected: disposition(event_id, sequence, expected))

    def watermark():
        data = suite.require('replay')
        assert data['checkpoints'][-1]['watermark'] == 304, data['checkpoints']
        return data['checkpoints'][-1]

    suite.run('watermark', watermark)

    def lineage(event_id):
        suite.require('replay')
        rows = candidate.ok('events', 'migration_lineage', {'sourceId': event_id})
        assert rows and all(row['sourceId'] == event_id and row['targetId'] for row in rows), rows
        return rows

    for event_id in ('EV-202', 'EV-304'):
        suite.run('lineage_' + event_id, lambda event_id=event_id: lineage(event_id))

    def transcript(known):
        suite.require('replay')
        return candidate.ok('events', 'transcript_at', {'enrollmentId': 1002,
            'validAt': '2025-10-11T00:00:00+08:00', 'knownAt': known})

    suite.run('transcript_before', lambda: transcript('2025-10-10T09:04:59+08:00'))
    suite.run('transcript_after', lambda: transcript('2025-10-10T09:05:00+08:00'))

    def before_approval():
        rows = suite.require('transcript_before')
        assert not any(row.get('status') == 'EXEMPT' for row in rows), rows
        return {'no_visible_exemption': True}

    def visible_exemption():
        rows = suite.require('transcript_after')
        credit = [row for row in rows if row['courseCode'] == 'GX' and row.get('status') == 'EXEMPT']
        assert len(credit) == 1 and credit[0]['score'] is None and credit[0]['point'] is None, credit
        return credit

    suite.run('before_approval', before_approval)
    suite.run('visible_exemption', visible_exemption)
    suite.run('exemption_approval_identity', lambda: approval_identity(
        suite.require('visible_exemption'), exemption['payload']['approvalId'], {}))

    def persisted_context(transaction, events):
        suite.require('replay')
        stored = candidate.ok('events', 'event_records', {'txId': transaction})
        context = {'source_envelopes': events, 'persisted': stored}
        records = stored.get('records')
        if not isinstance(records, list) or not all(isinstance(row, dict) and isinstance(row.get('envelope'), dict) for row in records):
            raise CandidateFailure('event_records must contain records with original envelope objects')
        context['complete_envelopes'] = canonical([row['envelope'] for row in records]) == canonical(events)
        return context

    for transaction, events in sorted(transactions.items()):
        suite.run('persisted_source_context_' + transaction,
                  lambda transaction=transaction, events=events: persisted_context(transaction, events))
    return suite.finish()


def observation_sql(index, name):
    statement = index['observations'].get(name)
    if not isinstance(statement, str) or not statement.strip():
        raise CandidateFailure('Independent observation SQL is missing or malformed: ' + name)
    return statement


def switch_atomicity(candidate, index):
    extra = capacity_variant(candidate.public, candidate.output / 'switch_inputs', {5: 1})
    runner = Adapter(candidate.directory, extra, candidate.output, candidate.prefix)
    database = 'switch'
    runner.install(database)
    stages = {}
    candidate.probe_evidence = stages
    arguments = {'enrollmentId': 1002, 'offeringId': 3, 'at': '2025-09-08T09:00:00+08:00'}
    selected = runner.ok(database, 'enroll', arguments, 'switch-enroll')
    stages['selected'] = selected
    def state():
        counts = {offering: runner.ok(database, 'offering_counts', {'offeringId': offering}) for offering in (3, 4, 5)}
        rows = {}
        for offering in counts:
            parameters = {'person': '1002', 'offering': str(offering), 'approval': '',
                          'request_id': '', 'result': json.dumps(selected)}
            rows[offering] = query(candidate.prefix + '_' + database, observation_sql(index, 'enrollment'), parameters)
        return {'counts': counts, 'enrollments': canonical(rows)}
    before = state()
    stages['before'] = before
    move = {'selectionId': selected['selectionId'], 'newOfferingId': 5, 'at': arguments['at']}
    denied = runner.call(database, 'switch_offering', move, 'switch-denied')
    stages['denied_response'] = denied
    rejected = state()
    stages['after_denied'] = rejected
    allowed = runner.call(database, 'switch_offering', dict(move, newOfferingId=4), 'switch-ok')
    stages['allowed_response'] = allowed
    after = state()
    stages['after_allowed'] = after
    checks = {'denied_capacity': denied.get('error') == 'CAPACITY_FULL',
              'denied_unchanged': canonical(rejected) == canonical(before),
              'allowed_success': 'error' not in allowed,
              'old_count_decreased': after['counts'][3]['selected'] == before['counts'][3]['selected'] - 1,
              'new_count_increased': after['counts'][4]['selected'] == before['counts'][4]['selected'] + 1,
              'other_count_unchanged': after['counts'][5] == before['counts'][5],
              'counters_consistent': all(row['consistent'] and row['selected'] == row['tracked'] for row in after['counts'].values())}
    def active(rows):
        return [row for row in canonical(rows) if row['state'] == 'ACTIVE']
    checks['old_inactive'] = not active(after['enrollments'][3])
    checks['new_active'] = active(after['enrollments'][4]) == [{'person': '1002', 'offering': '4', 'state': 'ACTIVE'}]
    checks['other_rows_unchanged'] = after['enrollments'][5] == before['enrollments'][5]
    if 'error' not in allowed:
        allowed['selectionId']
        parameters = {'person': '1002', 'offering': '4', 'approval': '', 'request_id': 'switch-ok', 'result': json.dumps(allowed)}
        resolved = query(candidate.prefix + '_' + database, observation_sql(index, 'result'), parameters)
        stages['resolved_result'] = resolved
        checks['response_resolves_target'] = active(resolved) == [{'person': '1002', 'offering': '4', 'state': 'ACTIVE'}]
        checks['response_active'] = canonical(allowed['status'], 'state') == 'ACTIVE'
    stages['checks'] = checks
    failed = [name for name, passed in checks.items() if not passed]
    if failed:
        raise CandidateFailure('Atomic switch checks failed: ' + ', '.join(failed))
    return stages


def observe_probe(function, candidate):
    started = time.monotonic()
    journal = candidate.output / 'observed_calls.jsonl'
    offset = journal.stat().st_size if journal.exists() else 0
    with AssertionRecorder(Path(__file__).parent) as recorder:
        try:
            actual = function(candidate)
        except (AssertionError, CandidateFailure) as error:
            observation = failed_check(error)
            if hasattr(candidate, 'probe_evidence'):
                observation['completed_stages'] = candidate.probe_evidence
        except InspectionFailure as error:
            observation = incomplete_check(error)
            if hasattr(candidate, 'probe_evidence'):
                observation['completed_stages'] = candidate.probe_evidence
        else:
            observation = {'status': 'OBSERVED', 'actual': actual}
    observation['assertions'] = recorder.records
    observation['calls'] = read_call_journal(journal, offset)
    observation['evidence_contract'] = ('Calls are verifier-generated requests and normalized adapter responses, not solver trajectory. '
        'Assertions record only executed predicates. PASSED survives later failures. INCOMPLETE/NOT_RUN does not establish a failed predicate. '
        'Independent conditions have separate labels; a condition never supplies another item\'s verdict.')
    observation['seconds'] = time.monotonic() - started
    return observation


def run_probes(root, index, work, native=None):
    from authorization_checks import authorization
    from execution_plan import extract_plan
    from sql_checks import sql_inventory
    from recovery_checks import atomic_invalid_transaction, request_replay
    from additional_probes import (source_snapshot, source_rows, source_trace, identity_migration, distinct_assessments,
                                   orphan_transaction, request_recovery, legacy_regression)
    from compound_probes import temporal_conditions, lifecycle_conditions
    from temporal_checks import titles_and_affiliation
    from path_checks import compare_paths
    from replay_checks import source_replay, migration_state
    from graduation_checks import graduation, graduation_variants, graduation_state, substitution_cutoff
    public = Path('/home/user/input/02_input_materials')
    preflight(public)
    protected_files = sorted(public.rglob('*'))
    hashes_before = {str(path.relative_to(public)): sha256(path.read_bytes()).hexdigest() for path in protected_files if path.is_file()}
    directory = safe_path(root, index['adapter'])
    if not (directory / 'candidate_manifest.json').is_file():
        return None
    indexed_sql = sql_inventory(root, index)
    inspection_folder = work / 'interface_inspection'
    inspection_folder.mkdir(parents=True, exist_ok=True)
    inspector = Adapter(directory, public, inspection_folder, 'edu_rem_interface')

    def inspect_installed(candidate):
        candidate.install('schema')
        return schema_inventory(candidate.prefix + '_schema')

    installed = observe_probe(inspect_installed, inspector)
    dump(inspection_folder / 'observation.json', installed)
    plans = extract_plan(root, index, work, installed)
    plans['indexed_sql'] = indexed_sql
    temporal = importlib.import_module('candidate_temporal_provenance')
    lifecycle = importlib.import_module('candidate_grade_lifecycle')
    domains = importlib.import_module('generated_domain_state_reviews')
    paths = importlib.import_module('path_comparison_full')
    importlib.import_module('candidate_evaluate').Candidate = Adapter
    for module in (temporal, lifecycle, domains, paths):
        module.Candidate = Adapter
    tests = {
        'source_snapshot': source_snapshot,
        'fresh_20': lambda candidate: fresh(candidate, '2_0', work, root, index, plans),
        'fresh_21': lambda candidate: fresh(candidate, '2_1', work, root, index, plans),
        'temporal_boundaries': temporal_conditions,
        'request_idempotency': lambda candidate: request_replay(candidate, CandidateFailure),
        'atomic_invalid_transaction': lambda candidate: atomic_invalid_transaction(candidate, CandidateFailure, BATCHES),
        'compatibility_views': lambda candidate: candidate.compatibility_views(),
        'source_replay': source_replay,
        'switch_atomicity': lambda candidate: switch_atomicity(candidate, index),
        'graduation': graduation,
        'graduation_variants': graduation_variants,
        'titles_and_affiliation': lambda candidate: titles_and_affiliation(candidate, CandidateFailure),
        'public_events': public_event_evidence,
        'affiliation_replay': temporal.affiliation_replay,
        'substitution_cutoff': substitution_cutoff,
        'grade_lifecycle': lifecycle_conditions,
        'grade_boundaries': grade_boundaries,
        'physical_constraints': physical_constraints,
        'caller_authorization': lambda candidate: authorization(candidate, root, plans),
        'grade_state': domains.grade_state,
        'history_state': domains.history_state,
        'migration_state': migration_state,
        'graduation_state': graduation_state,
        'path_equivalence': lambda candidate: compare_paths(candidate, CandidateFailure, BATCHES, paths.normalize),
        'continuity': lambda candidate: continuity(candidate, index, diagnostic_tables=plans.get('diagnostic_tables', [])),
        'submitted_upgrade_chain': lambda candidate: submitted_chain(candidate, root, index, plans),
        'recovery': fault_recovery,
        'concurrency': concurrency,
        'maintenance': lambda candidate: maintenance(candidate, root, index, work, native),
        'source_trace': source_trace,
        'identity_migration': identity_migration,
        'distinct_assessments': distinct_assessments,
        'orphan_transaction': orphan_transaction,
        'request_recovery': lambda candidate: request_recovery(candidate, index),
        'legacy_regression': legacy_regression,
    }
    observations = {}
    for number, (name, function) in enumerate(tests.items()):
        folder = work / name
        folder.mkdir(parents=True, exist_ok=True)
        runner = Adapter(directory, public, folder, f'edu_rem_probe_{number}')
        observation = observe_probe(function, runner)
        observation['trace'] = str(folder / 'candidate_calls.jsonl')
        dump(folder / 'observation.json', observation)
        observations[name] = observation
        print('probe', name, observation['status'], round(observation['seconds'], 2), flush=True)
    dump(work / 'probes.json', observations)
    after_hashes = {str(path.relative_to(public)): sha256(path.read_bytes()).hexdigest() for path in protected_files if path.is_file()}
    if observations['source_snapshot']['status'] == 'OBSERVED':
        baseline = observations['source_snapshot']['actual']
        after_rows = source_rows(baseline['database'], public)
        baseline['protection'] = {'public_files_checked': len(hashes_before), 'public_unchanged': hashes_before == after_hashes,
                                  'source_db_before': baseline['independent_rows'], 'source_db_after': after_rows,
                                  'source_db_unchanged': baseline['independent_rows'] == after_rows}
        dump(work / 'source_snapshot/observation.json', observations['source_snapshot'])
    dump(work / 'probes.json', observations)
    return observations
