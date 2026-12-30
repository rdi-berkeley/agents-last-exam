import ast
from collections import deque
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
import traceback


SOURCE_EXTENSIONS = {'.py', '.md', '.sh', '.js', '.ts', '.sql', '.json', '.go', '.java', '.rs'}
MAX_SOURCE_FILES = 40
MAX_SOURCE_DEPTH = 4
MAX_CONTEXT_ATTEMPTS = 4


PLAN_CONTRACT = '''Extract execution wiring from this delivery, not an implementation or a score.
Return a compact JSON object as the entire reasoning string (no Markdown, under 4000 characters).
Extract ONLY the single entry and, for authorization, the single context requested below.
The object has releases, authorization, or generation with only that named entry, and needs_context.
releases maps create_2_0, create_2_1, upgrade_2_0, upgrade_2_1 to objects with source (path:line),
before and after (ordered companion actions), optional deployment (ordered COMPLETE submitted
deployment actions), and unavailable (null, or a specific reason wiring cannot be established).
Prefer deployment when a documented install/upgrade entry executes SQL, loading, migration and
version marking together. No separately callable DDL-free entry is required. With deployment,
the verifier independently tests indexed SQL against the database prestate, restores that state,
then executes before/deployment/after in the submitted dependency order, without injecting SQL
into that workflow. Otherwise the verifier inserts indexed_sql between before and after for a
genuinely split workflow. Do NOT read or request indexed SQL for wiring: its complete bytes are
executed separately using mysql, including DELIMITER support. Never regenerate or replace it.
An optional charset specifies a documented MySQL client charset (default utf8mb4).
Byte-order-marked UTF-16/32 SQL is losslessly decoded to UTF-8 for mysql; its original hash is retained.
Create starts without a database. Upgrade 2.0 starts with a populated deployed snapshot;
upgrade 2.1 starts with populated 2.0, first-phase replay and committed business writes.
Include actual submitted prerequisite assets and companion snapshot/migration entries in their
declared dependency order. Do not invent a split of an encapsulated entry, synthesize a version
marker update, or require its internal functions to be public callables. A complete install or
upgrade belongs in deployment and is allowed to execute indexed SQL once; that is NOT replay
of the independent isolated probe. Only split before/after companions must avoid repeating it.
Decide from documented behavior, not method names. The verifier independently observes schema
and server-statement multiplicities, including idempotent DDL attempts, to detect actual replay.
A snapshot loader may temporarily remove and exactly restore existing triggers.
Documented model-sourced adjuncts may update transitional trigger definitions: shared DROP
statements followed by distinct CREATE definitions are not reexecution of the indexed CREATE.
A command may invoke an existing submitted function when that is the documented companion entry;
it must not implement migrations or authorization itself. Preserve the candidate's chosen workflow.
Supplemental DDL must have a submitted source; never replace missing indexed DDL with support SQL.

Actions: {"kind":"sql_file","path":"output-relative path","cwd":".","charset":"utf8mb4"},
{"kind":"command","argv":[strings],"cwd":"output-relative directory or ."},
{"kind":"adapter","method":string,"args":object}, or (authorization fixture setup only)
{"kind":"sql","statement":string,"params":[values]}. No shell is implicitly used.
Strings may use {database}, {public}, {report}, {root}, {adapter} placeholders.

generation maps 2_0 or 2_1 to source (path:line), unavailable, argv (command array),
cwd (output-relative directory), and output ({output}, a root-relative generated file path,
or the literal stdout). Extract the documented executable model-to-SQL workflow for the
requested release, including delivered extensions or other object-level generators.
Use {model} for the indexed PDM input and {output} for a configurable SQL output file.
{root} is an isolated copy of the delivery; {adapter} is its adapter directory. Commands
run there without modifying the original. Fixed documented model/output paths are allowed:
the output file is removed before execution. A generator may save/normalize its working model;
byte changes alone are not a semantic failure, and the original delivery remains untouched.
Do not use the submitted create SQL as input, copy cached SQL, rebuild the PDM from another
source, or invent generation logic. The same documented generic command may be bound to
each release's indexed PDM. Installed /opt/edu/modeltool.py is available but NOT mandatory:
prefer the submitted documented generation entry, including extensions. Only use the installed
tool when the delivery actually declares it. Inspect and cite generation/extension explanation.
Generation is separate from release companion actions; the prohibition on generation in a
companion does not prohibit the requested generation entry. Example fragment:
{"needs_context":[],"generation":{"2_1":{"source":"guide.md:42","unavailable":null,
"argv":["python3","tools/generator.py","{model}","--output","{output}"],"cwd":".","output":"{output}"}}}

authorization maps enroll, record_assessment, approve_correction to objects with source,
unavailable, and contexts. Each contexts maps allowed, insufficient, closed to an object with
setup (actions preparing ONLY identity/account/grants in the isolated fixture), observe (a SELECT
returning one row with identity, active, granted, other_granted), and call (env object, argv array
of extra trusted command arguments, and optional command array overriding the normal entry).
The observe field is a SQL STRING, not an object; put synthetic fixture literals directly in this
SELECT, not a separate params field. setup is an array; call is an object. Exact fragment shape:
{"needs_context":[],"authorization":{"REQUESTED_ENTRY":{"source":"file:line","unavailable":null,
"contexts":{"REQUESTED_CONTEXT":{"setup":[],"observe":"SELECT ...","call":{"env":{},"argv":[]}}}}}}
For a release: {"needs_context":[],"releases":{"REQUESTED_ENTRY":{"source":"file:line",
"unavailable":null,"before":[],"after":[]}}} with actual companion actions.
Use {identity} in call values to bind the principal returned by observe at runtime; do not guess
surrogate or generated principal IDs. The independent SELECT must resolve the intended fixture principal.
The observed flags are 0/1; granted means the operation's own permission, not account-active.
Derive every observed flag from actual persisted account/grant relations or native database grants;
never substitute constant flags or the fixture's intended state for an independent SELECT.
Allowed is active and granted. Insufficient is active, lacks that operation's grant, but has a
different operation's grant. Closed has the needed grant but a closed account. Choose fixture
principals distinct from the student whose business payload is tested (1004).
Use actual equivalent permission names and joins; never assume canonical table/role names.
Use the declared trusted identity channel (env, CLI, or existing authenticated service entry),
never caller identity inside untrusted business JSON. Calls must retain the normal JSON protocol.
No new authentication implementation, bypass, edited candidate source, hard-coded business result,
or new mandatory manifest field. The supplied source may declare wiring absent from the guide.
Only controlled synthetic fixture credentials may be used, never Host or external credentials.
If implementation is absent or wiring cannot be established from the available material,
unavailable explains the precise limitation with a source citation; do not invent implementation.
Request genuinely additional source in needs_context (at most eight output-relative paths). Otherwise
needs_context is empty. Only the requested entry/context must be present; source citations are required.
Source discovery follows documented paths and local imports, including companions outside the adapter.
Inspect the supplied files before requesting context. A file with omitted=false is complete; do not
request it again. Missing files have missing=true; distinguish these from omitted source excerpts.
Requests for indexed SQL, complete files, or material already expanded to its cap receive one
explicit "no more is available" response. Decide from the available evidence, or mark the requested
entry/context unavailable with the limitation. Never keep requesting the same unavailable material.
Previously requested files remain available while dependencies are followed, within the stated limits.
Authorization also has diagnostic_tables: table-name/source-citation objects for tables that store
ONLY optional transport/security diagnostics, never request outcomes, business facts, grants or
required audit records. Normally this list is empty. Independent fingerprints retain all tables;
only these substantiated unrelated diagnostics may be excluded from the no-business-change check.
Do not run generation, modify the submission, replace required SQL, or recreate database objects
in a companion command. Call submitted helpers; never synthesize their business behavior.
This is a bounded factual extraction; acceptance is determined by independent execution later.
'''


