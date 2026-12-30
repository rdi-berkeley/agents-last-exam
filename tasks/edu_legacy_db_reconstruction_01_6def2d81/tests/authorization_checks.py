from hashlib import sha256
import json
from uuid import uuid4


AUTHORIZATION_POLICY = '''H5.2 includes caller authorization, not merely value constraints or role rows.
For each of enrollment, assessment and approval require a valid authorized positive control,
AUTHORIZATION_DENIED for an active caller lacking that operation's grant (even if it has another),
and for a closed caller with the grant. Identity enters through the delivered trusted channel,
not business JSON. Compare independent request/business table fingerprints before and after each
denial. Fixture changes precede the baseline. Synthetic identity setup is not candidate evidence;
actual identity SELECTs and runtime responses are. No credit from unused authorization source alone.
Equivalent roles, grants and authenticated mechanisms are permitted. These observations belong
only to H5; do not add them to another criterion or to the retention veto.
'''


def row_fingerprint(rows):
    count = 0
    total = 0
    exclusive = 0
    for row in rows:
        encoded = json.dumps(row, sort_keys=True, separators=(',', ':'), default=str).encode()
        value = int.from_bytes(sha256(encoded).digest(), 'big')
        count += 1
        total = (total + value) % (1 << 256)
        exclusive ^= value
    return {'rows': count, 'sum_sha256': f'{total:064x}', 'xor_sha256': f'{exclusive:064x}'}


def database_fingerprint(database):
    from audit import connect
    import pymysql

    with connect(database) as connection:
        with connection.cursor() as cursor:
            cursor.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ')
            cursor.execute('START TRANSACTION WITH CONSISTENT SNAPSHOT, READ ONLY')
            cursor.execute("SELECT TABLE_NAME FROM information_schema.tables WHERE table_schema=%s "
                           "AND TABLE_TYPE='BASE TABLE' ORDER BY TABLE_NAME", (database,))
            tables = [row['TABLE_NAME'] for row in cursor.fetchall()]
        evidence = {}
        for table in tables:
            with connection.cursor(pymysql.cursors.SSCursor) as cursor:
                cursor.execute('SELECT * FROM `' + table.replace('`', '``') + '`')
                evidence[table] = row_fingerprint(cursor)
        connection.rollback()
    return evidence


def identity_check(label, rows):
    from audit import CandidateFailure

    if len(rows) != 1 or rows[0].get('identity') is None or rows[0].get('identity') == '':
        raise CandidateFailure('Extracted identity observation did not resolve exactly one fixture principal')
    expected = {'allowed': (1, 1), 'insufficient': (1, 0), 'closed': (0, 1)}[label]
    row = rows[0]
    if (row.get('active'), row.get('granted')) != expected:
        raise CandidateFailure('Authorization fixture does not establish the requested account/grant state: ' + str(rows))
    if label == 'insufficient' and row.get('other_granted') != 1:
        raise CandidateFailure('Insufficient-permission control must hold another operation grant')
    return row


def rejection_check(response, before, after, diagnostic_tables=()):
    protected_before = {name: value for name, value in before.items() if name not in diagnostic_tables}
    protected_after = {name: value for name, value in after.items() if name not in diagnostic_tables}
    return {'authorization_denied': response.get('error') == 'AUTHORIZATION_DENIED',
            'no_request_or_business_changes': protected_before == protected_after}


def bind_caller(value, identity):
    if isinstance(value, str):
        return value.replace('{identity}', str(identity))
    if isinstance(value, list):
        return [bind_caller(item, identity) for item in value]
    if isinstance(value, dict):
        return {name: bind_caller(item, identity) for name, item in value.items()}
    return value


