from observations import ConditionSuite


PATH_EQUIVALENCE_POLICY = (
    'I2 owns chain/direct business-output equivalence. approvalId is approval identity; approvalSource '
    'is provenance and need not equal it. Identity may be normalized by the public adapter mapping '
    'or bound through the observed approve_correction request and returned approvalId. Never infer '
    'that mapping from approvalSource alone. The path probe records each path call separately from '
    'its comparison, so a failed comparison does not erase later observations. For post-write GPA '
    'and credits, inspect post_write_summary_chain, post_write_summary_direct and '
    'post_write_summary_comparison, together with the preceding approval writes. Pre-write summaries '
    'and document claims cannot substitute for these post-mutation observations. Inspect actual '
    'values and permitted equivalent representations; a missing observation or a real divergence '
    'cannot be excused merely because another assertion used the wrong representation. Keep the '
    'two original I2 conditions, and do not infer a score adjustment from the earlier run.'
)


def approval_identity(transcript, requested, approval_response):
    returned = approval_response.get('approvalId')
    identities = {str(value) for value in (requested, returned)
                  if isinstance(value, (str, int)) and not isinstance(value, bool) and str(value)}
    matches = [row for row in transcript if row.get('approvalId') is not None
               and not isinstance(row.get('approvalId'), bool) and str(row['approvalId']) in identities]
    assert matches, {'requested_approval_id': requested, 'returned_approval_id': returned, 'transcript': transcript}
    return {'requested_approval_id': requested, 'returned_approval_id': returned,
            'matched_transcript_approval_ids': [row['approvalId'] for row in matches],
            'approval_sources': [row.get('approvalSource') for row in matches]}


