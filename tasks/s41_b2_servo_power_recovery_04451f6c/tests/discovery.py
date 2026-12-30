import collections
import csv
import hashlib
import html
import posixpath
import re
from pathlib import Path
from urllib.parse import unquote
from zipfile import BadZipFile, ZipFile


SOURCE_SUFFIXES = {'.py', '.js', '.mjs', '.c', '.cpp', '.h', '.r', '.jl', '.m', '.sh', '.cir', '.sp', '.ckt', '.spice', '.ipynb'}
TEXT_SUFFIXES = {'.txt', '.md', '.json', '.csv', '.tsv', '.log', '.html', '.yaml', '.yml', *SOURCE_SUFFIXES}
TABLE_SUFFIXES = {'.csv', '.tsv', '.xlsx'}
DOCUMENT_SUFFIXES = {'.txt', '.md', '.html', '.pdf'}
DATA_ROLES = {'components', 'connectivity', 'placement'}
DECLARED_ROLES = {
    'components': r'\bbom\b|component|parts list',
    'connectivity': r'connectivity|netlist|pin.level|terminal.level|logical terminal',
    'placement': r'placement|centroid|pick.and.place|origin.*[XY]|rotation',
    'schema': r'schema|column|units',
    'mating_assembly': r'mating|harness|adapter|actuator.lead|interface|wiring|wire.by.wire|continuity|contact.mapping',
    'calculation': r'\b(?:calculations?|models?|equations?|results?|simulations?|inputs?|assumptions?|sweeps?)\b|python\d*|(?:ng)?spice|\bdeck\b',
}
ROLE_WORDS = {
    'report': ('release', 'revision', 'reproduc', 'diagnos', 'first.article', 'hold', 'package', 'comparison'),
    'manufacturing_notes': ('stack', 'copper', 'drill', 'fabricat', 'assembly', 'thickness', 'plated', 'gerber'),
    'schema': ('column', 'units', 'schema', 'encoding', 'delimiter', 'header', 'field', 'meaning'),
    'mating_assembly': ('h4', 'h5', 'mating', 'harness', 'actuator.lead', 'pin.order', 'adapter', 'termination'),
    'calculation': ('equation', 'model', 'revert', 'nominal', 'edge', 'case', 'reproduc', 'assumption'),
    'design_checks': ('netlist', 'drc', 'terminal', 'reconcil', 'discrepanc', 'routing', 'geometry'),
}
ROLE_LIMITS = {'report': 3, 'manufacturing_notes': 3, 'schema': 3, 'mating_assembly': 4,
               'calculation': 8, 'design_checks': 5, 'components': 3, 'connectivity': 4,
               'placement': 3, 'results': 5, 'fabrication': 3, 'images': 4, 'indexed': 6, 'model_values': 6,
               'declared_tables': 16, 'semantic_tables': 6}


def decode(data):
    encoding = 'utf-16' if data.startswith((b'\xff\xfe', b'\xfe\xff')) else 'utf-8-sig'
    return data.decode(encoding, errors='replace')


def table_roles(fields):
    header = ' '.join(re.sub(r'[^a-z0-9]', '', str(field).lower()) for field in fields)
    roles = set()
    if re.search(r'ref|designator|component', header):
        if re.search(r'value|manufacturer|partnumber|partname|\bmpn\b|\bquantity\b', header):
            roles.add('components')
        if re.search(r'pin|pad|terminal|number', header) and re.search(r'net|signal', header):
            roles.add('connectivity')
        if re.search(r'position|placement|rotation|center|xmm|ymm|\bx\b|\by\b', header):
            roles.add('placement')
    if re.search(r'mating|boardconnector|boardterminal|referencetermination|actuatorlead', header):
        roles.add('mating_assembly')
    return roles


def table_content_roles(fields, rows):
    roles = table_roles(fields)
    endpoints = set()
    for row in rows:
        columns = {index for index, value in enumerate(row)
                   if re.fullmatch(r'[A-Za-z][A-Za-z0-9_-]*[.:]\d+[A-Za-z]?', str(value).strip())}
        if len(columns) >= 2:
            endpoints.update(columns)
    if len(endpoints) >= 2:
        roles.add('mating_assembly')
    return roles


