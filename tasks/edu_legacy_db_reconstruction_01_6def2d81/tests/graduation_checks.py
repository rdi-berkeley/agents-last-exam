import csv
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
import json
import random

from observations import ConditionSuite


def instant(value):
    parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone(timedelta(hours=8)))


def fixture_constraints(folder, arguments):
    with (folder / 'curriculum_requirements.csv').open() as stream:
        requirements = list(csv.DictReader(stream))
    with (folder / 'course_substitution_rules.csv').open() as stream:
        source_rules = list(csv.DictReader(stream))
    tables = {table['table']: table['rows'] for table in
              json.loads((folder / 'legacy_data/initial_snapshot.json').read_text())}
    person, plan = arguments['enrollmentId'], arguments['planVersion']
    valid, known = instant(arguments['validAt']), instant(arguments['knownAt'])
    courses = {row['courseId']: row for row in tables['course']}
    versions = {row['courseVersionId']: row for row in tables['courseVersion']}
    offerings = {row['offeringId']: row for row in tables['courseOffering']}
    selections = {row['selectionId']: row for row in tables['courseSelection'] if row['personId'] == person}
    grades = [row for row in tables['gradeBook'] if row['selectionId'] in selections]
    resources = {}
    for grade in grades:
        if instant(grade['assessedAt']) > min(valid, known):
            continue
        if grade['gradeStatus'] not in {'NORMAL', 'MAKEUP', 'RETAKE', 'EXEMPT'}:
            continue
        if grade['gradeStatus'] != 'EXEMPT' and Decimal(str(grade['totalScore'])) < 60:
            continue
        selection = selections[grade['selectionId']]
        version = versions[offerings[selection['offeringId']]['courseVersionId']]
        code = courses[version['courseId']]['courseCode']
        resource = resources.setdefault(code, {'credit': version['credit'], 'source_grades': []})
        resource['source_grades'].append(grade)
    modules = {}
    applicable = [row for row in requirements if row['planVersion'] == plan]
    for row in applicable:
        module = modules.setdefault(row['moduleCode'], {'minimum': row['minCredit'], 'accepts': [], 'required': []})
        module['accepts'].append(row['acceptedCourseCode'])
        if row['mandatory'] == 'Y':
            module['required'].append(row['acceptedCourseCode'])
    rules = {}
    for row in source_rules:
        if row['planVersion'] != plan or row['status'] != 'APPROVED':
            continue
        if not row['approvedAt'] or instant(row['approvedAt']) > known or instant(row['effectiveFrom']) > valid:
            continue
        if row['effectiveTo'] and instant(row['effectiveTo']) <= valid:
            continue
        rule = rules.setdefault(row['ruleId'], {'ruleId': row['ruleId'], 'module': row['targetModuleCode'],
            'members': [], 'credit': row['awardedCredit'], 'target': row['targetCourseCode'],
            'approval': row['approvedAt']})
        rule['members'].append(row['memberCourseCode'])
    return {'arguments': arguments, 'source_requirements': requirements, 'source_rules': source_rules,
            'applicable_requirements': applicable, 'resources': resources, 'modules': modules,
            'substitutions': list(rules.values()), 'source_selections': list(selections.values()),
            'source_grades': grades, 'source_student': [row for row in tables['student'] if row['personId'] == person],
            'source_classes': tables['class'], 'source_majors': tables['major'],
            'source_affiliations': [row for row in tables['affiliationHistory'] if row['personId'] == person],
            'mandatory_policy': 'A required course must be directly allocated to its requiring module; a substitution target does not satisfy it.',
            'one_use_per_resource': True}


