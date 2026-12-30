import collections
from pathlib import Path
import re
import shlex

import sexpdata

from copper import children, value


def unterminated_token(text):
    quoted = escaped = commented = False
    for character in text:
        if commented:
            commented = character != '\n'
        elif escaped:
            escaped = False
        elif character == '\\':
            escaped = True
        elif character == '"':
            quoted = not quoted
        elif character == ';' and not quoted:
            commented = True
    return quoted or escaped


def inspect_dependencies(project, label, board, settings):
    project = project.resolve()
    folder = project / label
    variables = {**settings.get('text_variables', {}), 'KIPRJMOD': str(folder)}
    counts = collections.Counter()
    issues = []
    issue_count = 0
    parsed = {}
    tables = {}
    visited = set()

    def field(node, tag):
        values = value(node, tag, [])
        return str(values[0]) if values else ''

    def issue(location, reference, reason):
        nonlocal issue_count
        issue_count += 1
        if len(issues) < 40:
            issues.append({'location': location, 'reference': reference, 'reason': reason})

    def local_path(reference, base, location):
        expanded = reference
        for step in range(16):
            updated = re.sub(r'\$\{([^}]+)\}', lambda match: str(variables.get(match[1], match[0])), expanded)
            if updated == expanded:
                break
            expanded = updated
        if '${' in expanded or '://' in expanded or Path(reference).is_absolute():
            issue(location, reference, 'Dependency is not a resolvable project-relative path')
            return None
        path = (base / expanded).resolve()
        if not path.is_relative_to(project):
            issue(location, reference, 'Dependency is outside the delivered projects')
            return None
        return path

    def read(path, tag):
        key = (path, tag)
        if key not in parsed:
            try:
                text = path.read_text(encoding='utf-8-sig')
                if unterminated_token(text):
                    parsed[key] = (None, 'Unterminated native string or escape')
                    return parsed[key]
                root = sexpdata.loads(text)
                tags = tag if isinstance(tag, tuple) else (tag,)
                if not isinstance(root, list) or not root or str(root[0]) not in tags:
                    parsed[key] = (None, f'Expected {tag} file')
                else:
                    parsed[key] = (root, None)
            except FileNotFoundError:
                parsed[key] = (None, 'Referenced file is missing')
            except (UnicodeDecodeError, ValueError, AssertionError, IsADirectoryError,
                    sexpdata.ExpectClosingBracket, sexpdata.ExpectNothing) as error:
                parsed[key] = (None, f'Unreadable native dependency: {error}')
        return parsed[key]

    def library(kind, alias, location, reference):
        if kind not in tables:
            root, error = read(folder / f'{kind}-lib-table', f'{kind}_lib_table')
            entries = collections.defaultdict(list)
            if root:
                for entry in children(root, 'lib'):
                    entries[field(entry, 'name')].append(entry)
            tables[kind] = (entries, error)
        entries, error = tables[kind]
        if error or len(entries[alias]) != 1:
            issue(location, reference, error or f'Library alias {alias!r} is missing or ambiguous in {kind}-lib-table')
            return None
        entry = entries[alias][0]
        uri = field(entry, 'uri')
        if not uri:
            issue(location, reference, 'Library URI is empty')
            return None
        return local_path(str(uri), folder, location)

    def member(kind, reference, location, embedded=()):
        if not reference:
            return
        counts['symbol_references' if kind == 'sym' else 'footprint_references'] += 1
        if ':' not in reference:
            if reference in embedded:
                return
            issue(location, reference, 'Library-qualified identifier or embedded definition is missing')
            return
        alias, name = reference.split(':', 1)
        path = library(kind, alias, location, reference)
        if path is None:
            return
        if kind == 'fp':
            if path.suffix == '.mod':
                try:
                    names = set(re.findall(r'^\$MODULE\s+(.+)$', path.read_text(), re.MULTILINE))
                except FileNotFoundError:
                    names = set()
                except (UnicodeDecodeError, IsADirectoryError) as error:
                    issue(location, reference, f'Unreadable legacy footprint library: {error}')
                    return
                if name not in names:
                    issue(location, reference, 'Footprint is missing from legacy library')
                return
            member_path = path / (name + '.kicad_mod')
            if not member_path.resolve().is_relative_to(project):
                issue(location, reference, 'Footprint member is outside the delivery')
                return
            root, error = read(member_path, ('footprint', 'module'))
            if error:
                issue(location, reference, f'{member_path.relative_to(project)}: {error}')
            return
        if path.suffix == '.lib':
            try:
                lines = path.read_text().splitlines()
            except FileNotFoundError:
                lines = []
            except (UnicodeDecodeError, IsADirectoryError) as error:
                issue(location, reference, f'Unreadable legacy symbol library: {error}')
                return
            names = set()
            for line in lines:
                if line.startswith(('DEF ', 'ALIAS ')):
                    try:
                        fields = shlex.split(line)
                    except ValueError as error:
                        issue(location, reference, f'Invalid legacy symbol declaration: {error}')
                        return
                    names.update(fields[1:2] if fields[0] == 'DEF' else fields[1:])
            if name not in names:
                issue(location, reference, 'Symbol is missing from legacy library')
            return
        root, error = read(path, 'kicad_symbol_lib')
        if error:
            issue(location, reference, f'{path.relative_to(project)}: {error}')
            return
        symbols = {str(symbol[1]): symbol for symbol in children(root, 'symbol') if len(symbol) > 1}
        chain = set()
        while name:
            if name not in symbols or name in chain:
                issue(location, reference, f'Missing or cyclic symbol inheritance: {name}')
                return
            chain.add(name)
            name = field(symbols[name], 'extends')

    def properties(node, location):
        result = {}
        for row in children(node, 'property'):
            if len(row) < 3:
                issue(location, str(row), 'Incomplete property in native dependency')
            else:
                result[str(row[1])] = str(row[2])
        return result

    def sheet(path, ancestors=()):
        location = str(path.relative_to(project))
        if path in ancestors:
            issue(location, location, 'Cyclic schematic sheet hierarchy')
            return
        if path in visited:
            return
        visited.add(path)
        counts['schematic_files'] += 1
        root, error = read(path, 'kicad_sch')
        if error:
            issue(location, location, error)
            return
        embedded = {str(symbol[1]) for symbol in children(value(root, 'lib_symbols', []), 'symbol') if len(symbol) > 1}
        for symbol in children(root, 'symbol'):
            attributes = properties(symbol, location)
            identity = location + ':' + attributes.get('Reference', '?')
            member('sym', field(symbol, 'lib_id'), identity, embedded)
            member('fp', attributes.get('Footprint', ''), identity)
        for child in children(root, 'sheet'):
            reference = properties(child, location).get('Sheetfile', '')
            if not reference:
                issue(location, '', 'Sheetfile property is missing')
                continue
            child_path = local_path(reference, path.parent, location)
            if child_path is not None:
                sheet(child_path, (*ancestors, path))

    sheet(folder / (label + '.kicad_sch'))
    for footprint in children(board, 'footprint'):
        if len(footprint) < 2:
            issue(label + '.kicad_pcb', '', 'Footprint identifier is missing')
            continue
        reference = str(footprint[1])
        attributes = properties(footprint, label + '.kicad_pcb')
        member('fp', reference, label + '.kicad_pcb:' + attributes.get('Reference', '?'), {reference})
    return {'complete': issue_count == 0, 'counts': dict(counts), 'issue_count': issue_count,
            'issues': issues, 'omitted_issue_count': max(0, issue_count - len(issues))}