def declaration_identity(context):
    context = re.sub(r'[`\[\]|*_]', ' ', context.lower())
    artifact = r'(?:archives?|projects?|designs?|gerbers?|files?|data|tables?|cop(?:y|ies)|exports?)\b'
    modifiers = r'(?:\s+(?:native|comparison|manufacturing|fabrication|assembly|component|schematic|pcb)){0,4}'
    identities = {
        'comparison': rf'(?:(?:issued|original|predecessor|baseline)(?:[- ]design)?{modifiers}\s+{artifact}|(?:issued|original|baseline)\s+comparison\b|comparison\s+{artifact})',
        'released': rf'(?:(?:released|revised|current|production){modifiers}\s+{artifact}|client.generated[^;.!?@]{{0,120}}manufacturing\s+data)',
    }
    connector = r'\s*(?:(?:is|are|contains|provides|holds|an?|the|unmodified|unchanged|preserved|usable|copy of|:|[-–—])\s*){0,7}'
    roles = set()
    for role, description in identities.items():
        patterns = [rf'@file@{connector}{description}',
                    rf'{description}\s*(?:(?:is|are|at|in|:|[-–—])\s*){{0,3}}@file@']
        if role == 'released':
            patterns.append(r'\b(?:fabricate|manufacture|use)(?:\s+(?:only|the|released|archive.linked|files|data|in|from)){0,8}\s+@file@')
        for pattern in patterns:
            for match in re.finditer(pattern, context):
                prefix = re.split(r'[;.!?]', context[:match.start()])[-1]
                if role == 'comparison' and re.search(r'\b(?:retain\w*|reuse\w*)\b', prefix):
                    continue
                if not re.search(r'\b(?:not|never|no|neither|nor|without|avoid|except|rather than|instead of)\b', prefix):
                    roles.add(role)
    return sorted(roles)


def reference_passages(text):
    pending = []
    start = 1
    for number, line in enumerate(text.splitlines(), 1):
        if not line.strip() or line.lstrip().startswith('|') or re.match(r'^\s*[0-9a-fA-F]{32,128}\s+', line):
            if pending:
                yield start, '\n'.join(pending)
                pending = []
            if line.strip():
                yield number, line
        else:
            if not pending:
                start = number
            pending.append(line)
    if pending:
        yield start, '\n'.join(pending)


def binding_density(text):
    bindings = re.findall(r'(?m)^[ \t]*(?:[-*][ \t]*)?[\w\'"`][^:;=\n]{0,100}[:=][^\n]*\d', text)
    return len(bindings) / max(1, len(text.splitlines()))


def index_references(text, document, paths):
    aliases = collections.defaultdict(set)
    parent = posixpath.dirname(document) or '.'
    basenames = collections.defaultdict(set)
    for label in paths:
        relative = posixpath.relpath(label, parent) + ('/' if label.endswith('/') else '')
        for name in (label, relative, '/home/user/output/' + label):
            aliases[name].add(label)
            if not name.startswith('/'):
                aliases['./' + name].add(label)
        if not label.endswith('/'):
            basenames[posixpath.basename(label)].add(label)
    for name, labels in basenames.items():
        if len(labels) == 1:
            aliases[name].update(labels)
    table_mentions = re.findall(r'`([^`\n]+\.(?:csv|tsv|xlsx))`|(?<![\w/])([\w./-]+\.(?:csv|tsv|xlsx))\b', text, re.I)
    for quoted, bare in table_mentions:
        name = unquote(quoted or bare).replace('\\_', '_')
        if name in aliases or posixpath.basename(name) in basenames:
            continue
        label = posixpath.normpath(posixpath.join(parent, name))
        if name.startswith('/home/user/output/'):
            label = name[len('/home/user/output/'):]
        if not label.startswith(('../', '/')):
            aliases[name].add(label)
    if not aliases:
        return []
    pattern = re.compile(r'(?<![\w./-])(?:' + '|'.join(re.escape(name) for name in sorted(aliases, key=lambda name: (-len(name), name)))
                         + r''')(?=$|[\s`|<>()[\]{},;:.!?'\"])''')
    found = []
    headings = []
    contexts = {}
    for number, line in enumerate(text.splitlines(), 1):
        heading = re.match(r'^\s*(#{1,6})\s+(.+)', line)
        if heading:
            depth = len(heading[1])
            headings = [(level, title) for level, title in headings if level < depth]
            headings.append((depth, heading[2]))
        contexts[number] = ' '.join(title for level, title in headings)
    for number, line in reference_passages(text):
        line = html.unescape(unquote(line)).replace('\\_', '_')
        for match in pattern.finditer(line):
            boundaries = list(re.finditer(r'(?<=[.!?])\s+', line))
            start = max((boundary.end() for boundary in boundaries if boundary.end() <= match.start()), default=0)
            end = min((boundary.start() for boundary in boundaries if boundary.start() >= match.end()), default=len(line))
            context = line[start:match.start()] + '@FILE@' + line[match.end():end]
            description = contexts.get(number, '') + '\n' + pattern.sub('@FILE@', line[start:end])
            declared = [role for role, words in DECLARED_ROLES.items() if re.search(words, description, re.I)]
            for label in sorted(aliases[match[0]]):
                found.append((label, number + line[:match.start()].count('\n'), line[start:min(len(line), end + 500)], declaration_identity(context), declared))
    return found