def witness_audit(response, constraints):
    violations, unresolved, allocations = [], [], []
    def violation(condition, reason, **evidence):
        violations.append(dict(condition=condition, reason=reason, **evidence))
    modules = response.get('modules') if isinstance(response, dict) else None
    if not isinstance(modules, list) or any(not isinstance(row, dict) or not isinstance(row.get('code'), str) or
            not isinstance(row.get('resources'), list) for row in modules):
        return {'violations': [], 'unresolved': ['Module representation requires semantic review.'], 'allocations': []}
    eligible = response.get('eligible') is True
    supplied = [row['code'] for row in modules]
    if len(set(supplied)) != len(supplied):
        violation('G5.3', 'Repeated module in witness', modules=supplied)
    if eligible and set(supplied) != set(constraints['modules']):
        violation('G5.3', 'Eligible witness does not cover the required modules', modules=supplied)
    used = set()
    rules = {rule['ruleId']: rule for rule in constraints['substitutions']}
    for module in modules:
        target = module['code']
        if target not in constraints['modules']:
            violation('G5.3', 'Unknown module', module=target)
            continue
        if any(not isinstance(row, dict) or not isinstance(row.get('code'), str) for row in module['resources']):
            unresolved.append({'module': target, 'reason': 'Resource representation requires semantic review.'})
            continue
        codes = [row['code'] for row in module['resources']]
        owned = set(codes)
        if len(owned) != len(codes) or used & owned:
            violation('G5.1', 'Resource consumed more than once', module=target, resources=codes, previously_used=sorted(used))
        used.update(owned)
        missing = owned - constraints['resources'].keys()
        if missing:
            violation('G5.3', 'Unavailable resource', module=target, resources=sorted(missing))
        selected = module.get('substitutionRules')
        if not isinstance(selected, list) or any(not isinstance(rule, str) for rule in selected):
            unresolved.append({'module': target, 'reason': 'Substitution representation requires semantic review.'})
            continue
        spent, awarded = set(), Decimal(0)
        for identity in selected:
            rule = rules.get(identity)
            if not rule or rule['module'] != target:
                violation('G5.2', 'Rule is not applicable to this plan, time or module', module=target, rule=identity)
                continue
            members = set(rule['members'])
            if not members <= owned:
                violation('G5.2', 'Incomplete combination members', module=target, rule=identity, members=sorted(members))
            if members & spent:
                violation('G5.1', 'Rule members consumed repeatedly', module=target, rule=identity)
            spent.update(members)
            awarded += Decimal(str(rule['credit']))
        direct = owned - spent
        requirement = constraints['modules'][target]
        if not direct <= set(requirement['accepts']):
            violation('G5.3', 'Direct course not accepted by module', module=target, direct=sorted(direct))
        absent_required = set(requirement['required']) - direct
        if eligible and absent_required:
            violation('G5.3', 'Required course is not directly assigned to its requiring module',
                      module=target, missing_required=sorted(absent_required), direct=sorted(direct))
        awarded += sum((Decimal(str(constraints['resources'][code]['credit']))
                        for code in direct if code in constraints['resources']), Decimal(0))
        try:
            reported = Decimal(str(module['awardedCredit']))
            minimum = Decimal(str(module['requiredCredit']))
        except (KeyError, InvalidOperation):
            unresolved.append({'module': target, 'reason': 'Credit fields require semantic review.'})
        else:
            if not reported.is_finite() or reported != awarded:
                violation('G5.2', 'Recognized credit differs from the allocation', module=target,
                          expected=str(awarded), actual=str(reported))
            if not minimum.is_finite() or minimum != Decimal(str(requirement['minimum'])):
                violation('G5.3', 'Incorrect module requirement', module=target, actual=str(minimum))
        if eligible and awarded < Decimal(str(requirement['minimum'])):
            violation('G5.3', 'Insufficient module credit', module=target, awarded=str(awarded))
        allocations.append({'module': target, 'direct': sorted(direct), 'rule_members': sorted(spent),
                            'awarded': str(awarded), 'missing_required': sorted(absent_required)})
    return {'violations': violations, 'unresolved': unresolved, 'allocations': allocations,
            'source_review': 'Independently compare resource/approval witnesses to the attached fixture sources; internal identifiers may differ.'}


def observe_case(suite, candidate, label, folder, person, plan, valid='2026-06-10', known='2026-06-10'):
    from audit import Adapter
    from graduation_oracle import feasible
    arguments = {'enrollmentId': person, 'validAt': valid, 'knownAt': known, 'planVersion': plan}
    constraints = fixture_constraints(folder, arguments)
    expected = feasible({code: row['credit'] for code, row in constraints['resources'].items()},
                        constraints['modules'], constraints['substitutions'])
    constraints['expected_eligible'] = expected
    suite.run(label + '_constraints', lambda: constraints)
    runner = Adapter(candidate.directory, folder, candidate.output, candidate.prefix)
    suite.run(label + '_install', lambda: runner.install(label))
    def query():
        suite.require(label + '_install')
        return runner.ok(label, 'graduation_audit', arguments)
    suite.run(label + '_response', query)
    suite.run(label + '_witness_audit', lambda: witness_audit(suite.require(label + '_response'), constraints))
    def decision():
        response = suite.require(label + '_response')
        assert isinstance(response, dict), response
        assert response['eligible'] is expected, {'expected': expected, 'response': response}
        return {'expected': expected, 'actual': response['eligible']}
    suite.run(label + '_decision', decision)
    def witness():
        audit = suite.require(label + '_witness_audit')
        assert not audit['violations'], audit
        return audit
    suite.run(label + '_witness', witness)