def relative(root, value):
    if not isinstance(value, str) or not value or Path(value).is_absolute() or '..' in Path(value).parts:
        raise ValueError('Invalid extracted output-relative path')
    return root / value


def validate_actions(actions, release=False, encapsulated=False):
    if not isinstance(actions, list) or len(actions) > 16:
        raise ValueError('Malformed or unbounded execution steps')
    for action in actions:
        if not isinstance(action, dict):
            raise ValueError('Execution step must be an object')
        kind = action.get('kind')
        if kind in {'indexed_sql', 'sql_file'}:
            if not isinstance(action.get('charset', 'utf8mb4'), str) or not re.fullmatch('[A-Za-z0-9_]+', action.get('charset', 'utf8mb4')):
                raise ValueError('Invalid extracted MySQL charset')
            relative(Path('.'), action.get('cwd', '.'))
        if kind == 'indexed_sql' and release:
            continue
        if kind == 'sql_file':
            relative(Path('.'), action.get('path'))
        elif kind == 'command':
            validate_argv(action.get('argv'))
            relative(Path('.'), action.get('cwd', '.'))
        elif kind == 'adapter':
            if not isinstance(action.get('method'), str) or not isinstance(action.get('args', {}), dict):
                raise ValueError('Malformed adapter step')
        elif kind == 'sql' and not release:
            if not isinstance(action.get('statement'), str) or not isinstance(action.get('params', []), list):
                raise ValueError('Malformed fixture SQL')
        else:
            raise ValueError('Unsupported execution step: ' + str(kind))
    if release and sum(action['kind'] == 'indexed_sql' for action in actions) != (0 if encapsulated else 1):
        raise ValueError('Split releases need one indexed SQL step; complete entries execute it internally')


