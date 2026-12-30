from collections import Counter
from contextlib import contextmanager
from hashlib import sha256
import json
import re


TOKENS = re.compile(r"'(?:''|\\.|[^'\\])*'|\"(?:\"\"|\\.|[^\"\\])*\"|`(?:``|[^`])*`|/\*[\s\S]*?\*/|--(?=\s)[^\n]*|\#[^\n]*|[\w$]+|[^\s]", re.UNICODE)
STRUCTURAL = {'create', 'alter', 'drop', 'truncate', 'rename'}
OBJECTS = {'table', 'view', 'trigger', 'procedure', 'function', 'event', 'index'}


def statement_tokens(statement):
    tokens = []
    for match in TOKENS.finditer(statement):
        token = match.group()
        if token.startswith('/*!'):
            tokens.extend(statement_tokens(re.sub(r'^/\*!\d*\s*|\*/$', '', token)))
            continue
        if token.startswith(('/*', '--', '#')):
            continue
        tokens.append(token if token.startswith(("'", '"')) else token.strip('`').lower())
    return tokens


def statement_text(statement):
    if isinstance(statement, bytes):
        try:
            return statement.decode('utf-8')
        except UnicodeDecodeError:
            return statement.decode('latin1')
    return statement


def statement_identity(statement):
    statement = statement_text(statement)
    tokens = statement_tokens(statement)
    while tokens and tokens[-1] == ';':
        tokens.pop()
    normalized = json.dumps(tokens, ensure_ascii=False, separators=(',', ':'))
    kind = next((token for token in tokens[1:32] if token in OBJECTS), None)
    structural = bool(tokens and tokens[0] in STRUCTURAL and kind)
    trigger_name = None
    if structural and kind == 'trigger':
        position = tokens.index(kind) + 1
        while position < len(tokens) and tokens[position] in {'if', 'not', 'exists'}:
            position += 1
        if position + 2 < len(tokens) and tokens[position + 1] == '.':
            position += 2
        if position < len(tokens):
            trigger_name = tokens[position]
    return {'sha256': sha256(normalized.encode()).hexdigest(),
            'operation': tokens[0] if tokens else '', 'object_kind': kind if structural else None,
            'trigger_name': trigger_name,
            'structural': structural, 'excerpt': statement[:320] if structural else None}


def summarize_statements(rows, database, connections, tracked_signatures=()):
    signatures = {}
    counts = Counter()
    total, other = 0, 0
    last_statement = None
    tracked = Counter()
    connections = dict(connections)
    for row in rows:
        thread = row['thread_id']
        statement = statement_text(row['argument'])
        command = statement_text(row['command_type'])
        if command == 'Connect':
            matched = re.search(r'\bon (.*?) using ', statement)
            connections[thread] = matched.group(1) if matched else None
            continue
        if command == 'Init DB':
            connections[thread] = statement
            continue
        tokens = statement_tokens(statement)
        if tokens and tokens[0] == 'use' and len(tokens) > 1:
            connections[thread] = tokens[1]
        qualified = any(value == database and tokens[position + 1] == '.'
                        for position, value in enumerate(tokens[:-1]))
        if connections.get(thread) != database and not qualified:
            other += 1
            continue
        total += 1
        identity = statement_identity(statement)
        last_statement = identity
        if identity['sha256'] in tracked_signatures:
            tracked[identity['sha256']] += 1
        counts[identity['operation']] += 1
        if identity['structural']:
            saved = signatures.setdefault(identity['sha256'], dict(identity, count=0))
            saved['count'] += 1
    return {'statement_count': total, 'other_database_statements': other,
            'operation_counts': dict(counts), 'structural_statements': list(signatures.values()),
            'last_statement': last_statement, 'tracked_statement_counts': dict(tracked),
            'database': database,
            'mechanism': 'MySQL general query log in the isolated verifier server, scoped by observed connection database/USE or qualified SQL, including attempted idempotent DDL; not a schema-difference inference'}


