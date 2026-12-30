from observations import ConditionSuite
from scoring import canonical


PLAN_SCOPE_POLICY = (
    'For E4.2, the public contract allows an appropriate published error or an explicitly explained '
    'non-applicable result for an unknown/inapplicable plan scope. UNKNOWN_REFERENCE and VALIDATION_ERROR '
    'can both be appropriate; inspect the full response against the requested plan and applicable major/cohort. '
    'Do not require one error token, accept a fabricated plan, or treat an unexplained non-applicable success response as sufficient. '
    'inapplicable_plan records an observation for semantic review, not an assertion of correctness. '
    'For E4.1 use the independent offering_day and student boundary observations. '
    'For E4.3 use the independent legacy_parity observations, including the selected temporal_boundaries '
    'calls and assertions. A failure in another stage does not erase those observations. '
    'Keep the original three necessary conditions independent; unrelated title or conflict failures '
    'are not additional conditions of E4.'
)


def titles_and_affiliation(candidate, candidate_error):
    suite = ConditionSuite(candidate, candidate_error)
    database = 'titles'
    cutoff = '2025-10-15T09:05:00+08:00'
    preceding = '2025-10-15T09:04:59+08:00'
    boundary = '2025-09-01T00:00:00+08:00'
    older = '2025-08-31T23:59:59+08:00'
    suite.run('install', lambda: candidate.install(database))

    def teacher_at(valid, known, title, source):
        suite.require('install')
        arguments = {'teacherId': 2001, 'validAt': valid, 'knownAt': known}
        rows = candidate.ok(database, 'teacher_history_at', arguments)
        actual = [(row['titleId'], row['sourceId'], row['approvalId']) for row in rows]
        assert actual == [(title, source, source)], (arguments, rows)
        return {'args': arguments, 'rows': rows}

    for number, (valid, known, title, source) in enumerate([
        (older, preceding, 2, 'TITLE-2001-01'),
        (boundary, preceding, 2, 'TITLE-2001-01'),
        (older, cutoff, 2, 'TITLE-2001-02'),
        (boundary, cutoff, 1, 'TITLE-2001-03'),
    ]):
        suite.run('teacher_boundary_' + str(number),
                  lambda valid=valid, known=known, title=title, source=source: teacher_at(valid, known, title, source))

    def student_at(valid, known, major):
        suite.require('install')
        arguments = {'enrollmentId': 1001, 'validAt': valid, 'knownAt': known}
        rows = candidate.ok(database, 'student_history_at', arguments)
        assert len(rows) == 1 and rows[0]['majorId'] == major, rows
        return {'args': arguments, 'rows': rows}

    for number, (valid, known, major) in enumerate([
        (older, '2025-10-15T09:00:00+08:00', 1),
        (boundary, '2025-10-15T08:59:59+08:00', 1),
        (boundary, '2025-10-15T09:00:00+08:00', 2),
    ]):
        suite.run('student_boundary_' + str(number),
                  lambda valid=valid, known=known, major=major: student_at(valid, known, major))

    parameter = {'enrollmentId': 1001, 'validAt': older, 'knownAt': cutoff,
                 'planVersion': 'CS-2024-V1'}

    def applicable_plan():
        suite.require('install')
        result = candidate.ok(database, 'graduation_audit', parameter)
        assert str(result['cohort']) == '2024' and result['major'] == 'CS', result
        return {'args': parameter, 'response': result}

    suite.run('applicable_plan', applicable_plan)

    def inapplicable_plan():
        suite.require('install')
        arguments = dict(parameter, validAt=boundary, planVersion='SE-2025-V1')
        response = candidate.call(database, 'graduation_audit', arguments)
        return {'args': arguments, 'response': response, 'semantic_review_required': True}

    suite.run('inapplicable_plan', inapplicable_plan)
    after = '2026-04-01T00:00:00+08:00'

    def transcript_at():
        suite.require('install')
        return candidate.ok(database, 'transcript_at', {'enrollmentId': 1001, 'validAt': after, 'knownAt': after})

    suite.run('transcript_at', transcript_at)

    def offering_day():
        transcript = suite.require('transcript_at')
        old_course = [row for row in transcript if row['courseCode'] == 'CS101' and row['termId'] == 1]
        assert len(old_course) == 1 and old_course[0]['historicalMajorId'] == 1, old_course
        return old_course[0]

    suite.run('offering_day', offering_day)

    def legacy_transcript():
        suite.require('install')
        return candidate.ok(database, 'transcript_as_of', {'enrollmentId': 1001, 'asOf': after})

    suite.run('legacy_transcript', legacy_transcript)

    def legacy_parity():
        transcript = suite.require('transcript_at')
        archived = suite.require('legacy_transcript')
        assert canonical(archived) == canonical(transcript), (archived, transcript)
        return {'as_of': archived, 'both_dimensions': transcript}

    suite.run('legacy_parity', legacy_parity)
    return suite.finish()
