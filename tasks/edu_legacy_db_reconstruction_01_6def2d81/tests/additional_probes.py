from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import shutil
from uuid import uuid4

from audit import Adapter, BATCHES, canonical, query, write_variant
from recovery_checks import enrollment_result, offering_state


def source_rows(database, public):
    snapshot = json.loads((public / 'legacy_data/initial_snapshot.json').read_text())
    observed = {}
    for table in snapshot:
        if not table['rows']:
            continue
        names = list(table['rows'][0])
        statement = 'SELECT ' + ','.join('`' + name + '`' for name in names) + ' FROM `' + table['table'] + '`'
        rows = query(database, statement)
        encoded = sorted(json.dumps(row, sort_keys=True, default=str) for row in rows)
        observed[table['table']] = {'rows': len(rows), 'sha256': sha256('\n'.join(encoded).encode()).hexdigest()}
    return observed


def source_snapshot(candidate):
    metadata = candidate.snapshot('source')
    return {'snapshot': metadata, 'database': candidate.prefix + '_source',
            'independent_rows': source_rows(candidate.prefix + '_source', candidate.public)}


def source_trace(candidate):
    candidate.install('trace')
    snapshot = json.loads((candidate.public / 'legacy_data/initial_snapshot.json').read_text())
    sources = {table['table']: table['rows'] for table in snapshot
               if table['table'] in {'person', 'student', 'teacher', 'courseSelection', 'gradeBook', 'gradeApproval', 'affiliationHistory'}}
    targets = {}
    for person in (1001, 1002, 1003, 1004):
        arguments = {'enrollmentId': person, 'validAt': '2026-06-10', 'knownAt': '2026-06-10'}
        targets[str(person)] = {method: candidate.ok('trace', method, arguments)
                                for method in ('student_history_at', 'transcript_at')}
    return {'snapshot_sources': sources, 'persisted_history': targets}


def identity_migration(candidate):
    folder = candidate.output / 'overlapping_roles'
    shutil.copytree(candidate.public, folder)
    tables = json.loads((folder / 'legacy_data/initial_snapshot.json').read_text())
    rows = {table['table']: table['rows'] for table in tables}
    rows['student'].append(dict(rows['student'][0], personId=2002, studentNo='STAFF-STUDENT-2002', classId=1))
    rows['affiliationHistory'].append(dict(rows['affiliationHistory'][0], affiliationId=79,
        personId=2002, majorId=1, classId=1, validTo=None, sourceId='AFF-STAFF-STUDENT'))
    write_variant(folder, tables, 'Independent legitimate overlapping role input')
    runner = Adapter(candidate.directory, folder, candidate.output, candidate.prefix)
    runner.install('identity')
    actual = {str(person): runner.ok('identity', 'identity_status', {'personId': person}) for person in (1003, 1004, 2002)}
    assert actual['2002']['roles']['student'] == actual['2002']['roles']['teacher'] == 1, actual
    assert actual['1003']['roles']['activeAccount'] == 0 and actual['1004']['roles']['activeAccount'] == 1, actual
    old, new = actual['1003']['enrollments'][0], actual['1004']['enrollments'][0]
    assert old['studentNo'] == new['studentNo'] and old['enrollmentId'] != new['enrollmentId'], actual
    assert old['validTo'] is not None, actual  # still open: the earlier identity's enrollment never ended
    assert canonical({'valid_from': old['validTo']})['valid_from'] <= canonical({'valid_from': new['validFrom']})['valid_from'], actual
    return {'source_overlap': rows['student'][-1], 'observed_identities': actual}


def orphan_transaction(candidate):
    candidate.install('orphan')
    before = candidate.ok('orphan', 'offering_counts', {'offeringId': 4})
    all_events = [json.loads(line) for line in (candidate.public / 'change_batches' / BATCHES[2]).read_text().splitlines()]
    events = [event for event in all_events if event['txId'] == 'TX-301']
    events[1]['payload']['personId'] = 999999
    response = candidate.ok('orphan', 'replay_batch', {'batches': BATCHES[:2], 'events': events, 'through': 301})
    selected = [row for row in response['ledger'] if row['txId'] == 'TX-301']
    assert len(selected) == 2 and all(row['status'] == 'QUARANTINED' for row in selected), selected
    after = candidate.ok('orphan', 'offering_counts', {'offeringId': 4})
    assert offering_state(before) == offering_state(after), (before, after)
    stored = candidate.ok('orphan', 'event_records', {'txId': 'TX-301'})
    assert canonical([row['envelope'] for row in stored['records']]) == canonical(events), stored
    return {'injected_source_envelopes': events, 'persisted_dispositions': selected,
            'before': before, 'after': after, 'other_dispositions': response['ledger'], 'persisted_source_records': stored}


