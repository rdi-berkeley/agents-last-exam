import argparse
import json
from pathlib import Path
import sys
import pymysql

from candidate import run
from database import apply_sql, connect
from replay import Replay, read_batches
from semantics import Rejected, stable_json
from diagnostics import identity_status, legacy_fixture, write_fault


def dispatch(database, request, reports, public):
    if request['method'] == 'event_records':
        with connect(database, dictionary=True) as connection, connection.cursor() as cursor:
            cursor.execute('SELECT sourceSystem,eventId,txId,commitSeq,txSeq,envelope,status,result FROM eventInbox '
                           'WHERE txId=%s ORDER BY commitSeq,txSeq', (request['args']['txId'],))
            rows = cursor.fetchall()
            for row in rows:
                row['envelope'] = json.loads(row['envelope'])
                row['result'] = json.loads(row['result']) if row['result'] else None
        return {'records': rows}
    if request['method'] == 'identity_status':
        return identity_status(database, request['args'])
    if request['method'] == 'legacy_fixture':
        return legacy_fixture(database, request['args'])
    if request['method'] in {'enroll', 'withdraw', 'restore', 'switch_offering', 'record_assessment', 'approve_correction'}:
        control = request.get('args', {}).get('_fault')
        if control:
            observations = []
            clean = dict(request, args={key: value for key, value in request['args'].items() if key != '_fault'})
            with write_fault(control, observations):
                result = run(database, clean, reports, public)
            return dict(result, diagnostic=observations)
    if request['method'] == 'weight_configuration':
        arguments = request['args']
        with connect(database) as connection, connection.cursor() as cursor:
            cursor.execute('SELECT courseVersionId FROM courseOffering WHERE offeringId=%s', (arguments['offeringId'],))
            course_version = cursor.fetchone()[0]
            cursor.execute('SELECT weightConfigId,configVersion FROM weightConfig WHERE courseVersionId=%s '
                           'AND published=1 ORDER BY configVersion DESC LIMIT 1 FOR UPDATE', (course_version,))
            configuration, version = cursor.fetchone()
            if arguments['mode'] == 'in_place':
                try:
                    for name, weight in arguments['weights'].items():
                        cursor.execute('UPDATE weightComponent SET weight=%s WHERE weightConfigId=%s AND componentName=%s',
                                       (weight, configuration, name))
                except (pymysql.OperationalError, pymysql.IntegrityError) as error:
                    connection.rollback()
                    raise Rejected('CONFLICT', 'Used published configuration cannot be mutated') from error
            elif arguments['mode'] == 'new_version':
                cursor.execute('INSERT INTO weightConfig(courseVersionId,configVersion,published) VALUES(%s,%s,0)',
                               (course_version, version + 1))
                configuration = cursor.lastrowid
                cursor.executemany('INSERT INTO weightComponent(weightConfigId,componentName,weight) VALUES(%s,%s,%s)',
                                   [(configuration, name, weight) for name, weight in arguments['weights'].items()])
                cursor.execute('UPDATE weightConfig SET published=1 WHERE weightConfigId=%s', (configuration,))
            else:
                raise Rejected('VALIDATION_ERROR', 'Unknown configuration operation')
            connection.commit()
        return {'status': 'PUBLISHED', 'configurationId': configuration}
    if request['method'] == 'maintenance':
        with connect(database) as connection, connection.cursor() as cursor:
            cursor.execute('SELECT COUNT(*) FROM information_schema.columns WHERE table_schema=%s '
                           "AND table_name='courseversion' AND column_name='deliveryNote'", (database,))
            if not cursor.fetchone()[0]:
                apply_sql(database, Path(__file__).resolve().parents[1] / 'maintenance_probe/upgrade_add_delivery_note.sql', reports)
            connection.commit()
        return {'status': 'COMPLETED'}
    fault = request.get('args', {}).get('_fault')
    if request['method'] == 'replay_batch' and fault:
        def interrupt(point, sequence):
            if point == fault['point'] and sequence == fault['commitSeq']:
                raise Rejected('UNKNOWN_COMMIT', f'Injected {point} at {sequence}')
        engine = Replay(database, public, fault=interrupt)
        arguments = request['args']
        engine.stage(read_batches([public / 'change_batches' / name for name in arguments.get('batches', [])]))
        engine.stage(arguments.get('events', []))
        engine.apply(arguments.get('through'))
        return engine.report()
    return run(database, request, reports, public)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--database', required=True)
    parser.add_argument('--public-input', type=Path, required=True)
    parser.add_argument('--report-dir', type=Path, required=True)
    args = parser.parse_args()
    request = json.loads(sys.stdin.readline())
    try:
        result = dispatch(args.database, request, args.report_dir, args.public_input)
    except Rejected as error:
        result = {'error': error.code, 'message': str(error)}
    except (pymysql.OperationalError, pymysql.IntegrityError) as error:
        if request['method'] != 'weight_configuration' or error.args[0] not in (1644, 3819, 1451, 1452):
            raise
        result = {'error': 'VALIDATION_ERROR', 'message': str(error)}
    print(stable_json(result))
