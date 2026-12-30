import re
import unicodedata
import zipfile

from openpyxl import load_workbook


HEADER_ALIASES = {
    'designator': ('Designator', 'Designators', 'Indicator', 'Reference', 'References', 'Ref', 'RefDes',
                   'Reference Designator', 'Reference Designators', '位号', '标识符', '器件编号'),
    'quantity': ('Quantity', 'Qty', 'Count', '数量', '用量'),
    'x': ('X', 'Mid X', 'Center X', 'Pos X', 'X (mm)', 'Mid X (mm)', 'X坐标', '坐标X'),
    'y': ('Y', 'Mid Y', 'Center Y', 'Pos Y', 'Y (mm)', 'Mid Y (mm)', 'Y坐标', '坐标Y'),
    'rotation': ('Rotation', 'Rotate', 'Angle', 'Rot', '旋转', '角度', '旋转角度'),
    'footprint': ('Footprint', 'Footprints', 'Package', 'PCB Footprint', '封装', '封装名称'),
    'value': ('Value', 'Values', 'Component Value', '参数', '值', '元件值', '器件值'),
    'comment': ('Comment', 'Comments', 'Description', 'Annotation', '描述', '注释', '名称', '器件名称'),
    'manufacturer_part': ('Manufacturer Part', 'Manufacturer Part Number', 'Manufacturer Part No.',
                          'Mfr Part', 'Mfr Part Number', 'MPN', 'Part Number', '制造商型号', '制造商料号',
                          '厂家型号', '厂商型号', '制造商零件编号'),
}


def header_token(value):
    return re.sub(r'[\W_]+', '', unicodedata.normalize('NFKC', str(value)).casefold())


def nonempty(value):
    return value is not None and (not isinstance(value, str) or bool(value.strip()))


def designators(value):
    text = str(value or '').upper()
    listed = set(re.findall(r'\b[A-Z]+\d+\b', text))
    for prefix, first, second_prefix, last in re.findall(r'\b([A-Z]+)(\d+)\s*[-–]\s*([A-Z]*)(\d+)\b', text):
        if not second_prefix or second_prefix == prefix:
            listed.update(prefix + str(number) for number in range(int(first), min(int(last), int(first) + 10000) + 1))
    return listed


def bom_identification_complete(summary):
    return bool(summary.get('readable') and summary.get('identification', {}).get('pass'))


def apply_bom_identification(score, summary):
    return float(score == 1 and bom_identification_complete(summary))


IDENTITY_COLUMNS = ('value', 'comment', 'manufacturer_part')


def bom_columns(found):
    if not {'designator', 'footprint'} <= found.keys():
        return False
    # Pick-and-place exports may also carry a value or a comment.
    has_identity = any(role in found for role in IDENTITY_COLUMNS)
    if len({'x', 'y', 'rotation'} & found.keys()) >= 2:
        return 'quantity' in found and has_identity
    return has_identity or 'quantity' in found


def bom_summary(path):
    result = {'file': path.name, 'readable': False}
    aliases = {header_token(alias): role for role, names in HEADER_ALIASES.items() for alias in names}
    identification = {
        'rule': 'Every part row requires designator, footprint, and non-empty Value OR Comment/Description OR Manufacturer Part. '
                'Name correspondence to the actual part and placed-component coverage remain independently checked.',
        'part_rows': 0, 'identified_rows': 0, 'invalid_row_count': 0, 'invalid_rows': [],
        'name_fallback_row_count': 0, 'name_fallback_designator_count': 0, 'name_fallback_rows': [],
        'headers': [], 'evidence_limit': 'First40 invalid and first40 name-fallback rows shown; counts include every part row.',
    }
    workbook = None
    try:
        workbook = load_workbook(path, read_only=True, data_only=True)
        sheets = {}
        listed = set()
        readable = False
        for sheet in workbook.worksheets:
            captured = []
            columns = None
            for row_number, values in enumerate(sheet.iter_rows(values_only=True), 1):
                readable = True
                if len(sheets) < 3 and row_number <= 250:
                    captured.append(values[:20])
                if columns is None:
                    if row_number > 20:
                        continue
                    found = {}
                    for column, value in enumerate(values):
                        role = aliases.get(header_token(value)) if isinstance(value, str) else None
                        if role:
                            found.setdefault(role, []).append(column)
                    if bom_columns(found):
                        columns = found
                        identification['headers'].append({'sheet': sheet.title, 'row': row_number,
                                                          'columns': {role: [values[column] for column in indices]
                                                                      for role, indices in columns.items()}})
                    continue
                fields = {role: next((values[column] for column in indices
                                      if column < len(values) and nonempty(values[column])), None)
                          for role, indices in columns.items()}
                references = designators(fields.get('designator'))
                if not references and not nonempty(fields.get('footprint')):
                    continue
                listed.update(references)
                identification['part_rows'] += 1
                identity_role = next((role for role in IDENTITY_COLUMNS
                                      if nonempty(fields.get(role))), None)
                missing = []
                if not references:
                    missing.append('designator')
                if not nonempty(fields.get('footprint')):
                    missing.append('footprint')
                if identity_role is None:
                    missing.append('Value/Comment/Manufacturer Part')
                row = {'sheet': sheet.title, 'row': row_number, 'designators': sorted(references),
                       'footprint': fields.get('footprint'), 'identity_source': identity_role,
                       'identity': fields.get(identity_role)}
                if missing:
                    identification['invalid_row_count'] += 1
                    if len(identification['invalid_rows']) < 40:
                        identification['invalid_rows'].append({**row, 'missing': missing})
                else:
                    identification['identified_rows'] += 1
                    if identity_role != 'value':
                        identification['name_fallback_row_count'] += 1
                        identification['name_fallback_designator_count'] += len(references)
                        if len(identification['name_fallback_rows']) < 40:
                            identification['name_fallback_rows'].append(row)
            if columns and len(sheets) < 3:
                sheets[sheet.title] = captured
        identification['pass'] = bool(identification['part_rows'] and not identification['invalid_row_count'])
        result.update(readable=readable, sheets=sheets,
                      designator_column_identified=bool(identification['headers']),
                      listed_designators=sorted(listed), identification=identification)
    except KeyError as error:
        if not error.args or not str(error.args[0]).startswith('There is no item named '):
            raise
        result['error'] = str(error)
    except zipfile.BadZipFile as error:
        result['error'] = str(error)
    finally:
        if workbook is not None:
            workbook.close()
    return result
