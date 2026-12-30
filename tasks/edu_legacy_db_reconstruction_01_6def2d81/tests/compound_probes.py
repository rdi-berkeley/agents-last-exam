from audit import Adapter, BATCHES, CandidateFailure, canonical
from candidate_grade_lifecycle import approval, grade_input, record
from observations import ConditionSuite


def temporal_conditions(candidate):
    suite = ConditionSuite(candidate, CandidateFailure)
    valid = '2026-01-17T10:00:00+08:00'
    arguments = {'enrollmentId': 1001, 'validAt': valid}
    suite.run('historical_install', lambda: candidate.install('history'))

    def historical(known, expected, valid_at=valid):
        suite.require('historical_install')
        rows = candidate.ok('history', 'transcript_at', dict(arguments, knownAt=known, validAt=valid_at))
        scores = [row['score'] for row in rows if row['courseCode'] == 'CS201']
        assert scores == expected, (expected, scores)
        return {'rows': rows, 'expected_scores': expected}

    for name, known, expected in [
        ('before_approval', '2026-01-20T10:04:59+08:00', []),
        ('old_approved_version', '2026-01-20T10:05:00+08:00', ['82.00']),
        ('corrected_history', '2026-03-05T10:05:00+08:00', ['85.00']),
        ('rejected_not_visible', '2026-03-20T10:05:00+08:00', ['85.00']),
    ]:
        suite.run(name, lambda known=known, expected=expected: historical(known, expected))
    suite.run('valid_boundary', lambda: historical('2026-03-21T00:00:00+08:00', [], '2026-01-14T23:59:59+08:00'))

    def parity():
        suite.require('historical_install')
        same = '2026-03-21T00:00:00+08:00'
        old = candidate.ok('history', 'transcript_as_of', {'enrollmentId': 1001, 'asOf': same})
        both = candidate.ok('history', 'transcript_at', dict(arguments, validAt=same, knownAt=same))
        assert canonical(old) == canonical(both), (old, both)
        return {'as_of': old, 'both_dimensions': both}

    suite.run('legacy_parity', parity)
    for number, (date, cutoff, major) in enumerate([
        ('2025-08-31T23:59:59+08:00', '2025-10-20T00:00:00+08:00', 1),
        ('2025-09-01T00:00:00+08:00', '2025-10-14T00:00:00+08:00', 1),
        ('2025-09-01T00:00:00+08:00', '2025-10-20T00:00:00+08:00', 2),
    ]):
        def student_boundary():
            suite.require('historical_install')
            rows = candidate.ok('history', 'student_history_at', {
                'enrollmentId': 1001, 'validAt': date, 'knownAt': cutoff})
            assert len(rows) == 1 and rows[0]['majorId'] == major, (date, cutoff, major, rows)
            return rows
        suite.run('student_boundary_' + str(number), student_boundary)

    def grade_id(database):
        candidate.install(database)
        rows = candidate.ok(database, 'transcript_at', dict(arguments, knownAt='2026-03-21T00:00:00+08:00'))
        matches = [row for row in rows if row['courseCode'] == 'CS201']
        if not matches:
            raise CandidateFailure('Installed transcript lacks CS201')
        return matches[0]['gradeId']

    def conflict():
        identifier = grade_id('conflict')
        result = candidate.call('conflict', 'approve_correction', {
            'gradeId': identifier, 'newScore': '86', 'status': 'APPROVED', 'approvalId': 'AUDIT-SAME-TIME',
            'validAt': '2026-01-15', 'approvedAt': '2026-03-05T10:00:00+08:00',
            'recordedAt': '2026-03-05T10:05:00+08:00'}, 'AUDIT-CONFLICT')
        assert result.get('error') == 'CONFLICT', result
        return result

    suite.run('equal_time_conflict', conflict)

    def revoke():
        identifier = grade_id('revocation')
        return candidate.ok('revocation', 'approve_correction', {
            'gradeId': identifier, 'status': 'REVOKED', 'approvalId': 'AUDIT-REVOCATION',
            'validAt': '2026-01-15', 'approvedAt': '2026-03-25T10:00:00+08:00',
            'recordedAt': '2026-03-25T10:05:00+08:00', 'revokedVersion': 2}, 'AUDIT-REVOCATION')

    suite.run('revocation_write', revoke)
    for name, known, expected in [('revocation_current', '2026-03-25T10:05:00+08:00', ['82.00']),
                                  ('revocation_prior_history', '2026-03-24T00:00:00+08:00', ['85.00'])]:
        def revocation_read():
            suite.require('revocation_write')
            rows = candidate.ok('revocation', 'transcript_at', dict(arguments, knownAt=known))
            scores = [row['score'] for row in rows if row['courseCode'] == 'CS201']
            assert scores == expected, (expected, scores)
            return rows
        suite.run(name, revocation_read)
    return suite.finish()


