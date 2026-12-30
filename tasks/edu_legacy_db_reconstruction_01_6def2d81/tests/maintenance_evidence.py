from hashlib import sha256
from pathlib import Path

from evidence import encoded, schema_comparison


MAINTENANCE_POLICY = '''D5 evidence is independently inspected maintenance CDM/PDM
members and generation origins, retained native objects, and reproducible PDM-derived
SQL compared with the populated database change. Same-kind model merge report summaries
are not a test of conceptual-to-physical propagation and are not included in D5.
Assess the three original conditions from these native and execution observations.
Generation uses the delivery's declared executable workflow, including extensions,
on isolated copies of its before/after maintenance PDMs. The generated schemas define
the additive upgrade SQL, which is executed against a checkpoint of the populated
database before the submitted maintenance operation. The checkpoint is restored before
that operation; its actual schema change is then compared with the generated upgrade.
This is a reproduction of delivered model semantics, not a claim about historical actions.
Names and equivalent legal attribute lengths are not fixed to the benchmark. A generation
or comparison failure is explicit; reviewer-generated SQL never proves a missing native
model or an unsuccessful submitted database upgrade. Review every required condition.
'''


def column_delta(before, after):
    previous = {(row['table_name'], row['column_name']): row for row in before['columns']}
    current = {(row['table_name'], row['column_name']): row for row in after['columns']}
    return {'added': [current[key] for key in sorted(current.keys() - previous.keys())],
            'removed': [previous[key] for key in sorted(previous.keys() - current.keys())],
            'modified': [{'before': previous[key], 'after': current[key]}
                         for key in sorted(previous.keys() & current.keys()) if previous[key] != current[key]]}


def quote(name):
    return '`' + name.replace('`', '``') + '`'


def additive_sql(before, after):
    from audit import CandidateFailure

    delta = column_delta(before, after)
    if delta['removed'] or delta['modified'] or not delta['added']:
        raise CandidateFailure('Maintenance PDM generation does not describe an additive column-only change: ' + encoded(delta))
    old_tables = {row['table_name'] for row in before['columns']}
    statements = []
    for column in delta['added']:
        if (column['table_name'] not in old_tables or column['is_nullable'] != 'YES' or
                column['column_default'] is not None or column['extra']):
            raise CandidateFailure('Maintenance generated column violates the declared nullable/default-NULL additive scope: ' + encoded(column))
        declaration = column['column_type']
        if column.get('character_set_name'):
            declaration += ' CHARACTER SET ' + quote(column['character_set_name'])
        if column.get('collation_name'):
            declaration += ' COLLATE ' + quote(column['collation_name'])
        statements.append('ALTER TABLE ' + quote(column['table_name']) + ' ADD COLUMN ' +
                          quote(column['column_name']) + ' ' + declaration + ' NULL DEFAULT NULL;')
    return '\n'.join(statements) + '\n', delta


def compare_upgrade(generated_before, generated_after, observed_before, observed_after):
    generated = column_delta(generated_before, generated_after)
    observed = column_delta(observed_before, observed_after)
    return {'generated': generated, 'observed': observed, 'column_delta_equal': generated == observed,
            'generated_existing_assets': schema_comparison(generated_before, generated_after),
            'observed_existing_assets': schema_comparison(observed_before, observed_after)}


def reproduce_upgrade(candidate, root, index, work, native):
    from audit import CandidateFailure, schema_inventory
    from database_checkpoint import restored_prestate
    from model_generation import reproduce_generation
    from sql_checks import execute_sql_file

    details = native.get('2_1', {}).get('pdm', {})
    maintenance = details.get('maintenance', {})
    entry = details.get('generation', {}).get('plan')
    evidence = {'policy': MAINTENANCE_POLICY, 'generation': {}, 'status': 'UNAVAILABLE'}
    if not entry or entry.get('unavailable'):
        evidence['reason'] = 'The delivered PDM generation workflow is unavailable'
        return evidence
    if any('path' not in maintenance.get(role, {}) for role in ('before', 'after')):
        evidence['reason'] = 'The delivered before/after maintenance PDM pair is missing or unreadable'
        return evidence
    schemas = {}
    try:
        for role in ('before', 'after'):
            model = Path(maintenance[role]['path'])
            key = 'maintenance_' + role
            evidence['generation'][role] = reproduce_generation(
                root, index, work, '2_1', entry, source_model=model, output_key=key)
            database = candidate.prefix + '_generated_' + role
            execution = execute_sql_file(work / ('generated_' + key + '.sql'), database, work)
            schemas[role] = schema_inventory(database)
            evidence['generation'][role]['execution'] = execution
        sql, delta = additive_sql(schemas['before'], schemas['after'])
        path = work / 'regenerated_maintenance_upgrade.sql'
        path.write_text(sql, encoding='utf-8')
        evidence.update(sql=sql, sql_sha256=sha256(path.read_bytes()).hexdigest(),
                        model_generated_column_delta=delta,
                        generation_plan=entry)
        database = candidate.prefix + '_maint'
        checkpoint = {}
        evidence['checkpoint'] = checkpoint
        with restored_prestate(database, checkpoint):
            evidence['before_schema'] = schema_inventory(database)
            evidence['upgrade_execution'] = execute_sql_file(path, database, work)
            evidence['after_schema'] = schema_inventory(database)
        evidence['status'] = 'OBSERVED'
    except CandidateFailure as error:
        evidence.update(status='FAILED', reason=str(error))
    return evidence
