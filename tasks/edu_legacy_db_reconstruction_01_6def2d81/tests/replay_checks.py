import json
import random

from observations import ConditionSuite
from scoring import canonical


OPERATIONS = {'ENROLL', 'WITHDRAW', 'RESTORE', 'SWITCH_OFFERING', 'GRADE_RECORDED',
              'GRADE_APPROVED', 'GRADE_REJECTED', 'GRADE_REVOKED', 'EXEMPTION',
              'SUBSTITUTION_APPROVED', 'AFFILIATION_CHANGED'}


def business_state(candidate, database):
    return {'counts': {str(offering): candidate.ok(database, 'offering_counts', {'offeringId': offering})
                       for offering in (3, 4, 5, 6, 7)},
            'transcript': candidate.ok(database, 'transcript_at', {'enrollmentId': 1002,
                'validAt': '2026-06-10', 'knownAt': '2026-06-10'})}


def watermark(response):
    return response['checkpoints'][-1]['watermark']


def require_equal(before, after):
    assert canonical(before) == canonical(after), {'before': before, 'after': after}
    return {'before': before, 'after': after}


def source_replay(candidate):
    from audit import BATCHES, CandidateFailure
    suite = ConditionSuite(candidate, CandidateFailure)
    database = 'events'
    suite.run('install', lambda: candidate.install(database))
    def initial():
        suite.require('install')
        return business_state(candidate, database)
    suite.run('snapshot_business_state', initial)
    old = json.loads((candidate.public / 'change_batches' / BATCHES[0]).read_text().splitlines()[0])
    old.update(commitSeq=99, txId='AUDIT-OLD', eventId='AUDIT-OLD')
    def first_delivery():
        suite.require('install')
        return candidate.ok(database, 'replay_batch', {'batches': BATCHES[2:], 'events': [old]})
    suite.run('out_of_order_delivery', first_delivery)
    def absorbed():
        response = suite.require('out_of_order_delivery')
        before = suite.require('snapshot_business_state')
        after = business_state(candidate, database)
        require_equal(before, after)
        assert watermark(response) == 100, response
        matches = [row for row in response['ledger'] if row['eventId'] == 'AUDIT-OLD']
        assert matches and all(row['status'] not in {'MIGRATED', 'PENDING_TX'} for row in matches), matches
        return {'event': old, 'disposition': matches, 'before': before, 'after': after}
    suite.run('snapshot_absorption', absorbed)
    def completion():
        suite.require('out_of_order_delivery')
        return candidate.ok(database, 'replay_batch', {'batches': BATCHES[:2]})
    suite.run('complete_delivery', completion)
    def complete_checks():
        response = suite.require('complete_delivery')
        ledger = {(row['commitSeq'], row['eventId']): row for row in response['ledger']}
        for key in ((103, 'EV-103'), (104, 'EV-104'), (203, 'EV-203')):
            assert ledger[key]['status'] == 'MIGRATED' and ledger[key]['result'], ledger
        assert all(ledger[commit, 'EV-204']['status'] == 'QUARANTINED' for commit in (204, 205)), ledger
        assert ledger[201, 'EV-103']['status'] == 'DUPLICATE_IGNORED', ledger
        assert watermark(response) == 304, response
        return response
    suite.run('cross_batch_completion', complete_checks)
    def repeat():
        first = suite.require('complete_delivery')
        before = business_state(candidate, database)
        response = candidate.ok(database, 'replay_batch', {'batches': BATCHES})
        after = business_state(candidate, database)
        return {'first': first, 'repeated': response, 'before': before, 'after': after}
    suite.run('duplicate_delivery', repeat)
    def repeat_checks():
        result = suite.require('duplicate_delivery')
        require_equal(result['before'], result['after'])
        assert watermark(result['first']) == watermark(result['repeated']), result
        return result
    suite.run('duplicate_business_effects', repeat_checks)
    for known, score in [('2025-12-23T00:00:00+08:00', '78.00'), ('2025-12-26T00:00:00+08:00', '80.00')]:
        def history(known=known, score=score):
            suite.require('complete_delivery')
            rows = candidate.ok(database, 'transcript_at', {'enrollmentId': 1002,
                'validAt': '2025-12-21T00:00:00+08:00', 'knownAt': known})
            values = [row['score'] for row in rows if row['courseCode'] == 'GA']
            assert [canonical(value, 'score') for value in values] == [canonical(score, 'score')], {'expected': score, 'rows': rows}
            return rows
        suite.run('posted_' + known, history)
    return suite.finish()