def fabrication_format(sample):
    text = sample.lstrip('\ufeff \t\r\n')
    if re.match(r'(?:;[^\r\n]*(?:\r\n?|\n)\s*)*M48[ \t]*(?:\r\n?|\n|$)', text):
        return 'drill'
    records = re.compile(r'\s*(?:G0?4[^*]*\*|%[A-Z]{2}[^%]*\*%|G(?:70|71|74|75|90|91)\*)\s*')
    position = 0
    while matched := records.match(text, position):
        record = matched.group().strip()
        if re.fullmatch(r'%(?:FS[LTDAI]*X\d+Y\d+|MO(?:MM|IN))\*%', record):
            return 'gerber'
        position = matched.end()
    return None


def fabrication_bucket(sample, label):
    lower = sample.lower()
    layer = ' '.join(re.findall(r'(?:g04\s+layer:|;layer:|%tf\.?filefunction,)([^\n*]+)', lower))
    if fabrication_format(sample) == 'drill':
        return 'drill_nonplated' if re.search('non.plated|npth', lower) else 'drill_plated'
    if 'outline' in layer or 'profile' in layer:
        return 'outline'
    for category in ('paste', 'silk', 'mask', 'legend'):
        if category in layer:
            extension = Path(label).suffix.lower()
            side = 'bottom' if 'bot' in layer else 'top' if 'top' in layer else None
            if side is None:
                side = 'bottom' if extension in ('.gbs', '.gbo', '.gbp') else 'top' if extension in ('.gts', '.gto', '.gtp') else 'unknown'
            return ('silk' if category == 'legend' else category) + '_' + side
    matched = re.search(r'inner(?:layer|copper)?\s*(\d+)', layer)
    if matched and int(matched[1]) <= 32:
        return 'inner_' + matched[1]
    if 'copper' in layer:
        if 'top' in layer:
            return 'top'
        if 'bot' in layer:
            return 'bottom'
        matched = re.search(r'\bl(\d+)\b', layer)
        if matched and int(matched[1]) <= 34:
            return 'copper_' + matched[1]
    extension = Path(label).suffix.lower()
    known = {'.gtl': 'top', '.gbl': 'bottom', '.gko': 'outline', '.gm1': 'outline', '.gts': 'mask_top', '.gbs': 'mask_bottom',
             '.gto': 'silk_top', '.gbo': 'silk_bottom', '.gtp': 'paste_top', '.gbp': 'paste_bottom'}
    if extension in known:
        return known[extension]
    matched = re.fullmatch(r'\.g(\d+)', extension)
    return 'inner_' + matched[1] if matched and int(matched[1]) <= 32 else 'unassigned'


def needs_visual_review(text):
    # Page numbers, watermarks or titles alone do not make a scan searchable.
    return len(''.join(text.split())) < 80


