import os
import posixpath
import re
import stat
import unicodedata
import zipfile
import zlib
from lzma import LZMAError
from decimal import Decimal, InvalidOperation
from pathlib import Path
from xml.etree import ElementTree


MAIN = 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'
STRICT_MAIN = 'http://purl.oclc.org/ooxml/spreadsheetml/main'
REL = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships'
STRICT_REL = 'http://purl.oclc.org/ooxml/officeDocument/relationships'
PACKAGE_REL = 'http://schemas.openxmlformats.org/package/2006/relationships'
CONTENT_TYPES = 'http://schemas.openxmlformats.org/package/2006/content-types'
WORKBOOK_TYPE = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml'


class InvalidWorkbook(ValueError):
    pass


def local_name(tag):
    return tag.rsplit('}', 1)[-1]


def normalize(value):
    return ''.join(character for character in unicodedata.normalize('NFKD', value).casefold()
                   if character.isalnum())


def name_forms(value):
    return {normalize(value), normalize(value.replace('&', ' and ').replace('+', ' and '))}


def loop_signature(value):
    words = re.findall(r'[a-z0-9]+', unicodedata.normalize('NFKD', value).casefold()
                       .replace('&', ' and ').replace('+', ' and ').replace('/', ' and '))
    text = ' '.join(words)
    single = re.fullmatch(r'(inside|outside) (?:loop|loops|looping)', text)
    if single:
        return (single[1],)
    if words.count('alternating') > 1:
        return None
    text = ' '.join(word for word in words if word != 'alternating')
    combined = re.fullmatch(
        r'(inside|outside)(?: (?:loop|loops|looping))? (?:and )?'
        r'(inside|outside) (?:loop|loops|looping)', text,
    )
    if combined and combined[1] != combined[2]:
        return tuple(sorted((combined[1], combined[2])))
    return None


def name_matches(value, expected_row):
    names = [expected_row['trick_name']] + expected_row['accepted_names']
    if ' to ' in expected_row['trick_name'].casefold():
        if name_forms(value.replace('+', ' to ')) & set().union(
                *(name_forms(name.replace('+', ' to ')) for name in names)):
            return True
        sides = re.split(r'\bto\b|\+', value, flags=re.IGNORECASE)
        reference_sides = [re.split(r'\bto\b|\+', name, flags=re.IGNORECASE) for name in names]
        if len(sides) != 2 or any(len(pair) != 2 for pair in reference_sides):
            return False
        return all(name_forms(side) & set().union(*(name_forms(pair[index]) for pair in reference_sides))
                   for index, side in enumerate(sides))
    if name_forms(value) & set().union(*(name_forms(name) for name in names)):
        return True
    signature = loop_signature(value)
    return signature is not None and signature in {loop_signature(name) for name in names}


def is_true(value):
    return str(value).lower() in ('1', 'true')


def is_zero(value):
    if value is None:
        return False
    try:
        return Decimal(value) == 0
    except InvalidOperation:
        return False


def resolve_part(source, target):
    if not target:
        raise InvalidWorkbook('Missing relationship target.')
    result = posixpath.normpath(target.lstrip('/') if target.startswith('/')
                               else posixpath.join(posixpath.dirname(source), target))
    if result.startswith('../') or result == '..':
        raise InvalidWorkbook('Invalid relationship target.')
    return result


def xml_events(archive, part):
    try:
        info = archive.getinfo(part)
    except KeyError as error:
        raise InvalidWorkbook(f'Missing workbook part: {part}') from error
    if info.flag_bits & (1 | 32 | 64):
        raise InvalidWorkbook('Encrypted or patched workbook parts are not readable XLSX.')
    if info.compress_type not in {zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED,
                                  zipfile.ZIP_BZIP2, zipfile.ZIP_LZMA}:
        raise InvalidWorkbook('Invalid workbook ZIP compression method.')
    with archive.open(info) as stream:
        try:
            yield from ElementTree.iterparse(stream, events=('start', 'end'))
        except (EOFError, zlib.error, LZMAError) as error:
            raise InvalidWorkbook('Corrupt compressed workbook part.') from error


def xml_root(archive, part):
    root = None
    for event, element in xml_events(archive, part):
        if root is None:
            root = element
    return root


def string_value(element, namespace):
    return ''.join(child.text or '' for child in element.findall(f'{namespace}t') +
                   element.findall(f'{namespace}r/{namespace}t'))


