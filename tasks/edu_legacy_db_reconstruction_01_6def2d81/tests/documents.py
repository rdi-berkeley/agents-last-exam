import csv
import codecs
from hashlib import sha256
import io
import json
from pathlib import Path
import re

from evidence import encoded, shared_evidence


DOCUMENT_POLICY = '''The report corpus is normalized without filename or private-column gates.
CSV, JSON/JSONL and Markdown are normalized by their syntax, never by private column names.
Each record retains its source path and JSON pointer, CSV row or Markdown line location.
Each item receives a bounded content-relevant selection with exact population counts,
source locations and explicit omissions. Omitted records are not absent deliverables.
After shared-reference/table decoding, {"$report_object":[[key,value],...]} restores a
literal report dictionary; its restored keys are NOT further encoding instructions.
Interpret the selected records by meaning, not filenames, language or preferred layout.
Inspect contradictions as well as support. Normalization errors are not failed business
conditions. Native continuation checks every record's actual endpoints and kinds, and
native merge reproduction independently compares the resulting inventories. Interpret
mapping direction in context rather than requiring specific column labels. Grade the
deliverables and reproducibility, not historical solver actions. No GUI/COM trace is
required for an equivalent verified object-level operation in the substitute environment.
No criterion gains a new report, schema, naming, section-order or granularity requirement.
'''
MAX_DOCUMENT_PARTS = 16

GUID = re.compile(r'(?i)(?<![0-9a-f])[{]?[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}[}]?(?![0-9a-f])')


def identity(value):
    return str(value).strip().strip('{}').lower()


def pointer_part(value):
    return str(value).replace('~', '~0').replace('/', '~1')


def json_records(value, pointer='', context=()):
    if isinstance(value, list):
        yield {'location': pointer, 'context': context, 'node_kind': 'array', 'value': {'length': len(value)}}
        for position, child in enumerate(value):
            yield from json_records(child, pointer + '/' + str(position), context)
    elif isinstance(value, dict) and (any(isinstance(child, list) for child in value.values())
                                     or len(encoded(value).encode('utf-8')) > 16000):
        yield {'location': pointer, 'context': context, 'node_kind': 'object', 'value': {'keys': list(value)}}
        context = (*context, {'location': pointer, 'fields': {key: child for key, child in value.items()
                                                            if not isinstance(child, (dict, list)) and not GUID.fullmatch(key)}})
        for key, child in value.items():
            yield from json_records(child, pointer + '/' + pointer_part(key), context)
    else:
        yield {'location': pointer, 'context': context, 'node_kind': 'value', 'value': value}


def markdown_records(text):
    lines = text.splitlines()
    position = 0
    headings = []
    while position < len(lines):
        line = lines[position]
        heading = re.match(r'^(#{1,6})\s+(.+)$', line)
        if heading:
            depth = len(heading.group(1))
            headings = [item for item in headings if item[0] < depth] + [(depth, heading.group(2))]
        if position + 1 < len(lines) and '|' in line and re.fullmatch(r'[\s|:\-]+', lines[position + 1]) and '-' in lines[position + 1]:
            headers = [cell.strip() for cell in line.strip().strip('|').split('|')]
            yield {'location': f'line:{position + 1}', 'context': headings, 'node_kind': 'schema', 'value': line + '\n' + lines[position + 1]}
            position += 2
            while position < len(lines) and '|' in lines[position] and lines[position].strip():
                cells = [cell.strip() for cell in lines[position].strip().strip('|').split('|')]
                value = dict(zip(headers, cells)) if len(cells) == len(headers) and len(set(headers)) == len(headers) else lines[position]
                yield {'location': f'line:{position + 1}', 'context': headings, 'value': value}
                position += 1
            continue
        start = position
        block = []
        characters = 0
        while position < len(lines):
            if block and (not lines[position].strip() or re.match(r'^#{1,6}\s', lines[position])):
                break
            if block and position + 1 < len(lines) and '|' in lines[position] and re.fullmatch(r'[\s|:\-]+', lines[position + 1]):
                break
            block.append(lines[position])
            characters += len(lines[position])
            position += 1
            if characters >= 16000:
                break
        if block:
            yield {'location': f'line:{start + 1}-{position}', 'context': headings, 'value': '\n'.join(block)}
        while position < len(lines) and not lines[position].strip():
            position += 1