def validate_argv(value):
    if not isinstance(value, list) or not value or not all(isinstance(word, str) and word for word in value):
        raise ValueError('Malformed extracted argv')


def validate_plan(plan, sections=('releases', 'authorization'), entry_name=None, context_name=None):
    if not isinstance(plan, dict) or not isinstance(plan.get('needs_context'), list):
        raise ValueError('Malformed extracted execution plan')
    if not isinstance(plan.get('diagnostic_tables', []), list):
        raise ValueError('Diagnostic tables must be an array')
    for table in plan.get('diagnostic_tables', []):
        if not isinstance(table, dict) or not all(isinstance(table.get(key), str) and table[key] for key in ('table', 'source')):
            raise ValueError('Diagnostic-only tables require a table name and source citation')
    for section, names in [('generation', ('2_0', '2_1')),
                           ('releases', ('create_2_0', 'create_2_1', 'upgrade_2_0', 'upgrade_2_1')),
                           ('authorization', ('enroll', 'record_assessment', 'approve_correction'))]:
        if section not in sections:
            continue
        if not isinstance(plan.get(section), dict):
            raise ValueError('Requested section must be an object: ' + section)
        for name in names:
            if entry_name is not None and name != entry_name:
                continue
            entry = plan[section][name]
            if not isinstance(entry, dict):
                raise ValueError('Execution entry must be an object')
            if not isinstance(entry.get('source'), str) or not entry['source']:
                raise ValueError('Execution wiring needs a source citation')
            if entry.get('unavailable'):
                if not isinstance(entry['unavailable'], str):
                    raise ValueError('Missing implementation needs an explanation')
                continue
            if section == 'releases':
                validate_actions(entry['steps'], release=True, encapsulated=bool(entry.get('deployment')))
            elif section == 'generation':
                validate_argv(entry.get('argv'))
                relative(Path('.'), entry.get('cwd', '.'))
                if entry.get('output') not in {'{output}', 'stdout'}:
                    relative(Path('.'), entry.get('output'))
            else:
                if not isinstance(entry.get('contexts'), dict):
                    raise ValueError('Caller contexts must be an object')
                for label in ('allowed', 'insufficient', 'closed'):
                    if context_name is not None and label != context_name:
                        continue
                    context = entry['contexts'][label]
                    if not isinstance(context, dict):
                        raise ValueError('Caller context must be an object')
                    if context.get('unavailable'):
                        if not isinstance(context['unavailable'], str):
                            raise ValueError('Unavailable context needs an explanation')
                        continue
                    validate_actions(context['setup'])
                    if not isinstance(context.get('observe'), str) or not context['observe'].lstrip().upper().startswith(('SELECT ', 'WITH ')):
                        raise ValueError('Identity observation must be a SELECT string, not an object')
                    call = context['call']
                    if not isinstance(call, dict):
                        raise ValueError('Trusted call must be an object')
                    if not isinstance(call.get('env', {}), dict) or not all(
                            isinstance(key, str) and isinstance(value, str) for key, value in call.get('env', {}).items()):
                        raise ValueError('Malformed trusted environment')
                    if not isinstance(call.get('argv', []), list) or not all(isinstance(value, str) for value in call.get('argv', [])):
                        raise ValueError('Malformed trusted arguments')
                    if 'command' in call:
                        validate_argv(call['command'])
    return plan


