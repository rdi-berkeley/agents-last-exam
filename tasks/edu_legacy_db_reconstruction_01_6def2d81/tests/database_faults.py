from contextlib import contextmanager
from concurrent.futures import ThreadPoolExecutor
import json
import threading
import time
from uuid import uuid4

from audit import CandidateFailure, canonical, connect, observation_sql, query


def identifier(name):
    return '`' + name.replace('`', '``') + '`'


def write_counts(database):
    with connect() as connection, connection.cursor() as cursor:
        cursor.execute("SELECT @@performance_schema AS enabled")
        if not cursor.fetchone()['enabled']:
            raise RuntimeError('Independent fault targeting requires MySQL performance_schema')
        cursor.execute("SELECT OBJECT_NAME,COUNT_INSERT,COUNT_UPDATE,COUNT_DELETE "
                       "FROM performance_schema.table_io_waits_summary_by_table WHERE OBJECT_SCHEMA=%s", (database,))
        return {row['OBJECT_NAME']: {event: int(row['COUNT_' + event]) for event in ('INSERT', 'UPDATE', 'DELETE')}
                for row in cursor.fetchall()}


def write_target(before, after):
    changes = [(counts[event] - before.get(table, {}).get(event, 0), table, event)
               for table, counts in after.items() for event in ('INSERT', 'UPDATE', 'DELETE')
               if counts[event] > before.get(table, {}).get(event, 0)]
    if not changes:
        raise CandidateFailure('Enrollment calibration produced no independently observed table write')
    return sorted(changes, key=lambda item: (-item[0], item[1], item[2]))[0][1:]


@contextmanager
def server_fault(database, table, event, code):
    if event not in {'INSERT', 'UPDATE', 'DELETE'} or code not in {1205, 1213}:
        raise ValueError('Invalid verifier fault configuration')
    token = uuid4().hex[:16]
    schema = 'edu_rem_fault_' + token
    trigger = 'review_fault_' + token
    owned = identifier(schema)
    gate = owned + '.gate'
    journal = owned + '.journal'
    qualified_trigger = identifier(database) + '.' + identifier(trigger)
    evidence = {'mechanism': 'Verifier-held InnoDB locks: a real deadlock cycle or lock-wait timeout; no adapter fault control',
                'mysql_errno': code, 'sqlstate': '40001' if code == 1213 else 'HY000',
                'table': table, 'event': event, 'database': database}
    stop = threading.Event()
    with connect() as connection, connection.cursor() as cursor, connect() as blocker:
        created = False
        gate_created = False
        previous_timeout = None
        try:
            cursor.execute('CREATE DATABASE ' + identifier(schema))
            created = True
            cursor.execute(f'CREATE TABLE {journal} (singleton INT PRIMARY KEY, attempts INT NOT NULL, '
                           'first_connection BIGINT NULL, blocker_touched INT NOT NULL) ENGINE=MyISAM')
            cursor.execute(f'INSERT INTO {journal} VALUES (1,0,NULL,0)')
            cursor.execute(f'CREATE TABLE {gate} (singleton INT PRIMARY KEY, touched INT NOT NULL) ENGINE=InnoDB')
            cursor.execute(f'INSERT INTO {gate} VALUES (1,0),(2,0)')
            cursor.execute(f'CREATE TABLE {owned}.ballast (singleton INT PRIMARY KEY, touched INT NOT NULL) ENGINE=InnoDB')
            cursor.executemany(f'INSERT INTO {owned}.ballast VALUES (%s,0)', [(number,) for number in range(4096)])
            gate_created = True
            cursor.execute("UPDATE performance_schema.setup_consumers SET ENABLED='YES' "
                           "WHERE NAME IN ('events_statements_current','events_statements_history_long')")
            cursor.execute("UPDATE performance_schema.setup_instruments SET ENABLED='YES' WHERE NAME LIKE 'statement/%'")
            cursor.execute('SELECT @@GLOBAL.innodb_lock_wait_timeout AS value')
            previous_timeout = cursor.fetchone()['value']
            cursor.execute('SET GLOBAL innodb_lock_wait_timeout=1')
            cursor.execute(f'CREATE TRIGGER {qualified_trigger} AFTER {event} ON {identifier(database)}.{identifier(table)} '
                           f'FOR EACH ROW BEGIN UPDATE {journal} SET attempts=attempts+1, '
                           'first_connection=COALESCE(first_connection,CONNECTION_ID()) WHERE singleton=1; '
                           f'IF (SELECT attempts FROM {journal} WHERE singleton=1)=1 THEN '
                           f'UPDATE {gate} SET touched=touched+1 WHERE singleton=2; '
                           f'UPDATE {gate} SET touched=touched+1 WHERE singleton=1; END IF; END')
            blocker.begin()
            with blocker.cursor() as held:
                held.execute('SET SESSION innodb_lock_wait_timeout=10')
                held.execute(f'UPDATE {journal} SET blocker_touched=1 WHERE singleton=1')
                held.execute(f'UPDATE {owned}.ballast SET touched=1')
                held.execute(f'UPDATE {gate} SET touched=touched+1 WHERE singleton=1')
            with ThreadPoolExecutor(max_workers=1) as executor:
                future = executor.submit(coordinate_fault, schema, code, blocker, stop)
                try:
                    yield evidence
                finally:
                    stop.set()
                    evidence.update(future.result(timeout=160))
        finally:
            blocker.rollback()
            if gate_created:
                cursor.execute(f'SELECT attempts,first_connection FROM {journal} WHERE singleton=1')
                evidence['server_gate'] = cursor.fetchone()
            if previous_timeout is not None:
                cursor.execute('SET GLOBAL innodb_lock_wait_timeout=%s', (previous_timeout,))
            if created:
                cursor.execute('DROP TRIGGER IF EXISTS ' + qualified_trigger)
                cursor.execute('DROP DATABASE ' + identifier(schema))


