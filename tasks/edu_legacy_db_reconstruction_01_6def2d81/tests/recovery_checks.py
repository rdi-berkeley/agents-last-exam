from concurrent.futures import ThreadPoolExecutor
import json
import threading

from observations import ConditionSuite
from scoring import canonical


def enrollment_result(value):
    if isinstance(value, dict) and 'selectionId' in value and 'status' in value:
        return {'selectionId': str(value['selectionId']), 'status': canonical(value['status'], 'state')}
    return canonical(value)


def offering_state(value):
    return {key: value[key] for key in ('capacity', 'selected', 'tracked', 'consistent')}


def replay_business(response):
    ledger = []
    for row in response['ledger']:
        entry = {key: row[key] for key in ('commitSeq', 'txSeq', 'txId', 'eventId', 'status')}
        result = row['result']
        entry['selection_effect'] = enrollment_result(result) if isinstance(result, dict) and 'selectionId' in result else None
        ledger.append(entry)
    return canonical({'ledger': ledger, 'checkpoints': [row['watermark'] for row in response['checkpoints']]})


def fault_recovery(candidate, candidate_error, batches):
    suite = ConditionSuite(candidate, candidate_error)
    for point in ('before_commit', 'after_commit'):
        prefix = point + '_'
        suite.run(prefix + 'install', lambda: candidate.install(point))

        def call(name, method, arguments, dependency='install', interrupt=False):
            def execute():
                suite.require(prefix + dependency)
                if interrupt:
                    try:
                        return candidate.call(point, method, arguments)
                    except candidate_error as error:
                        return {'execution_failure': str(error)}
                return candidate.ok(point, method, arguments)
            suite.run(prefix + name, execute)

        counts = {'offeringId': 3}
        replay = {'batches': batches[:1], 'through': 101}
        call('initial', 'offering_counts', counts)
        call('interrupted', 'replay_batch', dict(replay, _fault={'point': point, 'commitSeq': 101}), interrupt=True)
        call('before_recovery', 'offering_counts', counts)

        def interruption():
            result = suite.require(prefix + 'interrupted')
            assert 'error' in result or 'execution_failure' in result, result
            return {'interruption_observed': True}

        def interrupted_effect():
            initial = suite.require(prefix + 'initial')
            before = suite.require(prefix + 'before_recovery')
            assert before['selected'] == initial['selected'] + int(point == 'after_commit'), (initial, before)
            return {'expected_delta': int(point == 'after_commit'), 'observed_delta': before['selected'] - initial['selected']}

        suite.run(prefix + 'interruption_check', interruption)
        suite.run(prefix + 'interrupted_effect', interrupted_effect)
        call('recovered', 'replay_batch', replay)
        call('after_recovery', 'offering_counts', counts)
        call('repeated', 'replay_batch', replay)
        call('after_repeat', 'offering_counts', counts)

        def replay_equivalence():
            recovered = replay_business(suite.require(prefix + 'recovered'))
            repeated = replay_business(suite.require(prefix + 'repeated'))
            assert recovered == repeated, {'recovered_business': recovered, 'repeated_business': repeated}
            return {'business_equal': True, 'diagnostics_compared': False}

        suite.run(prefix + 'repeat_business', replay_equivalence)
        for stage in ('recovered', 'repeated'):
            def checkpoint(stage=stage):
                response = suite.require(prefix + stage)
                assert response['checkpoints'], response
                value = max(row['watermark'] for row in response['checkpoints'])
                assert value == 101, response['checkpoints']
                return {'watermark': value}
            suite.run(prefix + stage + '_checkpoint', checkpoint)
        for stage in ('after_recovery', 'after_repeat'):
            def one_effect(stage=stage):
                initial = suite.require(prefix + 'initial')
                after = suite.require(prefix + stage)
                assert after['selected'] == initial['selected'] + 1 and after['consistent'], (initial, after)
                return {'expected_delta': 1, 'observed_delta': after['selected'] - initial['selected'],
                        'consistent': after['consistent']}
            suite.run(prefix + stage + '_one_effect', one_effect)
    return suite.finish()