def output_errors(path):
    errors = set()
    if path.name != 'trick_log.xlsx':
        errors.add('Incorrect output filename.')
    try:
        mode = path.lstat().st_mode
    except (FileNotFoundError, NotADirectoryError):
        errors.add('Output workbook is missing.')
        return errors, False
    if not stat.S_ISREG(mode):
        errors.add('Output workbook is not a regular file.')
        return errors, False
    for directory, directories, files in os.walk(path.parent, onerror=raise_scan_error):
        if any(not stat.S_ISDIR((Path(directory) / child).lstat().st_mode) for child in directories):
            errors.add('Output contains a non-regular artifact.')
            break
        if any(Path(directory) / filename != path for filename in files):
            errors.add('Output directory must contain exactly the requested file.')
            break
    return errors, True


def raise_scan_error(error):
    raise error


def read_relationships(archive, source):
    part = posixpath.join(posixpath.dirname(source), '_rels', posixpath.basename(source) + '.rels')
    root = xml_root(archive, part)
    if root.tag != '{' + PACKAGE_REL + '}Relationships':
        raise InvalidWorkbook('Invalid relationships part.')
    relationships = {}
    for relation in root:
        identifier = relation.get('Id')
        if (relation.tag != '{' + PACKAGE_REL + '}Relationship' or not identifier
                or identifier in relationships or not relation.get('Type') or not relation.get('Target')
                or relation.get('TargetMode', 'Internal').lower() not in {'internal', 'external'}):
            raise InvalidWorkbook('Invalid or duplicate relationship.')
        relationships[identifier] = relation
    return relationships


def relation_is(relation, kind):
    return relation.get('Type') in {REL + '/' + kind, STRICT_REL + '/' + kind}


def internal_target(source, relation):
    if relation.get('TargetMode', 'Internal').lower() != 'internal':
        raise InvalidWorkbook('Workbook parts must use internal relationships.')
    return resolve_part(source, relation.get('Target'))


def package_parts(archive, errors):
    names = archive.namelist()
    if len(names) != len(set(names)):
        raise InvalidWorkbook('Duplicate archive entries.')
    for name in names:
        if name.endswith('.rels'):
            for relation in xml_root(archive, name):
                if relation.get('TargetMode', '').lower() == 'external':
                    errors.add('External links are not allowed.')
                if relation.get('Type', '').rsplit('/', 1)[-1].lower() in {
                    'hyperlink', 'oleobject', 'image', 'chart', 'drawing', 'vmlDrawing'.lower(),
                    'comments', 'threadedcomment', 'control', 'vbaproject', 'package',
                }:
                    errors.add('Comments, hyperlinks or embedded objects are not allowed.')
    types = xml_root(archive, '[Content_Types].xml')
    if types.tag != '{' + CONTENT_TYPES + '}Types':
        raise InvalidWorkbook('Invalid content types part.')
    defaults = {}
    overrides = {}
    for entry in types:
        content_type = entry.get('ContentType', '').lower()
        if any(token in content_type for token in ('macroenabled', 'vbaproject', 'oleobject',
                                                   'drawing', 'comments', 'external', 'activex',
                                                   'connections', 'querytable')):
            errors.add('Prohibited workbook content type.')
        if entry.tag == '{' + CONTENT_TYPES + '}Override':
            part = entry.get('PartName', '').lstrip('/')
            if not part or part in overrides:
                raise InvalidWorkbook('Invalid or duplicate content type override.')
            overrides[part] = content_type
        elif entry.tag == '{' + CONTENT_TYPES + '}Default':
            extension = entry.get('Extension', '').lower()
            if not extension or extension in defaults:
                raise InvalidWorkbook('Invalid or duplicate content type default.')
            defaults[extension] = content_type
    content_types = {part: overrides.get(part, defaults.get(posixpath.splitext(part)[1][1:].lower(), ''))
                     for part in set(names) | set(overrides) if part != '[Content_Types].xml'}
    worksheet_parts = {part for part, content_type in content_types.items()
                       if content_type.endswith('.worksheet+xml')}
    office_documents = [relation for relation in read_relationships(archive, '').values()
                        if relation_is(relation, 'officeDocument')]
    if len(office_documents) != 1:
        raise InvalidWorkbook('Exactly one officeDocument relationship is required.')
    main_part = internal_target('', office_documents[0])
    if content_types.get(main_part) != WORKBOOK_TYPE:
        raise InvalidWorkbook('Main part must have the XLSX workbook content type.')
    return worksheet_parts, main_part