def coordinate_fault(schema, code, blocker, stop):
    deadline = time.monotonic() + 150
    wait = None
    with connect() as monitor, monitor.cursor() as cursor:
        while time.monotonic() < deadline:
            cursor.execute('SELECT waits.REQUESTING_THREAD_ID AS thread_id, waits.REQUESTING_ENGINE_TRANSACTION_ID AS transaction_id, '
                           'waits.BLOCKING_THREAD_ID AS blocker_thread_id, locks.OBJECT_SCHEMA,locks.OBJECT_NAME,locks.LOCK_DATA '
                           'FROM performance_schema.data_lock_waits waits JOIN performance_schema.data_locks locks '
                           'ON locks.ENGINE_LOCK_ID=waits.REQUESTING_ENGINE_LOCK_ID '
                           'WHERE locks.OBJECT_SCHEMA=%s AND locks.OBJECT_NAME=\'gate\' ORDER BY waits.REQUESTING_THREAD_ID', (schema,))
            rows = cursor.fetchall()
            if rows:
                wait = rows[0]
                break
            if stop.wait(0.02):
                return {'confirmed': False, 'reason': 'Candidate did not enter the instrumented lock wait'}
        if wait is None:
            raise RuntimeError('Verifier could not observe its controlled InnoDB lock wait')
        if code == 1213:
            with blocker.cursor() as held:
                held.execute(f'UPDATE {identifier(schema)}.gate SET touched=touched+1 WHERE singleton=2')
            blocker.commit()
        while time.monotonic() < deadline:
            cursor.execute('SELECT THREAD_ID,EVENT_ID,MYSQL_ERRNO,RETURNED_SQLSTATE,SQL_TEXT '
                           'FROM performance_schema.events_statements_history_long '
                           'WHERE THREAD_ID=%s AND MYSQL_ERRNO=%s ORDER BY EVENT_ID LIMIT 8', (wait['thread_id'], code))
            errors = list(cursor.fetchall())
            if errors:
                blocker.rollback()
                return {'confirmed': True, 'observed_lock_wait': wait, 'server_errors': errors,
                        'deadlock_cycle_closed': code == 1213}
            if stop.wait(0.02):
                raise RuntimeError('Controlled lock wait finished without the expected server error evidence')
    raise RuntimeError('Independent MySQL error observation timed out')