def bounded_records(record):
    value = record['value']
    if len(encoded(value).encode('utf-8')) <= 16000:
        yield record
    elif isinstance(value, str):
        for start in range(0, len(value), 4000):
            context = [*(record.get('context') or []), {'text_fragment': {'start': start, 'end': min(start + 4000, len(value)),
                                                                       'total_characters': len(value)}}]
            yield dict(record, context=context, value=value[start:start + 4000])
    elif isinstance(value, (dict, list)):
        for child in json_records(value, record['location'], record.get('context') or ()):
            yield from bounded_records(child)
    else:
        yield record


def read_document(path, name):
    data = path.read_bytes()
    document = {'path': name, 'bytes': len(data), 'sha256': sha256(data).hexdigest(), 'records': []}
    encoding = ('utf-32' if data.startswith((codecs.BOM_UTF32_LE, codecs.BOM_UTF32_BE)) else
                'utf-16' if data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)) else 'utf-8-sig')
    try:
        text = data.decode(encoding)
    except UnicodeDecodeError as error:
        document['decoding_note'] = 'UTF decoding unavailable; byte-preserving Latin-1 interpretation: ' + str(error)
        encoding = 'latin-1'
        text = data.decode(encoding)
    document['encoding'] = encoding
    try:
        if path.suffix.lower() == '.json':
            document['records'] = list(json_records(json.loads(text)))
        elif path.suffix.lower() == '.jsonl':
            for number, line in enumerate(text.splitlines(), 1):
                if line.strip():
                    document['records'].extend(dict(record, location=f'line:{number}' + record['location'])
                                               for record in json_records(json.loads(line)))
        elif path.suffix.lower() == '.csv':
            rows = list(csv.reader(io.StringIO(text)))
            if rows:
                document['records'].append({'location': 'row:1', 'node_kind': 'schema', 'value': {'header': rows[0]}})
                for number, row in enumerate(rows[1:], 2):
                    value = dict(zip(rows[0], row)) if len(row) == len(rows[0]) and len(set(rows[0])) == len(rows[0]) else row
                    document['records'].append({'location': f'row:{number}', 'value': value})
        else:
            document['records'] = list(markdown_records(text))
    except (json.JSONDecodeError, csv.Error) as error:
        document['normalization_error'] = str(error)
        document['records'] = list(markdown_records(text))
    document['records'] = [child for record in document['records'] for child in bounded_records(record)]
    return document


def collect_documents(root, index):
    from audit import safe_path

    names = [index['guide'], *index['reports']]
    maintenance = safe_path(root, index['maintenance'])
    if maintenance.is_dir():
        names.extend(str(path.relative_to(root)) for path in maintenance.rglob('*')
                     if path.is_file() and path.suffix.lower() in {'.md', '.csv', '.json', '.jsonl', '.txt', '.sql'})
    documents = []
    for name in sorted(set(names)):
        path = safe_path(root, name)
        if not path.is_file():
            documents.append({'path': name, 'missing': True, 'records': []})
        else:
            documents.append(read_document(path, name))
    return documents


def scalar_fields(value, pointer=''):
    if isinstance(value, dict):
        for key, child in value.items():
            yield pointer + '/$key/' + pointer_part(key), key
            yield from scalar_fields(child, pointer + '/' + pointer_part(key))
    elif isinstance(value, (list, tuple)):
        for position, child in enumerate(value):
            yield from scalar_fields(child, pointer + '/' + str(position))
    else:
        yield pointer, value