def worksheet_part(archive, main_part, reference, errors):
    book = xml_root(archive, main_part)
    namespace_uri = book.tag.removesuffix('workbook').strip('{}')
    if namespace_uri not in (MAIN, STRICT_MAIN):
        raise InvalidWorkbook('Invalid spreadsheet namespace.')
    namespace = '{' + namespace_uri + '}'
    sheets = book.findall(f'{namespace}sheets/{namespace}sheet')
    if len(sheets) != 1:
        errors.add('Exactly one worksheet is required.')
    if not sheets:
        raise InvalidWorkbook('No worksheet found.')
    if book.findall(f'{namespace}definedNames/{namespace}definedName'):
        errors.add('Defined names are not allowed.')
    if book.find(f'{namespace}externalReferences') is not None:
        errors.add('External links are not allowed.')
    sheet = sheets[0]
    if sheet.get('name') != reference['sheet_name'] or sheet.get('state', 'visible') != 'visible':
        errors.add('Worksheet must be visible and named tricks.')
    relation_map = read_relationships(archive, main_part)
    identifier = sheet.get('{' + REL + '}id', sheet.get('{' + STRICT_REL + '}id'))
    if identifier not in relation_map:
        raise InvalidWorkbook('Worksheet relationship is missing.')
    relation = relation_map[identifier]
    if not relation_is(relation, 'worksheet'):
        raise InvalidWorkbook('Sheet is not a worksheet.')
    target = internal_target(main_part, relation)
    strings = [internal_target(main_part, relation) for relation in relation_map.values()
               if relation_is(relation, 'sharedStrings')]
    if len(strings) > 1:
        raise InvalidWorkbook('Duplicate shared-string tables.')
    return target, strings[0] if strings else None, namespace


def read_cells(archive, part, namespace, allowed, errors):
    cells = {}
    stack = []
    row_number = 0
    seen_rows = set()
    parents = {'c': 'row', 'row': 'sheetData', 'col': 'cols'}
    for event, element in xml_events(archive, part):
        tag = local_name(element.tag)
        if event == 'start':
            stack.append(element)
            if tag in parents and (len(stack) < 2 or local_name(stack[-2].tag) != parents[tag]):
                raise InvalidWorkbook('Invalid worksheet element nesting.')
            if tag == 'row':
                # XLSX allows implicit cell addresses. Empty cells still advance the column.
                row_id = element.get('r')
                if row_id is not None and not re.fullmatch(r'[1-9][0-9]{0,6}', row_id):
                    raise InvalidWorkbook('Invalid row index.')
                row_number = int(row_id) if row_id is not None else row_number + 1
                if row_number > 1048576 or row_number in seen_rows:
                    raise InvalidWorkbook('Invalid or duplicate row index.')
                seen_rows.add(row_number)
                column = 0
                seen_columns = set()
            if tag == 'sheetFormatPr' and is_true(element.get('zeroHeight', '0')):
                errors.add('Hidden rows are not allowed.')
            if tag == 'row' and (is_true(element.get('hidden', '0')) or is_zero(element.get('ht'))):
                errors.add('Hidden rows are not allowed.')
            if tag == 'col' and (is_true(element.get('hidden', '0')) or is_zero(element.get('width'))):
                errors.add('Hidden columns are not allowed.')
            if tag in {'mergeCell', 'hyperlink', 'drawing', 'legacyDrawing', 'oleObject', 'control', 'picture'}:
                errors.add('Merged cells, hyperlinks or embedded objects are not allowed.')
            if tag == 'f':
                errors.add('Formulas are not allowed.')
            continue
        if tag == 'c':
            address = element.get('r')
            if address is None:
                column += 1
                index, letters = column, ''
                while index:
                    index, digit = divmod(index - 1, 26)
                    letters = chr(65 + digit) + letters
                address = letters + str(row_number)
            else:
                match = re.fullmatch(r'([A-Z]{1,3})([1-9][0-9]{0,6})', address)
                if not match:
                    raise InvalidWorkbook('Invalid cell address.')
                if int(match[2]) != row_number:
                    raise InvalidWorkbook('Cell and row coordinates disagree.')
                column = 0
                for letter in match[1]:
                    column = 26 * column + ord(letter) - 64
            if column > 16384 or column in seen_columns:
                raise InvalidWorkbook('Invalid or duplicate cell address.')
            seen_columns.add(column)
            kind = element.get('t', 'n')
            value_node = element.find(namespace + 'v')
            value = value_node.text if value_node is not None else None
            if kind == 'inlineStr':
                inline = element.find(namespace + 'is')
                value = string_value(inline, namespace) if inline is not None else ''
                kind = 'text'
            elif kind == 's':
                if value is None:
                    raise InvalidWorkbook('Missing shared-string index.')
                try:
                    value = int(value)
                except ValueError as error:
                    raise InvalidWorkbook('Invalid shared-string index.') from error
                if value < 0:
                    raise InvalidWorkbook('Negative shared-string index.')
                kind = 'shared'
            elif kind == 'str':
                kind = 'text'
            elif kind == 'n' and value is not None:
                try:
                    value = Decimal(value)
                except InvalidOperation as error:
                    raise InvalidWorkbook('Invalid numeric cell value.') from error
                kind = 'number'
            if value is not None:
                if address in allowed or kind == 'shared':
                    cells[address] = (kind, value)
                elif value != '':
                    errors.add('Extra populated cells are not allowed.')
            element.clear()
            stack[-2].remove(element)
        elif tag in {'row', 'col'}:
            element.clear()
            stack[-2].remove(element)
        stack.pop()
    return cells