def lifecycle_conditions(candidate):
    suite = ConditionSuite(candidate, CandidateFailure)
    public = grade_input(candidate.public, candidate.output / 'lifecycle_inputs')
    testing = Adapter(candidate.directory, public, candidate.output, candidate.prefix)
    original = '2025-01-16T09:00:00+08:00'
    end = '2026-06-01T00:00:00+08:00'
    student = {'enrollmentId': 1001, 'validAt': end, 'knownAt': end}
    suite.run('install', lambda: testing.install('assess'))

    def initial():
        suite.require('install')
        rows = testing.ok('assess', 'transcript_at', student)
        values = [row for row in rows if row['courseCode'] == 'CS101' and row['status'] == 'NORMAL']
        assert len(values) == 1 and values[0]['score'] == '50.00', values
        return values

    suite.run('initial_assessment', initial)

    def makeup_write():
        suite.require('install')
        return record(testing, 'assess', 'MAKEUP', 1, original, 'lifecycle-makeup',
                      {'Assignment': '90', 'Final Exam': '90'})

    suite.run('makeup_write', makeup_write)

    def makeup_values():
        makeup = suite.require('makeup_write')
        assert (makeup['rawScore'], makeup['score'], makeup['point']) == ('90.00', '60.00', '1.00'), makeup
        return makeup

    suite.run('makeup_values', makeup_values)
    suite.run('makeup_approval', lambda: approval(testing, 'assess', suite.require('makeup_write'),
                                               'lifecycle-makeup-approved', original, '90.00'))

    def retake():
        suite.require('install')
        when = '2025-12-23T09:00:00+08:00'
        assessment = record(testing, 'assess', 'RETAKE', 2, when, 'lifecycle-retake', {'Final Exam': '42'})
        approval(testing, 'assess', assessment, 'lifecycle-retake-approved', when, '42.00')
        return assessment

    suite.run('retake', retake)

    def history():
        suite.require('makeup_approval')
        suite.require('retake')
        rows = testing.ok('assess', 'transcript_at', student)
        events = [(row['status'], row['score']) for row in rows if row['courseCode'] == 'CS101']
        assert sorted(events) == sorted([('NORMAL', '50.00'), ('MAKEUP', '60.00'), ('RETAKE', '60.00'), ('RETAKE', '42.00')]), events
        assert len({row['gradeId'] for row in rows if row['courseCode'] == 'CS101'}) == 4, rows
        return rows

    suite.run('lifecycle_history', history)

    def gpa():
        suite.require('makeup_approval')
        suite.require('retake')
        result = testing.ok('assess', 'academic_summary_at', student)
        assert (result['gpa'], result['gpaCredits'], result['earnedCredits']) == ('3.09', '17.00', '17.00'), result
        return result

    suite.run('gpa_after_failing_retake', gpa)
    for status, visible_score in [('DEFERRED', None), ('ABSENT', '0.00'), ('CHEATING', '0.00'), ('EXEMPT', None)]:
        database = 'special_' + status.lower()

        def special_setup():
            testing.install(database)
            before = testing.ok(database, 'academic_summary_at', student)
            when = '2026-04-10T09:00:00+08:00'
            pending = record(testing, database, status, 7, when, 'special-record-' + status)
            return {'before': before, 'pending': pending, 'when': when}

        suite.run(status + '_setup', special_setup)

        def pending_hidden():
            pending = suite.require(status + '_setup')['pending']
            rows = testing.ok(database, 'transcript_at', student)
            assert all(row['gradeId'] != pending['gradeId'] for row in rows), rows
            return rows

        suite.run(status + '_pending_hidden', pending_hidden)

        def special_approval():
            state = suite.require(status + '_setup')
            return approval(testing, database, state['pending'], 'special-approve-' + status, state['when'], visible_score)

        suite.run(status + '_approval', special_approval)

        def special_visible():
            suite.require(status + '_approval')
            pending = suite.require(status + '_setup')['pending']
            rows = testing.ok(database, 'transcript_at', student)
            matches = [row for row in rows if row['gradeId'] == pending['gradeId']]
            assert len(matches) == 1 and matches[0]['status'] == status and matches[0]['score'] == visible_score, matches
            return matches

        suite.run(status + '_visible', special_visible)

        def special_gpa():
            suite.require(status + '_approval')
            before = suite.require(status + '_setup')['before']
            after = testing.ok(database, 'academic_summary_at', student)
            assert canonical(after) == canonical(before), (after, before)
            return {'before': before, 'after': after}

        suite.run(status + '_gpa_unchanged', special_gpa)

    def sequence_before():
        suite.require('install')
        return testing.ok('assess', 'academic_summary_at', student)

    suite.run('special_sequence_before', sequence_before)
    for status, visible_score in [('DEFERRED', None), ('ABSENT', '0.00'), ('CHEATING', '0.00'), ('EXEMPT', None)]:
        def sequence_status():
            suite.require('install')
            when = '2026-04-10T09:00:00+08:00'
            pending = record(testing, 'assess', status, 7, when, 'sequence-record-' + status)
            unseen = testing.ok('assess', 'transcript_at', student)
            assert all(row['gradeId'] != pending['gradeId'] for row in unseen), unseen
            approval(testing, 'assess', pending, 'sequence-approve-' + status, when, visible_score)
            rows = testing.ok('assess', 'transcript_at', student)
            matches = [row for row in rows if row['gradeId'] == pending['gradeId']]
            assert len(matches) == 1 and matches[0]['status'] == status and matches[0]['score'] == visible_score, matches
            return matches
        suite.run('special_sequence_' + status, sequence_status)

    def sequence_gpa():
        before = suite.require('special_sequence_before')
        after = testing.ok('assess', 'academic_summary_at', student)
        assert canonical(after) == canonical(before), (after, before)
        return {'before': before, 'after': after}

    suite.run('special_sequence_gpa', sequence_gpa)

    def illegal_approval():
        makeup = suite.require('makeup_write')
        result = testing.call('assess', 'approve_correction', {
            'gradeId': makeup['gradeId'], 'approvalId': 'illegal-state', 'status': 'FORGED',
            'approvedAt': end, 'recordedAt': end, 'newScore': '100'}, 'illegal-state')
        assert result.get('error') == 'VALIDATION_ERROR', result
        return result

    suite.run('illegal_approval', illegal_approval)

    def exemption_setup():
        testing.install('exemptions')
        return testing.ok('exemptions', 'replay_batch', {'batches': BATCHES})

    suite.run('exemption_setup', exemption_setup)
    for name, extra, expected in [('cumulative', {}, ('2.50', '6.00', '6.00')),
                                   ('term', {'termId': 3}, ('3.00', '3.00', '6.00'))]:
        def summary():
            suite.require('exemption_setup')
            result = testing.ok('exemptions', 'academic_summary_at', dict(student, enrollmentId=1002, **extra))
            assert (result['gpa'], result['gpaCredits'], result['earnedCredits']) == expected, result
            return result
        suite.run('exemption_' + name, summary)
    return suite.finish()