def continuation_evidence(documents, previous, current):
    known = previous.keys() | current.keys()
    proposals = []
    unresolved = []
    for document in documents:
        for record in document['records']:
            if record.get('node_kind') in {'array', 'object'}:
                continue
            mentions = {}
            for token in GUID.findall(record['location']):
                mentions.setdefault(identity(token), []).append('$record_key')
            for field, value in scalar_fields({'value': record['value'], 'context': record.get('context')}):
                if not isinstance(value, str):
                    continue
                tokens = [value] if identity(value) in known else GUID.findall(value)
                for token in tokens:
                    mentions.setdefault(identity(token), []).append(field)
            if not mentions:
                continue
            source_ids = mentions.keys() & previous.keys()
            target_ids = mentions.keys() & current.keys()
            if not source_ids and not target_ids:
                continue
            if mentions.keys() <= previous.keys() & current.keys():
                continue
            pairs = [(next(iter(source_ids)), next(iter(target_ids)))] if len(source_ids) == len(target_ids) == 1 else []
            location = {'path': document['path'], 'location': record['location']}
            for source, target in pairs:
                proposals.append({'sourceGUID': source, 'targetGUID': target,
                                  'kind_matches': previous[source]['kind'] == current[target]['kind'],
                                  'source_kind': previous[source]['kind'], 'target_kind': current[target]['kind'],
                                  'source_fields': mentions[source], 'target_fields': mentions[target],
                                  'location': location,
                                  'unambiguous_endpoints': len(source_ids) == len(target_ids) == 1})
            unknown = sorted(mentions.keys() - known)
            if unknown or (not pairs and source_ids and (target_ids or source_ids - current.keys())):
                unresolved.append({'location': location, 'source_ids': sorted(source_ids), 'target_ids': sorted(target_ids), 'unknown_ids': unknown,
                                   'reason': 'No unique verified continuity is implied; interpret the complete source record.'})
    unique = {(row['sourceGUID'], row['targetGUID']) for row in proposals if row['kind_matches']}
    return {'policy': 'Endpoint candidates from every normalized report record; NOT semantic declarations or scores.',
            'proposals': proposals, 'verified_endpoint_pairs': len(unique), 'unresolved_records': unresolved}


def reproduction_mapping(evidence):
    candidates = {}
    for row in evidence['proposals']:
        if row['kind_matches'] and row['unambiguous_endpoints']:
            candidates.setdefault(row['targetGUID'], set()).add(row['sourceGUID'])
    return {target: next(iter(sources)) for target, sources in candidates.items() if len(sources) == 1}


def protect_report_data(value):
    if isinstance(value, (list, tuple)):
        return [protect_report_data(child) for child in value]
    if not isinstance(value, dict):
        return value
    if value.keys() & {'$fields', '$rows', '$constants', '$groups', '$length', '$evidence_ref', '$evidence_object',
                       '$report_object', 'encoding', 'definitions', 'evidence'}:
        return {'$report_object': [[key, protect_report_data(child)] for key, child in value.items()]}
    return {key: protect_report_data(child) for key, child in value.items()}


def write_document_evidence(documents, work):
    from evidence_selection import content_identity

    work.mkdir(parents=True, exist_ok=True)
    records = {}
    manifest = []
    for document in documents:
        manifest.append({key: value for key, value in document.items() if key != 'records'})
        for record in document['records']:
            value = {key: child for key, child in record.items() if key != 'location'}
            value.setdefault('context', None)
            key = sha256(encoded(value).encode()).hexdigest()
            group = records.setdefault(key, dict(value, locations=[]))
            group['locations'].append({'path': document['path'], 'location': record['location']})
    buckets = [[] for unused in range(MAX_DOCUMENT_PARTS)]
    for record in sorted(records.values(), key=content_identity):
        buckets[int(content_identity(record)[:8], 16) % MAX_DOCUMENT_PARTS].append(record)
    parts = [bucket for bucket in buckets if bucket] or [[]]
    paths = []
    for number, part in enumerate(parts):
        path = work / f'documents_{number}.json'
        part = [dict(record, record_id=position) for position, record in enumerate(part)]
        value = {'policy': DOCUMENT_POLICY, 'part': number + 1, 'parts': len(parts),
                 'manifest': manifest if number == 0 else 'documents_0.json', 'records': part}
        path.write_text(encoded(shared_evidence(protect_report_data(value))), encoding='utf-8')
        paths.append(str(path))
    return paths, {'files': len(documents), 'records': sum(len(document['records']) for document in documents),
                   'unique_records': len(records), 'parts': len(parts), 'normalization_complete': True,
                   'judge_selection': 'Bounded condition-specific content selection, not every stored record',
                   'source_bytes': sum(document.get('bytes', 0) for document in documents),
                   'evidence_bytes': sum(Path(path).stat().st_size for path in paths)}