def discover_files(root):
    entries = []
    documents = {}
    for path in sorted(root.rglob('*')) if root.exists() else []:
        if not path.is_file():
            continue
        label = str(path.relative_to(root))
        suffix = path.suffix.lower()
        with path.open('rb') as stream:
            sample_bytes = stream.read(32768)
        text = decode(sample_bytes)
        lower = text.lower()
        entry = {'path': label, 'bytes': path.stat().st_size, 'scores': {}, 'sample': text,
                 'sample_digest': hashlib.sha256(sample_bytes).hexdigest()}
        scores = entry['scores']
        if suffix == '.pdf':
            import fitz
            try:
                with fitz.open(path) as document:
                    pages = [page.get_text() for page in document]
                    text = '\n'.join(pages)
                    if any(needs_visual_review(page) for page in pages):
                        scores['report'] = 1
                lower = text.lower()
                entry['sample'] = text[:32768]
            except fitz.FileDataError:
                scores['report'] = 1
        elif suffix in DOCUMENT_SUFFIXES:
            text = decode(path.read_bytes())
            lower = text.lower()
        if suffix in DOCUMENT_SUFFIXES:
            documents[label] = text
        if suffix in TEXT_SUFFIXES or suffix == '.pdf':
            for role, words in ROLE_WORDS.items():
                if role == 'report' and suffix not in ('.txt', '.md', '.pdf', '.html'):
                    continue
                score = sum(bool(re.search(word, lower)) for word in words)
                if score >= 3:
                    scores[role] = score
            if suffix in ('.csv', '.tsv'):
                header = lower.splitlines()[0] if lower.splitlines() else ''
                delimiter = '\t' if suffix == '.tsv' or header.count('\t') > header.count(',') else ','
                rows = list(csv.reader(text.splitlines(), delimiter=delimiter))
                entry['data_roles'] = sorted(table_content_roles(rows[0] if rows else [], rows[1:65]))
                for role in entry['data_roles']:
                    scores[role] = 10
                scores['results'] = 3 + sum(word in header for word in ('case', 'variant', 'scenario', 'nominal', 'vin', 'load', 'result'))
            if suffix in SOURCE_SUFFIXES:
                scores['calculation'] = scores.get('calculation', 0) + 3
        elif suffix == '.xlsx':
            import openpyxl
            from xml.etree.ElementTree import ParseError
            try:
                workbook = openpyxl.load_workbook(path, read_only=True, data_only=True)
                headers = []
                roles = set()
                for sheet in workbook.worksheets:
                    rows = sheet.iter_rows(values_only=True)
                    fields = next(rows, ())
                    headers.append(' '.join(str(value) for value in fields))
                    from itertools import islice
                    roles.update(table_content_roles(fields, list(islice(rows, 64))))
                workbook.close()
                entry['sample'] = '\n'.join(headers)
                entry['data_roles'] = sorted(roles)
                for role in entry['data_roles']:
                    scores[role] = 10
                scores['results'] = 6
            except (BadZipFile, openpyxl.utils.exceptions.InvalidFileException, ParseError):
                scores['results'] = 1
        elif suffix in ('.png', '.jpg', '.jpeg', '.webp'):
            scores['images'] = 1
        if suffix == '.zip':
            try:
                with ZipFile(path) as archive:
                    matches = 0
                    for member in archive.infolist():
                        if member.is_dir():
                            continue
                        with archive.open(member) as stream:
                            sample = decode(stream.read(4096))
                        if fabrication_format(sample):
                            matches += 1
                            scores['fabrication:' + fabrication_bucket(sample, member.filename)] = 10
                if matches:
                    scores['fabrication'] = min(24, matches)
            except BadZipFile:
                scores['fabrication'] = 1
        elif fabrication_format(text):
            scores['fabrication:' + fabrication_bucket(text, label)] = 10
            entry['loose_fabrication'] = True
        entry['content_scores'] = dict(scores)
        entries.append(entry)
    directories = set()
    referenced = set()
    identities = collections.defaultdict(list)
    declared_roles = collections.defaultdict(set)
    index_locations = collections.defaultdict(list)
    labels = {entry['path'] for entry in entries}
    folders = {str(parent) + '/' for label in labels for parent in Path(label).parents if str(parent) != '.'}
    reference_counts = {}
    for document, text in documents.items():
        references = index_references(text, document, labels | folders)
        reference_counts[document] = len({label for label, number, line, roles, declared in references})
        for cleaned, number, line, roles, declared in references:
            if cleaned.endswith('/'):
                directories.add(cleaned)
            else:
                referenced.add(cleaned)
                declared_roles[cleaned].update(declared)
                if len(index_locations[cleaned]) < 8:
                    index_locations[cleaned].append({'document': document, 'line': number, 'context': line[:1000]})
            for role in roles:
                identities[cleaned].append({'role': role, 'document': document, 'line': number, 'context': line[:1000]})
    for entry in entries:
        if 'report' in entry['scores']:
            entry['scores']['report'] += min(20, reference_counts.get(entry['path'], 0))
        entry['declared_roles'] = sorted(declared_roles[entry['path']])
        entry['index_locations'] = index_locations[entry['path']]
        for role in declared_roles[entry['path']]:
            entry['scores'][role] = max(entry['scores'].get(role, 0), 20)
        if Path(entry['path']).suffix.lower() in TABLE_SUFFIXES:
            if entry['path'] in referenced:
                entry['scores']['declared_tables'] = 10 + bool(declared_roles[entry['path']])
            if not entry.get('data_roles'):
                entry['scores']['semantic_tables'] = 10 if entry['path'] in referenced else 1
        if 'calculation' in declared_roles[entry['path']]:
            density = binding_density(entry['sample'])
            if density:
                entry['scores']['model_values'] = round(1000 * density)
        if entry['path'] in referenced or any(entry['path'].startswith(folder) for folder in directories):
            entry['indexed'] = True
            suffix = Path(entry['path']).suffix.lower()
            if (suffix not in TEXT_SUFFIXES | {'.pdf', '.zip', '.xlsx', '.epro2'}
                    and not entry.get('loose_fabrication') and '\x00' not in entry['sample']
                    and '\ufffd' not in entry['sample'][:-1]):
                # A review can cite a plain-text model with an arbitrary suffix.
                entry['scores'].setdefault('calculation', 3)
            if entry['path'] in referenced and Path(entry['path']).suffix.lower() in DOCUMENT_SUFFIXES:
                entry['scores']['indexed'] = 1
            if entry['scores']:
                for role in entry['scores']:
                    entry['scores'][role] += 4
        else:
            entry['indexed'] = False
        applicable = [(name, declarations) for name, declarations in identities.items()
                      if entry['path'] == name or (name.endswith('/') and entry['path'].startswith(name))]
        specificity = max((len(name) for name, declarations in applicable), default=0)
        declarations = [declaration for name, values in applicable if len(name) == specificity for declaration in values]
        roles = {declaration['role'] for declaration in declarations}
        entry['comparison_declared'] = 'comparison' in roles and 'released' not in roles
        entry['identity_resolution'] = {'role': 'released' if 'released' in roles else 'comparison' if 'comparison' in roles else 'unspecified',
                                        'conflict': len(roles) > 1, 'declarations': declarations[:8],
                                        'policy': 'Most specific affirmative file identity; release wins a same-file conflict and is inspected.'}
    selected = set()
    role_selection = {}
    limits = {**ROLE_LIMITS, **{role: (48 if role.endswith(':unassigned') else 2) for entry in entries for role in entry['scores'] if role.startswith('fabrication:')}}
    limits['mating_tables'] = ROLE_LIMITS['mating_assembly']
    for role, count in limits.items():
        score_role = 'mating_assembly' if role == 'mating_tables' else role
        candidates = [entry for entry in entries if score_role in entry['scores']
                      and (role not in DATA_ROLES | {'mating_tables'} or Path(entry['path']).suffix.lower() in TABLE_SUFFIXES)
                      and (role not in DATA_ROLES or not entry.get('data_roles') or role in entry['data_roles'] or role in entry['declared_roles'])
                      and (role != 'mating_assembly' or Path(entry['path']).suffix.lower() in DOCUMENT_SUFFIXES)]
        for entry in candidates:
            if 'content_digest' not in entry:
                with (root / entry['path']).open('rb') as stream:
                    entry['content_digest'] = hashlib.file_digest(stream, 'sha256').hexdigest()
        ranked = sorted(candidates, key=lambda entry: (entry['comparison_declared'] if role in DATA_ROLES | {'mating_tables'} else False,
                                                       -entry['scores'][score_role], score_role not in entry.get('data_roles', []),
                                                       -entry['content_scores'].get(score_role, 0), entry['content_digest'], entry['path']))
        unique = []
        seen = set()
        for entry in ranked:
            signature = entry['content_digest']
            if signature in seen:
                continue
            seen.add(signature)
            unique.append(entry)
        chosen = unique[:count]
        selected.update(entry['path'] for entry in chosen)
        role_selection[role] = {'selected': [entry['path'] for entry in chosen], 'candidates': len(candidates),
                                'distinct_candidates': len(unique), 'omitted': max(0, len(unique) - len(chosen)),
                                'selection_kind': 'data tables only' if role in DATA_ROLES | {'mating_tables'} else 'supporting evidence'}
    role_selection['declared_tables']['declarations'] = [
        {'path': label, 'exists': label in labels, 'roles': sorted(declared_roles[label]),
         'locations': index_locations[label]}
        for label in sorted(referenced) if Path(label).suffix.lower() in TABLE_SUFFIXES]
    return entries, sorted(selected), role_selection