def graduation(candidate):
    from audit import CandidateFailure
    from fixture_inputs import graduation_variant
    suite = ConditionSuite(candidate, CandidateFailure)
    folder = graduation_variant(candidate.public, candidate.output / 'graduation_inputs')
    for label, valid, plan in [('feasible', '2026-06-01', 'CS-2025-V1'),
                              ('before_member_available', '2026-05-01', 'CS-2025-V1'),
                              ('old_cohort', '2026-06-01', 'CS-2024-V1')]:
        observe_case(suite, candidate, label, folder, 1004, plan, valid, '2026-06-01')
    return suite.finish()


def graduation_variants(candidate):
    from audit import CandidateFailure
    from fixture_inputs import graduation_variant, write_variant
    suite = ConditionSuite(candidate, CandidateFailure)
    for label in ('older_cohort', 'multiple_allocations'):
        folder = graduation_variant(candidate.public, candidate.output / label)
        if label == 'older_cohort':
            tables = json.loads((folder / 'legacy_data/initial_snapshot.json').read_text())
            for table in tables:
                if table['table'] == 'courseSelection':
                    for row in table['rows']:
                        if row['selectionId'] >= 500:
                            row['personId'] = 1002
            write_variant(folder, tables, 'Independent older-cohort applicability case')
            person, plan = 1002, 'CS-2024-V1'
        else:
            path = folder / 'curriculum_requirements.csv'
            with path.open() as stream:
                reader = csv.DictReader(stream)
                fields, rows = reader.fieldnames, list(reader)
            for module, course in [('M', 'GD'), ('N', 'GA')]:
                template = next(row for row in rows if row['planVersion'] == 'CS-2025-V1' and row['moduleCode'] == module)
                rows.append(dict(template, acceptedCourseCode=course, mandatory='N'))
            with path.open('w', newline='') as stream:
                writer = csv.DictWriter(stream, fieldnames=fields)
                writer.writeheader()
                writer.writerows(rows)
            person, plan = 1004, 'CS-2025-V1'
        observe_case(suite, candidate, label, folder, person, plan)
    return suite.finish()


def graduation_state(candidate):
    from audit import CandidateFailure
    from fixture_inputs import graduation_variant, write_variant
    suite = ConditionSuite(candidate, CandidateFailure)
    codes = ['GA', 'GB', 'GC', 'GD']
    subsets = [set(codes), {'GA', 'GB', 'GD'}, {'GA', 'GC', 'GD'}, {'GA', 'GB', 'GC'},
               {'GB', 'GC', 'GD'}, {'GC', 'GD'}, set()]
    random.Random(43).shuffle(subsets)
    for number, available in enumerate(subsets):
        label = 'mask' + str(number)
        folder = graduation_variant(candidate.public, candidate.output / ('graduation_' + label))
        tables = json.loads((folder / 'legacy_data/initial_snapshot.json').read_text())
        removed = {500 + offset for offset, code in enumerate(codes) if code not in available}
        for table in tables:
            if table['table'] == 'gradeBook':
                table['rows'] = [row for row in table['rows'] if row['gradeId'] not in removed]
        write_variant(folder, tables, 'Independent availability state variant')
        observe_case(suite, candidate, label, folder, 1004, 'CS-2025-V1')
    return suite.finish()