def source_excerpt(lines, keywords, limit, requested=False):
    numbered = [f'{position + 1}: {line}' for position, line in enumerate(lines)]
    whole = '\n'.join(numbered)
    if len(whole.encode('utf-8')) <= limit:
        return whole, False
    anchors = [position for position, line in enumerate(lines) if keywords.search(line)]
    priority = list(range(min(24, len(lines))))
    priority += anchors
    for offset in range(1, 33 if requested else 19):
        priority.extend(position + offset for position in anchors if position + offset < len(lines))
        if offset <= 3:
            priority.extend(position - offset for position in anchors if position >= offset)
    priority += list(range(max(0, len(lines) - 24), len(lines)))
    selected = set()
    used = 0
    for position in dict.fromkeys(priority):
        size = len(numbered[position].encode('utf-8')) + 1
        if used + size <= limit:
            selected.add(position)
            used += size
    return '\n'.join(numbered[position] for position in sorted(selected)), len(selected) < len(lines)


def source_dependencies(root, path, text, adapter):
    tokens = re.findall(r'[\w./-]+\.(?:py|md|sh|js|ts|sql|json|go|java|rs)\b', text)
    tokens += re.findall(r'''["'`]([^"'`\n]+\.(?:py|md|sh|js|ts|sql|json|go|java|rs))["'`]''', text)
    references = [(value, (path.parent, root, adapter)) for value in tokens]
    if path.suffix == '.py':
        try:
            tree = ast.parse(text)
        except SyntaxError:
            tree = None
        for node in ast.walk(tree) if tree is not None else ():
            modules = []
            bases = (path.parent, root, adapter)
            if isinstance(node, ast.Import):
                modules = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                if node.level:
                    base = path.parent
                    for unused in range(node.level - 1):
                        base = base.parent
                    bases = (base,)
                modules = [node.module] if node.module else []
                modules += ['.'.join(part for part in (node.module, alias.name) if part)
                            for alias in node.names if alias.name != '*']
            for module in modules:
                module_path = module.replace('.', '/')
                references += [(module_path + '.py', bases), (module_path + '/__init__.py', bases)]
    found = set()
    for value, bases in references:
        if Path(value).is_absolute():
            continue
        for base in bases:
            candidate = Path(os.path.abspath(base / value))
            if candidate.is_relative_to(root) and candidate.suffix in SOURCE_EXTENSIONS and candidate.is_file():
                found.add(candidate)
                break
    return sorted(found, key=lambda item: (item.suffix in {'.md', '.json'}, str(item)))


