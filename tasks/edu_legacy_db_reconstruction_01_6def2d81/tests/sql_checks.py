from hashlib import sha256
import codecs
import os
from pathlib import Path
import re
import subprocess


def sql_text(data):
    for marker, encoding in ((codecs.BOM_UTF32_LE, 'utf-32'), (codecs.BOM_UTF32_BE, 'utf-32'),
                             (codecs.BOM_UTF16_LE, 'utf-16'), (codecs.BOM_UTF16_BE, 'utf-16')):
        if data.startswith(marker):
            return data.decode(encoding), encoding
    try:
        return data.decode('utf-8-sig'), 'utf-8'
    except UnicodeDecodeError:
        return data.decode('latin1'), 'declared-client-charset'


def has_sql(text):
    token = re.compile(r"'(?:''|\\.|[^'\\])*'|\"(?:\"\"|\\.|[^\"\\])*\"|`(?:``|[^`])*`|/\*[\s\S]*?\*/|--(?=\s)[^\n]*|\#[^\n]*")
    cleaned = token.sub(lambda match: match.group() if match.group()[0] in "'\"`" or match.group().startswith('/*!') else '', text)
    cleaned = re.sub(r'^\s*DELIMITER\s+\S+\s*$', '', cleaned, flags=re.M | re.I)
    return bool(cleaned.strip().strip(';').strip())


def sql_inventory(root, index):
    result = {}
    for version in ('2_0', '2_1'):
        for kind in ('create', 'upgrade'):
            name = kind + '_' + version
            path = root / index['releases'][version][kind]
            record = {'path': str(path.relative_to(root)), 'accessible': path.is_file()}
            result[name] = record
            if not record['accessible']:
                record['problem'] = 'Required indexed SQL file is absent'
                continue
            digest = sha256()
            chunks = []
            with path.open('rb') as source:
                for chunk in iter(lambda: source.read(65536), b''):
                    digest.update(chunk)
                    chunks.append(chunk)
            data = b''.join(chunks)
            record.update(bytes=len(data), sha256=digest.hexdigest())
            try:
                text, encoding = sql_text(data)
                record['executable_content'] = has_sql(text)
                record['encoding'] = encoding
            except UnicodeDecodeError:
                record['problem'] = 'SQL has an invalid byte-order-marked encoding'
            else:
                if not record['executable_content']:
                    record['problem'] = 'SQL is empty or contains comments/delimiters only'
    return result