def independent_state(candidate, database, index, arguments, result=None):
    parameters = {'person': str(arguments['enrollmentId']), 'offering': str(arguments['offeringId']),
                  'approval': '', 'request_id': '', 'result': json.dumps(result or {})}
    rows = query(candidate.prefix + '_' + database, observation_sql(index, 'enrollment'), parameters)
    state = {'enrollments': canonical(rows), 'counts': candidate.ok(database, 'offering_counts', {'offeringId': arguments['offeringId']})}
    if result is not None and 'error' not in result:
        state['resolved_result'] = canonical(query(candidate.prefix + '_' + database, observation_sql(index, 'result'), parameters))
    return state


def resolve_request(candidate, database, arguments, request_id):
    status = candidate.ok(database, 'request_status', {'requestId': request_id})
    recovery = None
    if status['status'] == 'UNKNOWN':
        try:
            recovery = candidate.call(database, 'enroll', arguments, request_id)
        except CandidateFailure as error:
            recovery = {'candidate_failure': str(error)}
        status = candidate.ok(database, 'request_status', {'requestId': request_id})
    repeated = candidate.call(database, 'enroll', arguments, request_id)
    return {'status': status, 'safe_retry': recovery, 'repeated': repeated}


def recovery_checks(before, after, resolved, arguments, fault_confirmed):
    from recovery_checks import enrollment_result
    committed = resolved['status']['status'] == 'COMMITTED'
    result = resolved['status'].get('result')
    expected = [{'person': str(arguments['enrollmentId']), 'offering': str(arguments['offeringId']), 'state': 'ACTIVE'}]
    active = [row for row in after['enrollments'] if row['state'] == 'ACTIVE']
    prior_active = [row for row in before['enrollments'] if row['state'] == 'ACTIVE']
    counts = after['counts']
    return {'server_error_confirmed': fault_confirmed, 'committed': committed,
            'repeated_original_result': committed and enrollment_result(result) == enrollment_result(resolved['repeated']),
            'one_active_effect': not prior_active and active == expected,
            'result_resolves_to_persisted_effect': after.get('resolved_result') == expected,
            'one_counter_effect': counts['selected'] == before['counts']['selected'] + 1,
            'consistent_counters': counts['consistent'] and counts['selected'] == counts['tracked']}


def transient_recovery(candidate, index, code, observations):
    database = 'server_transient_' + str(code)
    candidate.install(database)
    name = candidate.prefix + '_' + database
    arguments = {'enrollmentId': 1002, 'offeringId': 3, 'at': '2025-09-08T09:00:00+08:00'}
    before_writes = write_counts(name)
    calibration = candidate.ok(database, 'enroll', dict(arguments, enrollmentId=1004), 'fault-calibration-' + uuid4().hex)
    after_writes = write_counts(name)
    table, event = write_target(before_writes, after_writes)
    observations.update({'calibration_response': calibration, 'write_counts_before': before_writes, 'write_counts_after': after_writes})
    before = independent_state(candidate, database, index, arguments)
    observations['before'] = before
    request_id = 'independent-recovery-' + uuid4().hex
    with server_fault(name, table, event, code) as fault:
        observations['independent_fault'] = fault
        try:
            observations['interrupted_or_recovered'] = candidate.call(database, 'enroll', arguments, request_id)
        except CandidateFailure as error:
            observations['interrupted_or_recovered'] = {'candidate_failure': str(error)}
        resolved = resolve_request(candidate, database, arguments, request_id)
        observations['resolution'] = resolved
        result = resolved['status'].get('result')
        after = independent_state(candidate, database, index, arguments, result)
        observations['after'] = after
    checks = recovery_checks(before, after, resolved, arguments, fault['confirmed'])
    observations['checks'] = checks
    assert all(checks.values()), checks
    return observations