def source_bundle(root, index, requested=(), installed=None):
    root = root.absolute()
    requested = [str(relative(root, name).relative_to(root)) for name in requested]
    adapter = relative(root, index['adapter'])
    preferred = [relative(root, index['guide']), adapter / 'candidate_manifest.json']
    indexed = {relative(root, release[kind]) for release in index['releases'].values() for kind in ('create', 'upgrade')}
    keywords = re.compile(r'auth|caller|permission|install|upgrade|migrat|snapshot|apply_sql|sql_file|def __init__|generat|extension|modeltool', re.I)
    candidates = sorted(path for path in adapter.rglob('*') if path.is_file() and path.suffix in SOURCE_EXTENSIONS and path not in indexed)
    pending = deque((path, 0) for path in dict.fromkeys([*(relative(root, name) for name in requested), *preferred]))
    selected = {}
    dependencies = {}
    depth_limited = []
    while len(selected) < MAX_SOURCE_FILES:
        if not pending:
            pending.extend((path, 0) for path in candidates if path not in selected)
        if not pending:
            break
        path, depth = pending.popleft()
        if path in selected:
            continue
        if path in indexed:
            continue
        if not path.is_file():
            selected[path] = None
            continue
        data = path.read_bytes()
        text = data.decode('utf-8-sig', 'replace')
        selected[path] = (text, len(data) < path.stat().st_size)
        discovered = source_dependencies(root, path, text, adapter)
        dependencies[str(path.relative_to(root))] = [str(child.relative_to(root)) for child in discovered]
        if depth < MAX_SOURCE_DEPTH:
            pending.extend((child, depth + 1) for child in discovered if child not in selected)
        elif any(child not in selected for child in discovered):
            depth_limited.append(str(path.relative_to(root)))
    result = {'index': index, 'installed_schema_observation': installed,
              'selection': '40 deterministic dependency/entry files, dependency depth 4; 240000 source bytes total; 6000 per normal file or 32000 per requested file and guide; complete small files, otherwise distributed relevant lines',
              'file_index': [str(path.relative_to(root)) for path in dict.fromkeys([*selected, *candidates])][:120],
              'dependencies': dependencies, 'depth_limited': depth_limited,
              'file_selection_omitted': any(path not in selected for path, depth in pending) or any(path not in selected for path in candidates),
              'indexed_sql': {kind + '_' + version: {'path': release[kind], 'action': {'kind': 'indexed_sql', 'cwd': '.'},
                               'context_response': 'no more is available: indexed SQL is executed verbatim, not read for wiring'}
                              for version, release in index['releases'].items() for kind in ('create', 'upgrade')},
              'files': []}
    remaining = 240000
    for path, content in selected.items():
        if content is None:
            result['files'].append({'path': str(path.relative_to(root)), 'missing': True})
            continue
        source, unread = content
        lines = source.splitlines()
        expanded = str(path.relative_to(root)) in requested or path == preferred[0]
        limit = min(32000 if expanded else 6000, remaining)
        text, omitted = source_excerpt(lines, keywords, limit, expanded)
        remaining -= len(text.encode('utf-8'))
        result['files'].append({'path': str(path.relative_to(root)), 'text': text,
                                'omitted': omitted or unread})
    return result


def release_entry(entry, index, name):
    if not isinstance(entry, dict):
        raise ValueError('Release entry must be an object')
    kind, version = name.split('_', 1)
    path = index['releases'][version][kind]
    relative(Path('.'), path)
    before = entry.get('before', [])
    after = entry.get('after', [])
    validate_actions(before)
    validate_actions(after)
    if 'deployment' in entry and not entry.get('unavailable'):
        deployment = entry['deployment']
        validate_actions(deployment)
        if not deployment:
            raise ValueError('Complete deployment must contain a submitted executable entry')
        result = dict(entry, indexed_path=path, steps=[*before, *deployment, *after])
        validate_actions(result['steps'], release=True, encapsulated=True)
        return result
    indexed = {'kind': 'indexed_sql', 'cwd': '.', 'charset': entry.get('charset', 'utf8mb4')}
    result = dict(entry, indexed_path=path, steps=[*before, indexed, *after])
    validate_actions(result['steps'], release=True)
    if any(action['kind'] == 'sql_file' and Path(action['path']) == Path(path) for action in before + after):
        raise ValueError('Companion repeats indexed SQL: ' + path)
    return result