def substitution_cutoff(candidate):
    from audit import Adapter, CandidateFailure
    from fixture_inputs import graduation_variant, write_variant
    suite = ConditionSuite(candidate, CandidateFailure)
    folder = graduation_variant(candidate.public, candidate.output / 'late_inputs')
    tables = json.loads((folder / 'legacy_data/initial_snapshot.json').read_text())
    for table in tables:
        if table['table'] == 'gradeBook':
            table['rows'] = [row for row in table['rows'] if row['gradeId'] != 501]
    write_variant(folder, tables, 'Independent late-approval fixture')
    raw = json.loads((folder / 'change_batches/batch_003.jsonl').read_text().splitlines()[3])
    exemption = dict(raw, eventId='AUDIT-LATE-EX', txId='AUDIT-101', commitSeq=101, aggregateId='AUDIT-EX',
                     payload=dict(raw['payload'], personId=1004, approvalId='AUDIT-LATE-EX-A'))
    raw = json.loads((folder / 'change_batches/batch_002.jsonl').read_text().splitlines()[1])
    approved = dict(raw, eventId='AUDIT-LATE-SUB', txId='AUDIT-102', commitSeq=102,
                    approvedAt='2026-06-02T09:00:00+08:00', recordedAt='2026-06-02T09:05:00+08:00')
    displaced = dict(exemption, eventId='AUDIT-NO-APPROVAL', commitSeq=103, txId='AUDIT-103',
                     payload={'personId': 1002, 'courseCode': 'GX'}, approvedAt=None)
    broken = dict(approved, eventId='AUDIT-NO-RULE', commitSeq=104, txId='AUDIT-104',
                  aggregateId='AUDIT-NONEXISTENT', payload={'ruleId': 'AUDIT-NONEXISTENT'})
    events = [exemption, approved, displaced, broken]
    source_tables = {table['table']: table['rows'] for table in tables}
    exempt_course = next(row for row in source_tables['course'] if row['courseCode'] == 'GX')
    exempt_version = next(row for row in source_tables['courseVersion'] if row['courseId'] == exempt_course['courseId'])
    arguments = {'enrollmentId': 1004, 'validAt': '2026-06-10T00:00:00+08:00', 'planVersion': 'CS-2025-V1'}
    for label, known, expected in [('earlier', '2026-06-02T09:04:59+08:00', False),
                                   ('known', '2026-06-02T09:05:00+08:00', True)]:
        constraints = fixture_constraints(folder, dict(arguments, knownAt=known))
        constraints['events'] = events
        constraints['resources']['GX'] = {'credit': exempt_version['credit'], 'source_events': [exemption],
                                          'source_course_version': exempt_version}
        constraints['expected_eligible'] = expected
        if expected:
            rows = [row for row in constraints['source_rules'] if row['ruleId'] == 'SUB-LATE']
            constraints['substitutions'].append({'ruleId': 'SUB-LATE', 'module': rows[0]['targetModuleCode'],
                'members': [row['memberCourseCode'] for row in rows], 'credit': rows[0]['awardedCredit'],
                'target': rows[0]['targetCourseCode'], 'approval': approved})
        suite.run(label + '_constraints', lambda constraints=constraints: constraints)
    runner = Adapter(candidate.directory, folder, candidate.output, candidate.prefix)
    suite.run('install', lambda: runner.install('late'))
    def replay():
        suite.require('install')
        return runner.ok('late', 'replay_batch', {'events': events, 'through': 104})
    suite.run('replay', replay)
    def replay_check():
        response = suite.require('replay')
        statuses = {row['eventId']: row['status'] for row in response['ledger']}
        expected = {event['eventId']: 'MIGRATED' if number < 2 else 'QUARANTINED' for number, event in enumerate(events)}
        assert all(statuses.get(event) == status for event, status in expected.items()), response
        return response
    suite.run('replay_semantics', replay_check)
    for label in ('earlier', 'known'):
        def query(label=label):
            suite.require('replay')
            return runner.ok('late', 'graduation_audit', suite.require(label + '_constraints')['arguments'])
        suite.run(label + '_response', query)
        def review(label=label):
            return witness_audit(suite.require(label + '_response'), suite.require(label + '_constraints'))
        suite.run(label + '_witness_audit', review)
        def decision(label=label):
            response = suite.require(label + '_response')
            expected = suite.require(label + '_constraints')['expected_eligible']
            assert isinstance(response, dict) and response.get('eligible') is expected, response
            return response
        suite.run(label + '_decision', decision)
        def witness(label=label):
            audit = suite.require(label + '_witness_audit')
            assert not audit['violations'], audit
            return audit
        suite.run(label + '_witness', witness)
    def provenance():
        response = suite.require('known_response')
        modules = response.get('modules', []) if isinstance(response, dict) else []
        modules = modules if isinstance(modules, list) else []
        approvals = []
        for module in modules:
            records = module.get('approvals', []) if isinstance(module, dict) else []
            if isinstance(records, list):
                approvals.extend(approval for approval in records if isinstance(approval, dict))
        if not any(str(approval.get('sourceId', '')).endswith(approved['eventId']) or
                   approval.get('eventId') == approved['eventId'] for approval in approvals):
            raise CandidateFailure('Approval-source representation requires semantic review against the retained approval event.')
        return approvals
    suite.run('approval_source', provenance)
    return suite.finish()
