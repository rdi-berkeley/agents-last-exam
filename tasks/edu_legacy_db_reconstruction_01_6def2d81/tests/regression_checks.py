from decimal import Decimal

from observations import ConditionSuite
from scoring import canonical


def permission_set(rows):
    return {(row['roleCode'], row['permissionCode']) for row in rows}


def organization(rows):
    return canonical([{key: str(row[key]) if row[key] is not None else None
                       for key in ('collegeId', 'deanId', 'teacherCollege')} for row in rows])


def statistics(value):
    result = {key: value[key] for key in ('denominator', 'passed')}
    for key in ('average', 'passRate'):
        number = None if value[key] is None else Decimal(str(value[key]))
        assert number is None or number.is_finite(), value
        result[key] = number
    return result


def legacy_regression(candidate, candidate_error, tag):
    suite = ConditionSuite(candidate, candidate_error)

    def shaped(field, convert, value):
        """A candidate value of the wrong shape fails its own condition; it is not a verifier error."""
        try:
            return convert(value)
        except TypeError as error:
            raise candidate_error(f'Malformed legacy fixture field {field}: {error}') from error

    arguments = {'personId': 2001, 'tag': tag, 'action': 'seed', 'phones': ['001-23', '008-31'],
                 'addresses': ['Unit 1', 'Unit 2'],
                 'roles': {tag + '-academic': [tag + '-manage', tag + '-view'], tag + '-audit': [tag + '-view']}}
    read = {'personId': 2001, 'tag': tag, 'action': 'read'}
    query = {'termId': 3, 'validAt': '2026-06-10', 'knownAt': '2026-06-10'}
    suite.run('install', lambda: candidate.install('legacy'))

    def call(name, method, params, dependency='install'):
        def execute():
            suite.require(dependency)
            return candidate.ok('legacy', method, params)
        suite.run(name, execute)

    call('baseline', 'legacy_fixture', read)
    call('seed', 'legacy_fixture', arguments)
    for field in ('phones', 'addresses'):
        def additive(field=field):
            expected = shaped(field, set, suite.require('baseline')[field]) | set(arguments[field])
            actual = shaped(field, set, suite.require('seed')[field])
            assert actual == expected, {'expected': sorted(expected), 'actual': sorted(actual)}
            return {'expected': sorted(expected), 'actual': sorted(actual)}
        suite.run('additive_' + field, additive)

    def permissions():
        expected = shaped('permissions', permission_set, suite.require('baseline')['permissions']) | {
            (role, permission) for role, values in arguments['roles'].items() for permission in values}
        actual = shaped('permissions', permission_set, suite.require('seed')['permissions'])
        assert actual == expected, {'expected': sorted(expected), 'actual': sorted(actual)}
        return {'expected': sorted(expected), 'actual': sorted(actual)}

    def audit():
        retained = suite.require('seed')['audit_retained']
        matching = shaped('audit_retained', set, retained) & {tag + '-old', tag + '-recent'}
        assert matching == {tag + '-recent'}, retained
        return {'fixture_audit_retained': sorted(matching), 'reported': retained}

    def organization_kept():
        baseline = shaped('organization', organization, suite.require('baseline')['organization'])
        actual = shaped('organization', organization, suite.require('seed')['organization'])
        assert actual and actual == baseline, {'baseline': baseline, 'actual': actual}
        return actual

    suite.run('additive_permissions', permissions)
    suite.run('audit_retention', audit)
    suite.run('organization', organization_kept)
    call('statistics', 'term_statistics_at', query)
    call('single_time_statistics', 'term_statistics_as_of', {'termId': 3, 'asOf': '2026-06-10'})

    def statistics_basis():
        actual = statistics(suite.require('statistics'))
        assert actual['denominator'] == actual['passed'] == 5 and actual['average'] == Decimal('79'), actual
        return {'actual': actual, 'source_score_basis': ['60', '85', '75', '90', '85']}

    def statistics_equal(left, right):
        before = statistics(suite.require(left))
        after = statistics(suite.require(right))
        assert before == after, {'before': before, 'after': after}
        return {'equal_business_statistics': True}

    suite.run('statistics_basis', statistics_basis)
    suite.run('single_time_parity', lambda: statistics_equal('statistics', 'single_time_statistics'))
    call('maintenance', 'maintenance', {})
    call('after', 'legacy_fixture', read, 'maintenance')
    call('after_statistics', 'term_statistics_at', query, 'maintenance')
    for field in ('phones', 'addresses', 'permissions', 'audit_retained', 'organization'):
        def retained(field=field):
            before = suite.require('seed')[field]
            after = suite.require('after')[field]
            transform = permission_set if field == 'permissions' else organization if field == 'organization' else set
            assert shaped(field, transform, before) == shaped(field, transform, after), {'field': field, 'before': before, 'after': after}
            return {'retained': True, 'field': field}
        suite.run('maintenance_' + field, retained)
    suite.run('maintenance_statistics', lambda: statistics_equal('statistics', 'after_statistics'))
    return suite.finish()