def context_requests(root, paths, bundle, requested, exhausted):
    if not isinstance(paths, list) or len(paths) > 8:
        raise ValueError('At most eight context paths in an array')
    files = {item['path']: item for item in bundle['files']}
    indexed = {str(Path(item['path'])) for item in bundle['indexed_sql'].values()}
    notices = []
    fresh = []
    for value in paths:
        path = str(relative(root, value).relative_to(root))
        item = files.get(path, {})
        if path in indexed or path in requested or item.get('missing') or item.get('omitted') is False:
            if path not in exhausted:
                notices.append({'path': path, 'response': 'no more is available'})
                exhausted.add(path)
        else:
            fresh.append(path)
    return list(dict.fromkeys([*fresh, *requested]))[:24], notices


def extract_entry(root, index, work, installed, section, name, label, requested):
    from ale_verify import VerificationError
    from auxiliary_records import judge_auxiliary
    from evidence import pack

    fragment = '_'.join(part for part in (section, name, label) if part)
    started = time.monotonic()
    history = []
    exhausted = set()
    previous = None
    notices = []
    for attempt in range(MAX_CONTEXT_ATTEMPTS):
            evidence = work / f'interface_sources_{fragment}_{attempt}.json'
            bundle = source_bundle(root, index, requested, installed)
            document_sources = work / 'document_execution_sources.json'
            document_files = []
            if document_sources.is_file():
                document_files = json.loads(document_sources.read_text())['files']
                bundle['selected_document_execution_evidence'] = {
                    'files': document_files,
                    'meaning': 'Attached files contain bounded execution-specific facts and original records, with selection metadata. '
                               'Omitted report records are not missing implementation; inspect requested source context when needed.'}
            bundle['context_responses'] = notices
            evidence.write_text(json.dumps(pack(bundle), ensure_ascii=False), encoding='utf-8')
            record = work / f'interface_analysis_{fragment}_{attempt}.json'
            try:
                judge_auxiliary(record, record.stem, prompt=PLAN_CONTRACT + '\nRequested section: ' + section +
                             '\nRequested entry: ' + name + ('\nRequested context: ' + label if label else '') +
                             ('\nPrevious extraction problem: ' + previous if previous else ''),
                             files=[str(evidence), *document_files],
                             rubric={'extracted': {'score': 1, 'description': 'Wiring extracted, or specific absent implementation identified; not a task reward.'},
                                     'needs_context': {'score': 0, 'description': 'More submitted source is needed; list its paths in needs_context. This is not a candidate failure or task reward.'}})
            except VerificationError as error:
                raise RuntimeError('Execution interface Judge failed for ' + fragment) from error
            recorded = json.loads(record.read_text())
            try:
                plan = json.loads(recorded['criteria'][0]['reasoning'])
                if not isinstance(plan, dict):
                    raise ValueError('Execution fragment must be a JSON object')
                context_paths = plan.get('needs_context', [])
                if context_paths:
                    requested, notices = context_requests(root, context_paths, bundle, requested, exhausted)
                    previous = 'Context requested: ' + ', '.join(context_paths) + '; decide from supplied evidence or report unavailable.'
                    history.append({'attempt': attempt, 'problem': previous, 'context_responses': notices})
                    continue
                if section == 'releases':
                    plan[section][name] = release_entry(plan[section][name], index, name)
                validate_plan(plan, (section,), name, label)
            except (ValueError, KeyError, TypeError) as error:
                previous = str(error)
                history.append({'attempt': attempt, 'problem': previous, 'traceback': traceback.format_exc()})
                continue
            extracted = plan[section][name]
            break
    else:
        extracted = {'source': str(evidence), 'unavailable': fragment + ': wiring unavailable after ' +
                     str(MAX_CONTEXT_ATTEMPTS) + ' bounded attempts: ' + str(previous)}
        if section == 'releases':
            extracted = release_entry(extracted, index, name)
        plan = {}
    extracted['extraction_evidence'] = {'fragment': fragment, 'history': history, 'seconds': time.monotonic() - started,
                                      'sources': str(evidence), 'analysis': str(record)}
    return extracted, requested, plan.get('diagnostic_tables', []), bundle


