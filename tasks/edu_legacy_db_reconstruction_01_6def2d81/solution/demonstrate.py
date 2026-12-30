from concurrent.futures import ThreadPoolExecutor
import csv
from datetime import datetime
import json
import os
from pathlib import Path
import subprocess
import time
from uuid import uuid4

from database import connect
from entrypoint import dispatch
from semantics import Rejected


ROOT = Path(__file__).resolve().parents[1]
PUBLIC = Path('/home/user/input/02_input_materials')
REPORTS = ROOT / 'reports'


def dump(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, default=str) + '\n')


def normalized(value):
    if isinstance(value, list):
        return sorted([normalized(item) for item in value], key=lambda item: json.dumps(item, sort_keys=True, default=str))
    if isinstance(value, dict):
        return {key: normalized(item) for key, item in value.items()
                if key not in {'gradeId', 'selectionId', 'factId', 'targetId', 'affiliationId', 'exemptionId'}
                and not (key == 'approvalId' and value.get('approvalSource') is not None)}
    return value


def main():
    identity = uuid4().hex[:8]
    chain, direct = 'edu_rem_chain_' + identity, 'edu_rem_direct_' + identity
    calls = []

    def call(database, method, arguments=None, key=None):
        request = {'method': method, 'args': arguments or {}}
        if key:
            request['requestId'] = key
        try:
            result = dispatch(database, request, REPORTS, PUBLIC)
        except Rejected as error:
            result = {'error': error.code, 'message': str(error)}
        calls.append({'database': database, 'request': request, 'result': result, 'observedAt': datetime.now().isoformat()})
        with (REPORTS / 'calls.jsonl').open('a') as stream:
            stream.write(json.dumps(calls[-1], default=str) + '\n')
        if isinstance(result, dict) and 'error' in result:
            raise AssertionError(result)
        return result

    first = json.loads((PUBLIC / 'batch_watermarks.json').read_text())['release_2_0_end']
    call(chain, 'install', {'version': 'deployed'})
    call(chain, 'upgrade', {'version': '2_0'})
    call(chain, 'replay_batch', {'batches': ['batch_001.jsonl'], 'through': first})
    call(direct, 'install', {'version': '2_1'})
    enrollment = {'enrollmentId': 1004, 'offeringId': 7, 'at': '2025-09-08T09:00:00+08:00'}
    request_id = 'demo-' + identity
    outcomes = {}
    for database in (chain, direct):
        selection = call(database, 'enroll', enrollment, request_id)
        assessment = call(database, 'record_assessment', {
            'enrollmentId': 1004, 'offeringId': 7, 'components': {'Assignment': '84.35', 'Final Exam': '96.50'},
            'validAt': '2025-12-18T09:00:00+08:00', 'recordedAt': '2025-12-18T09:05:00+08:00'}, request_id + '-grade')
        call(database, 'approve_correction', {'gradeId': assessment['gradeId'], 'newScore': '92.86',
             'approvalId': request_id + '-approval', 'validAt': '2025-12-18T09:00:00+08:00',
             'approvedAt': '2025-12-19T09:00:00+08:00', 'recordedAt': '2025-12-19T09:05:00+08:00'}, request_id + '-publish')
        outcomes[database] = selection
    prior = call(chain, 'request_status', {'requestId': request_id})
    call(chain, 'upgrade', {'version': '2_1'})
    retained = [call(chain, 'request_status', {'requestId': request_id}) for unused in range(2)]
    assert all(value == prior for value in retained)
    tail = call(chain, 'replay_batch', {'batches': ['batch_002.jsonl', 'batch_003.jsonl']})
    call(direct, 'replay_batch', {'batches': ['batch_001.jsonl', 'batch_002.jsonl', 'batch_003.jsonl']})
    comparisons = []
    for person in (1001, 1002, 1004):
        arguments = {'enrollmentId': person, 'validAt': '2026-06-10', 'knownAt': '2026-06-10'}
        for method in ('student_history_at', 'transcript_at', 'academic_summary_at', 'graduation_audit'):
            if method == 'graduation_audit' and person != 1004:
                continue
            options = dict(arguments)
            if method == 'graduation_audit':
                options['planVersion'] = 'CS-2025-V1'
            left = call(chain, method, options)
            right = call(direct, method, options)
            assert normalized(left) == normalized(right), (method, left, right)
            comparisons.append({'method': method, 'arguments': options, 'chain': left, 'direct': right})
    dump(REPORTS / 'path_comparison.json', comparisons)
    history = []
    for cutoff in ('2026-01-20T10:05:00+08:00', '2026-03-05T10:05:00+08:00', '2026-03-20T10:05:00+08:00'):
        history.append(call(chain, 'transcript_at', {'enrollmentId': 1001, 'validAt': '2026-01-17', 'knownAt': cutoff}))
    dump(REPORTS / 'bitemporal_queries.json', history)
    dump(REPORTS / 'transaction_replay_report.json', tail)
    source_tables = json.loads((PUBLIC / 'legacy_data/initial_snapshot.json').read_text())
    source_manifest = json.loads((PUBLIC / 'initial_snapshot_manifest.json').read_text())
    reconciliation = []
    with connect(chain) as connection, connection.cursor() as cursor:
        for table in source_tables:
            name = table['table']
            cursor.execute('SELECT column_name FROM information_schema.key_column_usage WHERE table_schema=%s '
                           "AND table_name=%s AND constraint_name='PRIMARY' ORDER BY ordinal_position", (chain, name))
            keys = [row[0] for row in cursor.fetchall()]
            for number, row in enumerate(table['rows']):
                selector = ' AND '.join('`' + key + '`=%s' for key in keys)
                cursor.execute('SELECT COUNT(*) FROM `' + name + '` WHERE ' + selector, tuple(row[key] for key in keys))
                retained_count = cursor.fetchone()[0]
                reconciliation.append({'sourceSystem': 'legacy_edu', 'sourceTable': name,
                    'sourceKey': json.dumps({key: row[key] for key in keys}, sort_keys=True),
                    'sourceRowHash': source_manifest['objects'][name]['row_sha256'][number],
                    'targetTable': name, 'targetDatabase': chain, 'retainedByKey': retained_count})
    with (REPORTS / 'source_reconciliation.csv').open('w', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=list(reconciliation[0]))
        writer.writeheader()
        writer.writerows(reconciliation)
    fields = sorted({key for row in tail['ledger'] for key in row})
    with (REPORTS / 'event_processing_ledger.csv').open('w', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        for row in tail['ledger']:
            writer.writerow({key: json.dumps(value) if isinstance(value, (dict, list)) else value for key, value in row.items()})
    (REPORTS / 'checkpoint_history.jsonl').write_text(''.join(json.dumps(row, default=str) + '\n' for row in tail['checkpoints']))
    with ThreadPoolExecutor(max_workers=3) as pool:
        concurrent = list(pool.map(lambda unused: call(chain, 'enroll', enrollment, request_id), range(3)))
    assert all(value == outcomes[chain] for value in concurrent)
    dump(REPORTS / 'concurrency.json', {'operation': 'same-request concurrent retry', 'outcomes': concurrent,
                                      'counts': call(chain, 'offering_counts', {'offeringId': 7})})
    before = call(chain, 'transcript_at', {'enrollmentId': 1004, 'validAt': '2026-06-10', 'knownAt': '2026-06-10'})
    maintenance = call(chain, 'maintenance')
    after = call(chain, 'transcript_at', {'enrollmentId': 1004, 'validAt': '2026-06-10', 'knownAt': '2026-06-10'})
    assert before == after
    with connect(chain) as connection, connection.cursor() as cursor:
        cursor.execute('SELECT COUNT(*),SUM(deliveryNote IS NULL) FROM courseVersion')
        count = cursor.fetchone()
        assert count[0] == count[1] and count[0] > 0
    dump(ROOT / 'maintenance_probe' / 'execution.json', {'database': chain, 'result': maintenance, 'rows': count, 'before': before, 'after': after})
    (ROOT / 'maintenance_probe' / 'maintenance_regression_report.md').write_text(
        '# Populated maintenance regression\n\nexecution.json records retained rows, NULL defaults, and equal transcript results.\n')
    recovery = {}
    for point in ('before_commit', 'after_commit'):
        database = 'edu_rem_recovery_' + point + '_' + identity
        call(database, 'install', {'version': '2_1'})
        initial = call(database, 'offering_counts', {'offeringId': 3})
        request = {'method': 'replay_batch', 'args': {'batches': ['batch_001.jsonl'], 'through': 101,
                   '_fault': {'point': point, 'commitSeq': 101}}}
        try:
            dispatch(database, request, REPORTS, PUBLIC)
        except Rejected as error:
            interrupted = {'error': error.code, 'message': str(error)}
        else:
            raise AssertionError('The requested recovery fault did not fire')
        observed = call(database, 'offering_counts', {'offeringId': 3})
        restored = call(database, 'replay_batch', {'batches': ['batch_001.jsonl'], 'through': 101})
        repeated = call(database, 'replay_batch', {'batches': ['batch_001.jsonl'], 'through': 101})
        assert restored == repeated
        assert observed['selected'] == initial['selected'] + int(point == 'after_commit')
        recovery[point] = {'initial': initial, 'interruption': interrupted, 'before_retry': observed,
                           'restored': restored, 'repeated': repeated}
    dump(REPORTS / 'recovery.json', recovery)
    dump(REPORTS / 'execution_chain.json', calls)
    (REPORTS / 'incremental_recovery_report.md').write_text(
        '# Recovery\n\nrecovery.json records real precommit rollback and postcommit acknowledgment-loss '
        'probes on isolated copies, then repeated replay with equal results. execution_chain.json records '
        'the same-chain release trace and committed request recovery before retry. DDL recovery uses '
        'the documented backup and reentrant scripts, not transaction rollback.\n')
    index = json.loads((ROOT / 'delivery.json').read_text())
    index['reports'] = [str(path.relative_to(ROOT)) for path in sorted(REPORTS.iterdir()) if path.is_file()]
    stages = [('Models and generation', 'generation.json'), ('Populated release chain', 'execution_chain.json'),
              ('Historical and graduation queries', 'path_comparison.json'), ('Concurrency and maintenance', 'concurrency.json')]
    for number, (label, filename) in enumerate(stages, 1):
        preview = REPORTS / f'stage_{number}.txt'
        body = json.loads((REPORTS / filename).read_text())
        preview.write_text(label + '\n' + json.dumps(body, indent=2, default=str)[:6500])
        screen = ROOT / f'stage_{number}.png'
        window_file = REPORTS / f'stage_{number}_window.txt'
        process = subprocess.Popen(['xterm', '-fa', 'DejaVu Sans Mono', '-fs', '10',
                                    '-geometry', '115x40+0+0', '-hold', '-e', 'sh', '-c',
                                    'printf "%s" "$WINDOWID" > "$1"; cat "$2"', 'evidence', str(window_file), str(preview)],
                                   env=dict(os.environ, DISPLAY=os.getenv('DISPLAY', ':0')))
        time.sleep(5)
        if process.poll() is not None:
            raise RuntimeError('Evidence terminal failed to open')
        window_id = str(int(window_file.read_text().strip(), 0))
        subprocess.run(['ffmpeg', '-hide_banner', '-loglevel', 'error', '-f', 'x11grab',
                        '-window_id', window_id, '-i', os.getenv('DISPLAY', ':0'),
                        '-frames:v', '1', '-y', str(screen)], check=True, timeout=30,
                       env=dict(os.environ, DISPLAY=os.getenv('DISPLAY', ':0')))
        process.terminate()
        process.wait(timeout=10)
        index['visuals'].append(screen.name)
    dump(ROOT / 'delivery.json', index)


if __name__ == '__main__':
    main()