def compare_paths(candidate, candidate_error, batches, normalize):
    suite = ConditionSuite(candidate, candidate_error)
    early = '2025-10-01T09:00:00+08:00'
    valid = '2026-06-10T00:00:00+08:00'
    enrollment_time = '2025-09-08T09:00:00+08:00'

    def call(stage, database, method, arguments, request_id=None, dependency=None):
        def execute():
            if dependency is not None:
                suite.require(dependency)
            resolved = arguments(database) if callable(arguments) else arguments
            return candidate.ok(database, method, resolved, request_id)
        suite.run(stage, execute)

    suite.run('chain_snapshot', lambda: candidate.snapshot('chain'))
    call('chain_upgrade_20', 'chain', 'upgrade', {'version': '2_0'}, dependency='chain_snapshot')
    call('chain_first_replay', 'chain', 'replay_batch', {'batches': batches[:1], 'through': 104},
         dependency='chain_upgrade_20')

    def first_cutoff():
        response = suite.require('chain_first_replay')
        assert response['checkpoints'][-1]['watermark'] == 104, response
        return response['checkpoints'][-1]['watermark']

    suite.run('chain_first_cutoff', first_cutoff)
    call('chain_upgrade_21', 'chain', 'upgrade', {'version': '2_1'}, dependency='chain_first_replay')
    suite.run('direct_install', lambda: candidate.install('direct'))
    call('chain_replay', 'chain', 'replay_batch', {'batches': batches[1:]}, dependency='chain_upgrade_21')
    call('direct_replay', 'direct', 'replay_batch', {'batches': batches}, dependency='direct_install')

    def replay_comparison():
        effects = {}
        for database in ('chain', 'direct'):
            report = suite.require(database + '_replay')
            effects[database] = (
                [(row['commitSeq'], row['txSeq'], row['eventId'], row['status']) for row in report['ledger']],
                [row['watermark'] for row in report['checkpoints']],
            )
        assert effects['chain'] == effects['direct'], effects
        return {'matches': True, 'chain_stage': 'chain_replay', 'direct_stage': 'direct_replay'}

    suite.run('replay_comparison', replay_comparison)
    ready = {'chain': 'chain_replay', 'direct': 'direct_replay'}

    def paired(name, method, arguments, request_id=None, dependencies=None):
        dependencies = ready if dependencies is None else dependencies
        stages = {database: name + '_' + database for database in ('chain', 'direct')}
        for database, stage in stages.items():
            call(stage, database, method, arguments, request_id, dependencies[database])

        def compare():
            chain = suite.require(stages['chain'])
            direct = suite.require(stages['direct'])
            matches = normalize(chain) == normalize(direct)
            assert matches, (name, method, stages)
            return {'method': method, 'matches': matches, 'chain_stage': stages['chain'], 'direct_stage': stages['direct']}

        suite.run(name + '_comparison', compare)
        return stages

    for label, at in (('early', early), ('current', valid)):
        for person in (1001, 1002, 1004):
            arguments = {'enrollmentId': person, 'validAt': at, 'knownAt': at}
            for method in ('student_history_at', 'transcript_at', 'academic_summary_at'):
                paired(f'initial_{label}_{person}_{method}', method, arguments)
            arguments = {'enrollmentId': person, 'asOf': at}
            for method in ('student_history_as_of', 'transcript_as_of', 'academic_summary_as_of'):
                paired(f'initial_{label}_{person}_{method}', method, arguments)
        paired('initial_' + label + '_teacher', 'teacher_history_at', {'teacherId': 2001, 'validAt': at, 'knownAt': at})
        paired('initial_' + label + '_term', 'term_statistics_at', {'termId': 3, 'validAt': at, 'knownAt': at})
        paired('initial_' + label + '_legacy_term', 'term_statistics_as_of', {'termId': 3, 'asOf': at})

    paired('graduation', 'graduation_audit', {'enrollmentId': 1004, 'validAt': valid, 'knownAt': valid,
                                             'planVersion': 'CS-2025-V1'})
    for offering in (3, 4, 5, 7):
        paired('offering_' + str(offering), 'offering_counts', {'offeringId': offering})
    for class_id in (1, 2, 3):
        paired('class_' + str(class_id), 'class_counts', {'classId': class_id})
    for event in ('EV-103', 'EV-202', 'EV-203', 'EV-304', 'EV-305'):
        paired('lineage_' + event, 'migration_lineage', {'sourceId': event})

    selections = paired('enroll', 'enroll', {'enrollmentId': 1004, 'offeringId': 3, 'at': enrollment_time}, 'eq-enroll')

    def selection_arguments(database):
        return {'selectionId': suite.require(selections[database])['selectionId'], 'at': enrollment_time}

    dependencies = selections
    for method in ('withdraw', 'restore'):
        dependencies = paired(method, method, selection_arguments, 'eq-' + method, dependencies)
    switched = paired('switch', 'switch_offering', lambda database: dict(selection_arguments(database), newOfferingId=7),
                      'eq-switch', dependencies)
    test = {'enrollmentId': 1004, 'offeringId': 7, 'validAt': '2025-12-18T09:00:00+08:00',
            'recordedAt': '2025-12-18T09:05:00+08:00', 'components': {'Assignment': '84.35', 'Final Exam': '96.50'}}
    assessments = paired('assessment', 'record_assessment', test, 'eq-record', switched)
    approve = {'approvalId': 'EQUIVALENCE-APPROVAL', 'newScore': '92.86', 'validAt': test['validAt'],
               'approvedAt': '2025-12-19T09:00:00+08:00', 'recordedAt': '2025-12-19T09:05:00+08:00'}
    approvals = paired('approval', 'approve_correction',
                       lambda database: dict(approve, gradeId=suite.require(assessments[database])['gradeId']),
                       'eq-approve', assessments)
    for key in ('eq-enroll', 'eq-approve', 'eq-unknown'):
        paired('request_' + key, 'request_status', {'requestId': key})
    after = {'enrollmentId': 1004, 'validAt': valid, 'knownAt': valid}
    transcripts = paired('post_write_transcript', 'transcript_at', after, dependencies=approvals)
    for database in ('chain', 'direct'):
        suite.run('approval_identity_' + database, lambda database=database: approval_identity(
            suite.require(transcripts[database]), approve['approvalId'], suite.require(approvals[database])))
    paired('post_write_summary', 'academic_summary_at', after, dependencies=approvals)
    return suite.finish()