def extract_plan(root, index, work, installed=None):
    combined = {'needs_context': [], 'diagnostic_tables': [], 'releases': {}, 'authorization': {}}
    fragments = [('releases', name, None) for name in ('create_2_0', 'create_2_1', 'upgrade_2_0', 'upgrade_2_1')]
    fragments += [('authorization', name, label) for name in ('enroll', 'record_assessment', 'approve_correction')
                  for label in ('allowed', 'insufficient', 'closed')]
    remembered = {'releases': [], 'authorization': []}
    for section, name, label in fragments:
        extracted, requested, diagnostics, bundle = extract_entry(root, index, work, installed, section, name, label,
                                                                  list(remembered[section]))
        remembered[section] = requested
        if section == 'releases':
            combined[section][name] = extracted
        else:
            target = combined[section].setdefault(name, {'source': extracted['source'], 'unavailable': None, 'contexts': {}})
            context = ({'unavailable': extracted['unavailable'], 'source': extracted['source']}
                       if extracted.get('unavailable') else extracted['contexts'][label])
            context['extraction_evidence'] = extracted['extraction_evidence']
            target['contexts'][label] = context
            if extracted['source'] not in target['source']:
                target['source'] += '; ' + extracted['source']
            tables = {item['table']: item for item in combined['diagnostic_tables']}
            tables.update({item['table']: item for item in diagnostics})
            combined['diagnostic_tables'] = list(tables.values())
            combined['authorization_sources'] = sorted(bundle['files'], key=lambda item: (
                not bool(re.search(r'auth|business|operations|candidate|entrypoint', item['path'], re.I)), item['path']))[:8]
        (work / 'execution_plan.json').write_text(json.dumps(combined, ensure_ascii=False, indent=2), encoding='utf-8')
    validate_plan(combined)
    (work / 'execution_plan.json').write_text(json.dumps(combined, ensure_ascii=False, indent=2), encoding='utf-8')
    return combined


def expand(value, candidate, database, root):
    values = {'database': candidate.prefix + '_' + database, 'public': str(candidate.public),
              'report': str(candidate.output), 'root': str(root), 'adapter': str(candidate.directory)}
    if isinstance(value, str):
        for name, replacement in values.items():
            value = value.replace('{' + name + '}', replacement)
        return value
    if isinstance(value, dict):
        return {name: expand(item, candidate, database, root) for name, item in value.items()}
    if isinstance(value, list):
        return [expand(item, candidate, database, root) for item in value]
    return value


def run_action(action, candidate, database, root):
    import pymysql
    from audit import connect, delivered_database_error
    from process_checks import run_entry
    from sql_checks import execute_sql_file

    action = expand(action, candidate, database, root)
    kind = action['kind']
    actual_db = candidate.prefix + '_' + database
    if kind == 'sql_file':
        return execute_sql_file(relative(root, action['path']), actual_db,
                                relative(root, action.get('cwd', '.')), charset=action.get('charset', 'utf8mb4'))
    if kind == 'adapter':
        return candidate.ok(database, action['method'], action.get('args', {}))
    if kind == 'sql':
        try:
            with connect(actual_db) as connection, connection.cursor() as cursor:
                cursor.execute(action['statement'], action.get('params', []))
        except pymysql.MySQLError as error:
            delivered_database_error(error, 'Extracted fixture SQL could not execute')
        return {'executed': True}
    if kind == 'command':
        command = action['argv']
        if command[0] in {'python', 'python3'}:
            command = [sys.executable, *command[1:]]
        result = run_entry(command, relative(root, action.get('cwd', '.')), capture_output=True, timeout=180)
        return {'returncode': result.returncode, 'stdout': result.stdout.decode('utf-8', 'replace')[-4000:]}
    raise ValueError('Unknown execution action')