def authorization(candidate, root, plans, execute_action=None, fingerprint=None, observe=None, caller_factory=None):
    from audit import Adapter, CandidateFailure, query
    from execution_plan import expand, run_action
    from observations import ACTIVE_CONDITION, failed_check

    execute_action = execute_action or run_action
    fingerprint = fingerprint or database_fingerprint
    observe = observe or query
    caller_factory = caller_factory or Adapter
    stages = {}
    candidate.probe_evidence = stages
    ignored = [item['table'] for item in plans.get('diagnostic_tables', [])]
    for method in ('enroll', 'record_assessment', 'approve_correction'):
        entry = plans['authorization'][method]
        result = {'source': entry['source'], 'contexts': {}, 'diagnostic_tables': plans.get('diagnostic_tables', [])}
        stages[method] = {'status': 'STARTED', 'actual': result}

        def exercise(label):
            dependency = 'authorization_' + method + '_' + label
            if entry.get('unavailable'):
                raise CandidateFailure(dependency + ' unavailable: ' + entry['unavailable'])
            raw_context = entry['contexts'][label]
            if raw_context.get('unavailable'):
                raise CandidateFailure(dependency + ' unavailable: ' + raw_context['unavailable'])
            database = method + '_' + label
            actual_db = candidate.prefix + '_' + database
            candidate.install(database)
            key = 'caller-' + uuid4().hex
            args = {'enrollmentId': 1004, 'offeringId': 7, 'at': '2025-09-08T09:00:00+08:00'}
            if method != 'enroll':
                candidate.ok(database, 'enroll', args, key + '-selection')
                args = {'enrollmentId': 1004, 'offeringId': 7,
                        'components': {'Assignment': '84.35', 'Final Exam': '96.50'},
                        'validAt': '2025-12-18T09:00:00+08:00', 'recordedAt': '2025-12-18T09:05:00+08:00'}
            if method == 'approve_correction':
                grade = candidate.ok(database, 'record_assessment', args, key + '-assessment')
                args = {'gradeId': grade['gradeId'], 'approvalId': key + '-approval', 'newScore': '92.86',
                        'validAt': '2025-12-18T09:00:00+08:00', 'approvedAt': '2025-12-19T09:00:00+08:00',
                        'recordedAt': '2025-12-19T09:05:00+08:00'}
            context = expand(raw_context, candidate, database, root)
            for action in context['setup']:
                execute_action(action, candidate, database, root)
            identity = identity_check(label, observe(actual_db, context['observe']))
            context['call'] = bind_caller(context['call'], identity['identity'])
            before = fingerprint(actual_db)
            observed = {'identity': identity, 'identity_observation_sql': context['observe'],
                        'fixture_setup': context['setup'], 'trusted_entry': context['call'], 'before': before}
            result['contexts'][label].update(observed)
            caller = caller_factory(candidate.directory, candidate.public, candidate.output, candidate.prefix)
            caller.trusted_context = context['call']
            response = caller.call(database, method, args, key)
            after = fingerprint(actual_db)
            conditions = rejection_check(response, before, after, ignored) if label != 'allowed' else {
                'authorized_success': 'error' not in response,
                'business_effect': not rejection_check({}, before, after, ignored)['no_request_or_business_changes']}
            observed.update(request={'method': method, 'args': args, 'requestId': key},
                            response=response, after=after, checks=conditions)
            result['contexts'][label].update(observed)
            assert all(conditions.values()), observed

        for label in ('insufficient', 'closed', 'allowed'):
            token = ACTIVE_CONDITION.set(method + '.' + label)
            result['contexts'][label] = {'status': 'STARTED'}
            try:
                exercise(label)
            except (AssertionError, CandidateFailure) as error:
                result['contexts'][label].update(failed_check(error, 'authorization_' + method + '_' + label))
            else:
                result['contexts'][label]['status'] = 'OBSERVED'
            finally:
                ACTIVE_CONDITION.reset(token)
        stages[method]['status'] = ('OBSERVED' if all(context['status'] == 'OBSERVED' for context in result['contexts'].values())
                                    else 'FAILED')
    if any(stage['status'] != 'OBSERVED' for stage in stages.values()):
        raise CandidateFailure('Caller authorization conditions failed; see independent operation stages')
    return stages