def resolve_strings(archive, part, namespace, cells, allowed, errors):
    indices = {value for kind, value in cells.values() if kind == 'shared'}
    if not indices:
        return
    if part is None:
        raise InvalidWorkbook('Shared-string table is missing.')
    resolved = {}
    root = None
    index = 0
    depth = 0
    for event, element in xml_events(archive, part):
        if event == 'start':
            depth += 1
        if root is None:
            root = element
        if event == 'end' and local_name(element.tag) == 'si':
            if depth != 2:
                raise InvalidWorkbook('Invalid shared-string table nesting.')
            if index in indices:
                resolved[index] = string_value(element, namespace)
            index += 1
            element.clear()
            root.remove(element)
        if event == 'end':
            depth -= 1
    for address, (kind, value) in list(cells.items()):
        if kind == 'shared':
            if value not in resolved:
                raise InvalidWorkbook('Shared-string index out of range.')
            cells[address] = ('text', resolved[value])
            if address not in allowed and resolved[value] != '':
                errors.add('Extra populated cells are not allowed.')


def evaluate(path, reference):
    path = Path(path).absolute()
    expected = reference['expected_rows']
    allowed = {f'{column}{row}' for column in ('A', 'B') for row in range(1, len(expected) + 2)}
    errors, readable = output_errors(path)
    cells = {}
    if not readable:
        return evaluation_result(cells, errors, expected)
    try:
        with zipfile.ZipFile(path) as archive:
            worksheet_parts, main_part = package_parts(archive, errors)
            target, strings, namespace = worksheet_part(archive, main_part, reference, errors)
            if worksheet_parts != {target}:
                errors.add('Exactly one worksheet part is required.')
            cells = read_cells(archive, target, namespace, allowed, errors)
            resolve_strings(archive, strings, namespace, cells, allowed, errors)
            for column, header in zip(('A', 'B'), reference['headers']):
                if cells.get(column + '1') != ('text', header):
                    errors.add('Headers must match exactly in A1:B1.')
            if any(address not in cells or cells[address][1] in ('', None)
                   or (cells[address][0] == 'text' and not cells[address][1].strip())
                   for address in allowed):
                errors.add('Missing or blank required cells.')
    except (InvalidWorkbook, zipfile.BadZipFile, ElementTree.ParseError) as error:
        errors.add('Invalid workbook: ' + str(error)[:300])
    return evaluation_result(cells, errors, expected)


def evaluation_result(cells, errors, expected):
    matched = 0
    incorrect = []
    clips = []
    for row_number, expected_row in enumerate(expected, 2):
        id_cell = cells.get(f'A{row_number}')
        name_cell = cells.get(f'B{row_number}')
        id_ok = (id_cell is not None and id_cell[0] == 'number' and id_cell[1].is_finite()
                 and id_cell[1] == Decimal(expected_row['clip_id']))
        name_ok = (name_cell is not None and name_cell[0] == 'text' and isinstance(name_cell[1], str)
                   and name_matches(name_cell[1], expected_row))
        matched += int(id_ok) + int(name_ok)
        if id_cell is not None and id_cell[0] != 'number':
            errors.add(f'A{row_number} must be numeric.')
        if name_cell is not None and name_cell[0] != 'text':
            errors.add(f'B{row_number} must be text.')
        if not id_ok:
            errors.add('IDs must be numeric 1 through 17 in ascending order.')
            incorrect.append({'cell': f'A{row_number}', 'field': 'clip_id'})
        if not name_ok:
            incorrect.append({'cell': f'B{row_number}', 'field': 'trick_name'})
        clips.append({'clip_id': expected_row['clip_id'], 'id_correct': id_ok, 'name_correct': name_ok})
    for clip in clips:
        clip['credited'] = not errors and clip['name_correct']
    return {'passed': not errors and matched == 2 * len(expected),
            'structure_valid': not errors, 'clips': clips,
            'field_accuracy_percent': round(100 * matched / (2 * len(expected)), 6),
            'matched_fields': matched, 'total_fields': 2 * len(expected),
            'structural_errors': sorted(errors), 'incorrect_fields': incorrect}