@contextmanager
def capture_statements(target, database, tracked_signatures=()):
    import pymysql
    from audit import connect

    with connect() as connection, connection.cursor(pymysql.cursors.SSDictCursor) as cursor:
        cursor.execute('SELECT @@global.general_log AS enabled, @@global.log_output AS output, CONNECTION_ID() AS connection_id')
        previous = cursor.fetchone()
        cursor.fetchall()
        cursor.execute('SELECT ID, DB FROM information_schema.processlist')
        connections = {row['ID']: row['DB'] for row in cursor.fetchall()}
        cursor.execute('SET GLOBAL general_log=OFF')
        cursor.execute("SET GLOBAL log_output='TABLE'")
        cursor.execute('TRUNCATE TABLE mysql.general_log')
        cursor.execute('SET GLOBAL general_log=ON')
        try:
            yield
        finally:
            cursor.execute('SET GLOBAL general_log=OFF')
            try:
                cursor.execute("SELECT thread_id, command_type, argument FROM mysql.general_log WHERE thread_id<>%s AND command_type IN ('Query','Execute','Connect','Init DB') ORDER BY event_time", (previous['connection_id'],))
                target.update(summarize_statements(iter(cursor.fetchone, None), database, connections, tracked_signatures))
            finally:
                cursor.execute('SET GLOBAL log_output=%s', (previous['output'],))
                cursor.execute('SET GLOBAL general_log=%s', (previous['enabled'],))


def trigger_restoration(traces, before, after):
    return (bool(before.get('triggers')) and before['triggers'] == after.get('triggers') and
            any(trace['operation_counts'].get(operation, 0)
                for trace in traces for operation in ('insert', 'update', 'replace')) and
            any(item['operation'] == 'drop' and item['object_kind'] == 'trigger'
                for trace in traces for item in trace['structural_statements']))


def repeated_structure(indexed, companion, before, after, data_loading=False, restoration=False, companion_traces=None):
    originals = {item['sha256'] for item in indexed['structural_statements']}
    trigger_updates = {item['trigger_name'] for trace in (companion_traces or [companion])
                       for item in trace['structural_statements']
                       if item['object_kind'] == 'trigger' and item['operation'] == 'create'
                       and item.get('trigger_name') and item['sha256'] not in originals}
    operations = companion['operation_counts']
    trigger_roundtrip = restoration or (before.get('triggers') == after.get('triggers') and
                         bool(before.get('triggers')) and
                         any(item['operation'] == 'drop' and item['object_kind'] == 'trigger'
                             for item in companion['structural_statements']) and
                         (data_loading or any(operations.get(operation, 0) for operation in ('insert', 'update', 'replace'))))
    repeated = [item for item in companion['structural_statements'] if item['sha256'] in originals
                and not (item['object_kind'] == 'trigger' and (trigger_roundtrip or
                         (item['operation'] == 'drop' and item.get('trigger_name') in trigger_updates)))]
    return {'repeated_indexed_structure': repeated,
            'preserved_trigger_roundtrip': trigger_roundtrip,
            'distinct_trigger_updates': sorted(trigger_updates),
            'policy': 'Matching server-observed indexed definitions are replay, even if the schema is unchanged. Exact trigger restoration around data loading is allowed. A shared DROP followed by a distinct CREATE for the same trigger is a supplemental update, not replay of its indexed definition. Such documented model-sourced adjuncts do not substitute for missing indexed SQL; their source and final-schema correctness remain independently judged.'}


def deployment_structure(indexed, traces, before, after):
    combined = {'operation_counts': dict(sum((Counter(trace['operation_counts']) for trace in traces), Counter())),
                'structural_statements': []}
    statements = {}
    for trace in traces:
        for item in trace['structural_statements']:
            saved = statements.setdefault(item['sha256'], dict(item, count=0))
            saved['count'] += item['count']
    originals = {item['sha256']: item for item in indexed['structural_statements']}
    missing = []
    for digest, item in originals.items():
        observed = statements.get(digest, {}).get('count', 0)
        if observed < item['count']:
            missing.append(dict(item, observed_count=observed))
    for digest, item in statements.items():
        excess = item['count'] - originals.get(digest, {}).get('count', 0)
        if excess > 0:
            combined['structural_statements'].append(dict(item, count=excess))
    audit = repeated_structure(indexed, combined, before, after,
        restoration=trigger_restoration(traces, before, after), companion_traces=traces)
    audit['missing_indexed_structure'] = missing
    audit['policy'] = ('The independent indexed-SQL probe runs on restored prestate, not in the deployment. '
                       'Subtract its statement multiplicities once from the actual complete workflow; '
                       'only excess matching structural statements are replay. ' + audit['policy'])
    return audit