def execute_sql_file(path, database, root, expected_digest=None, charset='utf8mb4', timeout=180, trace_sql=False):
    from audit import CandidateFailure, InspectionFailure, connect

    if not path.is_file():
        raise CandidateFailure('Required SQL absent: ' + str(path))
    data = path.read_bytes()
    if expected_digest is not None and sha256(data).hexdigest() != expected_digest:
        raise CandidateFailure('A companion changed the indexed SQL; generated replacements are not submitted-script evidence')
    try:
        text, encoding = sql_text(data)
        executable = has_sql(text)
    except UnicodeDecodeError as error:
        raise CandidateFailure('Required SQL has a malformed declared encoding: ' + str(path)) from error
    if not executable:
        raise CandidateFailure('Required SQL is empty: ' + str(path))
    if not re.fullmatch('edu_rem_[a-z0-9_]+', database):
        raise ValueError('Unsafe verifier database name')
    if not re.fullmatch('[A-Za-z0-9_]+', charset):
        raise ValueError('Invalid extracted MySQL character set')
    transmitted = text.encode('utf-8') if encoding in {'utf-16', 'utf-32'} else data
    if transmitted != data:
        charset = 'utf8mb4'
    with connect() as connection, connection.cursor() as cursor:
        cursor.execute('CREATE DATABASE IF NOT EXISTS `' + database + '` CHARACTER SET utf8mb4')
    command = ['/usr/bin/mysql', '--no-defaults', '--protocol=tcp', '--host=' + os.environ['EDUDB_HOST'],
               '--port=' + os.environ['EDUDB_PORT'], '--user=' + os.environ['EDUDB_USER'],
               '--default-character-set=' + charset, "--init-command=SET time_zone='+08:00'", database]
    if trace_sql:
        command.insert(-1, '--verbose')
    try:
        result = subprocess.run(command, input=transmitted, capture_output=True, cwd=root,
                                env=dict(os.environ, MYSQL_PWD=os.environ['EDUDB_PASSWORD']), timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise InspectionFailure('SQL inspection did not complete: ' + str(path)) from error
    evidence = {'path': str(path), 'sha256': sha256(data).hexdigest(), 'bytes': len(data),
                'client_charset': charset, 'transcoding': encoding + ' to UTF-8' if transmitted != data else None,
                'executed_sha256': sha256(transmitted).hexdigest(),
                'returncode': result.returncode, 'stdout': result.stdout.decode('utf-8', 'replace')[-4000:],
                'stderr': result.stderr.decode('utf-8', 'replace')[-4000:]}
    if result.returncode:
        with connect() as connection, connection.cursor() as cursor:
            cursor.execute('SELECT 1')
        if re.search(r'ERROR (1048|1049|1050|1051|1054|1060|1061|1062|1064|1091|1109|1136|1142|1143|1146|1205|1213|1264|1265|1292|1305|1364|1366|1406|1451|1452|1644|3819)\b', evidence['stderr']):
            if trace_sql:
                from statement_audit import statement_identity

                statements = re.findall(rb'(?:^|\n)--------------\r?\n(.*?)\r?\n--------------(?:\r?\n|$)', result.stdout, re.S)
                if not statements:
                    raise InspectionFailure('MySQL failed without the requested statement echo; cannot identify the failing indexed statement')
                evidence['failed_statement'] = statement_identity(statements[-1])
                evidence['failed_statement_source'] = 'mysql --verbose echo; syntax errors need not appear in the server general log'
            failure = CandidateFailure('Submitted SQL execution failed: ' + str(evidence))
            failure.sql_execution = evidence
            raise failure
        error = subprocess.CalledProcessError(result.returncode, command, output=result.stdout, stderr=result.stderr)
        raise InspectionFailure('SQL inspection connection/tool failure: ' + evidence['stderr']) from error
    return evidence


def execute_release(candidate, root, index, plans, version, kind, database):
    from audit import CandidateFailure, schema_inventory
    from execution_plan import relative, run_action, validate_actions
    from statement_audit import capture_statements, repeated_structure, trigger_restoration

    name = kind + '_' + version
    entry = plans['releases'][name]
    evidence = {'source': entry['source'], 'steps': []}
    candidate.probe_evidence = getattr(candidate, 'probe_evidence', {})
    candidate.probe_evidence[name] = evidence
    if entry.get('unavailable'):
        raise CandidateFailure('Required plan entry releases_' + name + ' unavailable: ' + entry['unavailable'])
    validate_actions(entry['steps'], release=True, encapsulated=bool(entry.get('deployment')))
    indexed = root / index['releases'][version][kind]
    inventory = plans['indexed_sql'][name]
    evidence['indexed_file'] = inventory
    if inventory.get('problem'):
        raise CandidateFailure(inventory['problem'])
    if entry.get('deployment'):
        return execute_encapsulated(candidate, root, entry, indexed, inventory, database, evidence)
    companions = []
    indexed_trace = None
    for action in entry['steps']:
        step = {'action': action, 'status': 'STARTED'}
        evidence['steps'].append(step)
        step['before_schema'] = schema_inventory(candidate.prefix + '_' + database)
        step['server_statements'] = {}
        if action['kind'] == 'indexed_sql':
            evidence['before_indexed_sql'] = step['before_schema']
            with capture_statements(step['server_statements'], candidate.prefix + '_' + database):
                step['execution'] = execute_sql_file(indexed, candidate.prefix + '_' + database,
                    relative(root, action.get('cwd', '.')), expected_digest=inventory['sha256'],
                    charset=action.get('charset', 'utf8mb4'))
            indexed_trace = step['server_statements']
            evidence['immediately_after_indexed_sql'] = schema_inventory(candidate.prefix + '_' + database)
        else:
            with capture_statements(step['server_statements'], candidate.prefix + '_' + database):
                step['execution'] = run_action(action, candidate, database, root)
            step['after_schema'] = schema_inventory(candidate.prefix + '_' + database)
            companions.append(step)
        if not indexed.is_file() or sha256(indexed.read_bytes()).hexdigest() != inventory['sha256']:
            raise CandidateFailure('A companion changed the submitted indexed SQL')
        step['status'] = 'COMPLETED'
    data_loading = any(companion['server_statements']['operation_counts'].get(operation, 0)
                       for companion in companions for operation in ('insert', 'update', 'replace'))
    evidence['companion_data_loading_observed'] = data_loading
    evidence['completed_schema'] = schema_inventory(candidate.prefix + '_' + database)
    restoration = trigger_restoration([companion['server_statements'] for companion in companions],
                                      evidence['immediately_after_indexed_sql'], evidence['completed_schema'])
    for companion in companions:
        companion['replay_audit'] = repeated_structure(indexed_trace, companion['server_statements'],
            companion['before_schema'], companion['after_schema'], data_loading=data_loading, restoration=restoration,
            companion_traces=[step['server_statements'] for step in companions])
        if companion['replay_audit']['repeated_indexed_structure']:
            companion['status'] = 'REPEATED_INDEXED_SQL'
            raise CandidateFailure('Companion actually repeated indexed structural SQL; see server_statements and replay_audit')
    reject_noop_substitution(indexed_trace, evidence['before_indexed_sql'],
                            evidence['immediately_after_indexed_sql'], evidence['completed_schema'])
    return evidence


def reject_noop_substitution(trace, before, indexed_after, completed):
    from audit import CandidateFailure

    if (not trace['structural_statements'] and before == indexed_after and before != completed and
            not any(trace['operation_counts'].get(operation, 0) for operation in ('insert', 'update', 'replace', 'delete', 'call'))):
        raise CandidateFailure('Indexed SQL has no schema or data effect; deployment structure comes entirely from substitute actions')


def execute_encapsulated(candidate, root, entry, indexed, inventory, database, evidence):
    from audit import CandidateFailure, schema_inventory
    from database_checkpoint import restored_prestate
    from evidence import schema_comparison
    from execution_plan import run_action
    from statement_audit import capture_statements, deployment_structure

    actual_database = candidate.prefix + '_' + database
    evidence['layout'] = 'complete submitted deployment; independent SQL probe restored before deployment'
    tracked_signatures = set()

    def action_step(action):
        step = {'action': action, 'status': 'STARTED', 'server_statements': {},
                'before_schema': schema_inventory(actual_database)}
        evidence['steps'].append(step)
        with capture_statements(step['server_statements'], actual_database, tracked_signatures):
            step['execution'] = run_action(action, candidate, database, root)
        step['after_schema'] = schema_inventory(actual_database)
        if not indexed.is_file() or sha256(indexed.read_bytes()).hexdigest() != inventory['sha256']:
            raise CandidateFailure('A deployment action changed the submitted indexed SQL')
        step['status'] = 'COMPLETED'
        return step

    for action in entry.get('before', []):
        action_step(action)
    evidence['before_indexed_sql'] = schema_inventory(actual_database)
    independent = {'server_statements': {}, 'checkpoint': {}}
    evidence['independent_indexed_sql'] = independent
    indexed_error = None
    with restored_prestate(actual_database, independent['checkpoint']):
        try:
            with capture_statements(independent['server_statements'], actual_database):
                independent['execution'] = execute_sql_file(indexed, actual_database, root,
                    expected_digest=inventory['sha256'], charset=entry.get('charset', 'utf8mb4'), trace_sql=True)
        except CandidateFailure as error:
            indexed_error = error
            independent.update(status='FAILED', reason=str(error))
            independent['execution'] = getattr(error, 'sql_execution', {})
        else:
            independent['status'] = 'COMPLETED'
        evidence['immediately_after_indexed_sql'] = schema_inventory(actual_database)
    failed_statement = independent.get('execution', {}).get('failed_statement') if indexed_error is not None else None
    if failed_statement:
        tracked_signatures.add(failed_statement['sha256'])
    for action in [*entry['deployment'], *entry.get('after', [])]:
        action_step(action)
    evidence['completed_schema'] = schema_inventory(actual_database)
    evidence['indexed_vs_deployment'] = schema_comparison(evidence['immediately_after_indexed_sql'], evidence['completed_schema'])
    evidence['deployment_audit'] = deployment_structure(independent['server_statements'],
        [step['server_statements'] for step in evidence['steps']],
        evidence['immediately_after_indexed_sql'], evidence['completed_schema'])
    if indexed_error is not None:
        occurrences = sum(step['server_statements']['tracked_statement_counts'].get(failed_statement['sha256'], 0)
                          for step in evidence['steps']) if failed_statement else 0
        independent['failed_statement_observed_in_complete_deployment'] = occurrences
        if not occurrences:
            raise CandidateFailure('Independent indexed SQL failed and its failing statement was not executed by the complete deployment: ' + str(indexed_error)) from indexed_error
    if evidence['deployment_audit']['missing_indexed_structure']:
        raise CandidateFailure('Complete deployment substituted or omitted indexed SQL structure; see independent execution and deployment_audit')
    if evidence['deployment_audit']['repeated_indexed_structure']:
        raise CandidateFailure('Complete deployment actually replayed indexed structural SQL; see deployment_audit')
    if indexed_error is None:
        reject_noop_substitution(independent['server_statements'], evidence['before_indexed_sql'],
                                evidence['immediately_after_indexed_sql'], evidence['completed_schema'])
    if indexed_error is not None:
        independent['status'] = 'REQUIRES_DEPLOYMENT_CONTEXT_REVIEW'
        independent['limitation'] = ('The standalone probe starts at the outer release prestate, not an internal SQL boundary. '
            'The complete submitted entry succeeded and includes the observed indexed structural statements. '
            'Inspect its declared inline prerequisites and final effects; do not require those prerequisites '
            'to be separately callable. This does not excuse invalid or substituted indexed SQL.')
    return evidence