def request_replay(candidate, candidate_error):
    suite = ConditionSuite(candidate, candidate_error)
    arguments = {'enrollmentId': 1002, 'offeringId': 3, 'at': '2025-09-08T09:00:00+08:00'}
    suite.run('install', lambda: candidate.install('request'))

    def call(name, method, params, request_id=None, raw=False):
        def execute():
            suite.require('install')
            operation = candidate.call if raw else candidate.ok
            return operation('request', method, params, request_id)
        suite.run(name, execute)

    call('before', 'offering_counts', {'offeringId': 3})

    def concurrent():
        suite.require('install')
        barrier = threading.Barrier(3)

        def same_call(unused):
            barrier.wait(timeout=10)
            return candidate.ok('request', 'enroll', arguments, 'same-request')

        with ThreadPoolExecutor(max_workers=3) as pool:
            return list(pool.map(same_call, range(3)))

    suite.run('concurrent', concurrent)
    call('status', 'request_status', {'requestId': 'same-request'})
    call('conflict', 'enroll', dict(arguments, offeringId=5), 'same-request', raw=True)
    call('after', 'offering_counts', {'offeringId': 3})

    def repeat_result():
        responses = suite.require('concurrent')
        actual = [enrollment_result(value) for value in responses]
        assert all(value == actual[0] for value in actual), actual
        return {'business_results': actual}

    def committed_result():
        status = suite.require('status')
        first = suite.require('concurrent')[0]
        assert status['status'] == 'COMMITTED' and enrollment_result(status['result']) == enrollment_result(first), status
        return {'status': status['status'], 'business_result': enrollment_result(first)}

    def rejected_conflict():
        result = suite.require('conflict')
        assert result.get('error') == 'CONFLICT', result
        return {'conflict_rejected': True}

    def one_effect():
        before = suite.require('before')
        after = suite.require('after')
        assert after['selected'] == before['selected'] + 1 and after['consistent'], (before, after)
        return {'observed_delta': after['selected'] - before['selected'], 'consistent': after['consistent']}

    def expired():
        first = suite.require('concurrent')[0]
        result = candidate.call('request', 'withdraw', {
            'selectionId': first['selectionId'], 'at': '2025-10-16T00:00:00+08:00'}, 'late-withdrawal')
        assert result.get('error') == 'WINDOW_CLOSED', result
        return result

    suite.run('repeat_result', repeat_result)
    suite.run('committed_result', committed_result)
    suite.run('rejected_conflict', rejected_conflict)
    suite.run('one_effect', one_effect)
    suite.run('withdrawal_window', expired)
    return suite.finish()


def atomic_invalid_transaction(candidate, candidate_error, batches):
    suite = ConditionSuite(candidate, candidate_error)
    events = [json.loads(line) for line in (candidate.public / 'change_batches' / batches[2]).read_text().splitlines()]
    members = [event for event in events if event['txId'] == 'TX-301']
    members[1]['payload']['personId'] = 999999
    suite.run('install', lambda: candidate.install('atomic'))

    def call(name, method, arguments):
        def execute():
            suite.require('install')
            return candidate.ok('atomic', method, arguments)
        suite.run(name, execute)

    call('before', 'offering_counts', {'offeringId': 4})
    call('replay', 'replay_batch', {'batches': batches[:2], 'events': members, 'through': 301})
    call('after', 'offering_counts', {'offeringId': 4})

    def quarantined():
        response = suite.require('replay')
        statuses = [row['status'] for row in response['ledger'] if row['txId'] == 'TX-301']
        assert statuses == ['QUARANTINED', 'QUARANTINED'], statuses
        return {'transaction_dispositions': statuses}

    def unchanged():
        before = offering_state(suite.require('before'))
        after = offering_state(suite.require('after'))
        assert before == after, {'before': before, 'after': after}
        return {'held_business_state': after}

    suite.run('quarantined', quarantined)
    suite.run('unchanged_business_state', unchanged)
    return suite.finish()