def predicted_watermark(received, skips):
    predicted = 100
    while True:
        slot = predicted + 1
        skip = next((row for row in skips if row['from'] <= slot <= row['through']), None)
        if skip:
            predicted = skip['through']
            continue
        group = received.get(slot)
        if not group or len(group) != next(iter(group.values()))['txSize']:
            return predicted
        predicted = slot


def pending_violations(response, events):
    by_key = {(row['commitSeq'], row['eventId']): row for row in events}
    identities, deliveries = {}, {}
    for row in events:
        identity = (row['sourceSystem'], row['eventId'])
        payload = {name: row.get(name) for name in ('operation', 'aggregateType', 'aggregateId', 'entityVersion',
                                                  'effectiveAt', 'approvedAt', 'recordedAt', 'payload')}
        identities.setdefault(identity, set()).add(json.dumps(payload, sort_keys=True))
        deliveries[identity] = deliveries.get(identity, 0) + 1
    invalid_transactions = {(event['sourceSystem'], event['txId']) for event in events
                            if event['operation'] not in OPERATIONS or
                            len(identities[(event['sourceSystem'], event['eventId'])]) > 1}
    violations = []
    for row in response['ledger']:
        if row['commitSeq'] <= watermark(response) or row['status'] == 'PENDING_TX':
            continue
        event = by_key.get((row['commitSeq'], row['eventId']))
        if event is not None:
            identity = (event['sourceSystem'], event['eventId'])
            if row['status'] == 'QUARANTINED' and (event['sourceSystem'], event['txId']) in invalid_transactions:
                continue
            if row['status'] == 'DUPLICATE_IGNORED' and deliveries[identity] > 1 and len(identities[identity]) == 1:
                continue
        violations.append(row)
    return violations


def migration_state(candidate):
    from audit import BATCHES, CandidateFailure
    suite = ConditionSuite(candidate, CandidateFailure)
    source = [json.loads(line) for name in BATCHES
              for line in (candidate.public / 'change_batches' / name).read_text().splitlines()]
    skips = json.loads((candidate.public / 'batch_watermarks.json').read_text())['declared_skips']
    for seed in (23, 197, 541):
        database = 'delivery' + str(seed)
        install = database + '_install'
        suite.run(install, lambda database=database: candidate.install(database))
        ordered = source.copy()
        random.Random(seed).shuffle(ordered)
        received, delivered = {}, []
        last = None
        for offset in range(0, len(ordered), 3):
            chunk = ordered[offset:offset + 3]
            delivered.extend(chunk)
            for event in chunk:
                received.setdefault(event['commitSeq'], {})[event['txSeq']] = event
            expected = predicted_watermark(received, skips)
            label = database + '_chunk_' + str(offset)
            def delivery(chunk=chunk, database=database, install=install):
                suite.require(install)
                return candidate.ok(database, 'replay_batch', {'events': chunk})
            suite.run(label, delivery)
            def check(label=label, expected=expected, delivered=delivered.copy()):
                response = suite.require(label)
                assert watermark(response) == expected, {'expected': expected, 'response': response}
                invalid = pending_violations(response, delivered)
                assert not invalid, invalid
                return {'expected_watermark': expected, 'response': response, 'delivered': delivered}
            suite.run(label + '_semantics', check)
            last = label
        def repeat(database=database, last=last, ordered=ordered):
            response = suite.require(last)
            before = business_state(candidate, database)
            replayed = candidate.ok(database, 'replay_batch', {'events': ordered})
            after = business_state(candidate, database)
            return {'first': response, 'replayed': replayed, 'before': before, 'after': after}
        label = database + '_repeat'
        suite.run(label, repeat)
        def final(label=label):
            result = suite.require(label)
            require_equal(result['before'], result['after'])
            assert watermark(result['first']) == watermark(result['replayed']) == 304, result
            return result
        suite.run(database + '_final', final)
    return suite.finish()