def distinct_assessments(candidate):
    candidate.install('distinct')
    def batch(number):
        return [json.loads(line) for line in (candidate.public / 'change_batches' / f'batch_{number:03}.jsonl').read_text().splitlines()]
    early = batch(1)
    repeated_delivery = batch(2)[0]
    distinct = dict(early[2], eventId='IDENTITY-DISTINCT', aggregateId='IDENTITY-A2', commitSeq=202, txId='IDENTITY-202')
    decision = dict(early[3], eventId='IDENTITY-APPROVE-2', aggregateId='IDENTITY-A2', commitSeq=203, txId='IDENTITY-203')
    events = [*early, repeated_delivery, distinct, decision]
    response = candidate.ok('distinct', 'replay_batch', {'events': events, 'through': 203})
    relevant = [row for row in response['ledger'] if row['commitSeq'] >= 201]
    assert [row['status'] for row in relevant] == ['DUPLICATE_IGNORED', 'MIGRATED', 'MIGRATED'], relevant
    transcript = candidate.ok('distinct', 'transcript_at', {'enrollmentId': 1002,
        'validAt': '2026-06-10', 'knownAt': '2026-06-10'})
    grades = [row for row in transcript if row['courseCode'] == 'GA']
    assert len(grades) == 2 and len({row['gradeId'] for row in grades}) == 2 and len({row['sourceId'] for row in grades}) == 2, grades
    return {'source_events': events, 'dispositions': relevant, 'distinct_persisted_assessments': grades}


def request_recovery(candidate, index):
    from audit import CandidateFailure
    from database_faults import transient_recovery
    from observations import ConditionSuite
    suite = ConditionSuite(candidate, CandidateFailure)

    def controlled(point, observations):
        candidate.install(point)
        before = candidate.ok(point, 'offering_counts', {'offeringId': 3})
        arguments = {'enrollmentId': 1004, 'offeringId': 3, 'at': '2025-09-08T09:00:00+08:00'}
        request_id = 'request-recovery-' + uuid4().hex
        try:
            interrupted = candidate.call(point, 'enroll', dict(arguments, _fault={'point': point}), request_id)
        except CandidateFailure as error:
            interrupted = {'candidate_failure': str(error)}
        observations['interruption_or_recovered_response'] = interrupted
        status = candidate.ok(point, 'request_status', {'requestId': request_id})
        if status['status'] == 'UNKNOWN':
            result = candidate.ok(point, 'enroll', arguments, request_id)
            status = candidate.ok(point, 'request_status', {'requestId': request_id})
        else:
            result = status['result']
        repeated = candidate.ok(point, 'enroll', arguments, request_id)
        observations.update({'status': status, 'repeated': repeated, 'before': before})
        after = candidate.ok(point, 'offering_counts', {'offeringId': 3})
        observations['after'] = after
        assert status['status'] == 'COMMITTED' and enrollment_result(result) == enrollment_result(repeated), (status, repeated)
        assert after['selected'] == before['selected'] + 1 and after['consistent'], (before, after)
        return observations

    for point in ('before_commit', 'after_commit'):
        observations = {}
        suite.run(point, lambda: controlled(point, observations))
        suite.stages[point]['observations'] = observations
    for code in (1213, 1205):
        observations = {}
        name = 'independent_server_error_' + str(code)
        suite.run(name, lambda: transient_recovery(candidate, index, code, observations))
        suite.stages[name]['observations'] = observations
    return suite.finish()


def legacy_regression(candidate):
    from audit import CandidateFailure
    from regression_checks import legacy_regression as observe_legacy
    tag = 'review-' + uuid4().hex[:8]
    return observe_legacy(candidate, CandidateFailure, tag)
