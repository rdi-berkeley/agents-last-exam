from __future__ import annotations

from collections import Counter
import hashlib
import json
import math
import os
from pathlib import Path
import re
import stat
from xml.etree.ElementTree import ParseError
import zipfile

import ezdxf
from ezdxf import disassemble
import openpyxl

DRAWING_NAME = '取水口肋板交叉节点放样图.dxf'
WORKBOOK_NAME = '取水口肋板对象登记与加工交底澄清表.xlsx'
SHEET_NAMES = ('对象登记', '交底澄清')
MAX_ROWS = 800
MAX_GEOMETRY = 1800
MAX_TEXT = 1400
MAX_RENDER_ENTITIES = 12000


def regular(path: Path) -> bool:
    try:
        return stat.S_ISREG(path.lstat().st_mode)
    except (FileNotFoundError, NotADirectoryError):
        return False


def output_entries(root: Path):
    try:
        root_mode = root.lstat().st_mode
    except FileNotFoundError:
        return
    if stat.S_ISLNK(root_mode):
        yield root, root_mode
        return
    if not stat.S_ISDIR(root_mode):
        return
    pending = [root]
    while pending:
        directory = pending.pop()
        with os.scandir(directory) as entries:
            for entry in entries:
                mode = entry.stat(follow_symlinks=False).st_mode
                path = Path(entry.path)
                yield path, mode
                if stat.S_ISDIR(mode):
                    pending.append(path)


def inspect_output(root: Path) -> dict:
    names = (DRAWING_NAME, WORKBOOK_NAME)
    exact = {}
    matches = {name: [] for name in names}
    link_count = 0
    link_sample = []
    for path, mode in output_entries(root):
        if stat.S_ISLNK(mode):
            link_count += 1
            link_sample = sorted([*link_sample, str(path.relative_to(root))])[:20]
        elif stat.S_ISREG(mode):
            for name in names:
                if path == root / name:
                    exact[name] = path
                if path.suffix.lower() == Path(name).suffix and len(matches[name]) < 2:
                    matches[name].append(path)
    selected = {name: exact.get(name) or (matches[name][0] if len(matches[name]) == 1 else None)
                for name in names}
    return {'selected': selected, 'symlink_count': link_count, 'symlink_sample': link_sample}


def select_file(root: Path, name: str) -> Path | None:
    return inspect_output(root)['selected'][name]


def digest(path: Path) -> str:
    result = hashlib.sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            result.update(chunk)
    return result.hexdigest()


def source_integrity(root: Path, expected: dict) -> list[str]:
    return [name for name, checksum in expected.items()
            if not regular(root / name) or digest(root / name) != checksum]


def sample_indices(total: int, limit: int) -> list[int]:
    if total <= limit:
        return list(range(total))
    return sorted({0, total - 1, *(round(index * (total - 1) / (limit - 1))
                                  for index in range(limit))})


def text_excerpt(value: str, limit: int = 4800) -> str:
    if len(value) <= limit:
        return value
    fragments = re.split(r'(?<=[。；\n])', value)
    priorities = ('肋板', '节点', '确认', '坐标', '公差', '防腐', '焊', '责任', '未知', '未定')
    relevant = [fragment for fragment in fragments if any(word in fragment for word in priorities)]
    selected = ''.join(relevant)
    if not selected or len(selected) > limit:
        selected = value[:limit // 2] + '\n[中间内容抽样省略]\n' + value[-limit // 2:]
    return selected


def json_value(value):
    if value is None or isinstance(value, (str, int, bool)):
        return text_excerpt(value) if isinstance(value, str) else value
    if isinstance(value, float):
        return value if math.isfinite(value) else str(value)
    return str(value)


def load_submission(root: Path) -> dict:
    inventory = inspect_output(root)
    result = {'root': str(root), 'errors': {}, 'drawing': None, 'workbook': None,
              'workbook_formulas': None, 'symlink_count': inventory['symlink_count']}
    if inventory['symlink_count']:
        result['errors']['output_symlinks'] = inventory['symlink_sample']
    for label, name in [('drawing', DRAWING_NAME), ('workbook', WORKBOOK_NAME)]:
        path = inventory['selected'][name]
        result[label + '_path'] = path
        if path is None:
            result['errors'][label] = 'Missing or not uniquely identifiable.'
            continue
        loaded_workbook = None
        try:
            if label == 'drawing':
                result[label] = ezdxf.readfile(path)
            else:
                loaded_workbook = openpyxl.load_workbook(path, read_only=True, data_only=True)
                for sheet in loaded_workbook:
                    sheet.reset_dimensions()
                    for values in sheet.iter_rows(max_col=48, values_only=True):
                        pass
                formula_workbook = openpyxl.load_workbook(path, read_only=True, data_only=False)
                result['workbook'] = loaded_workbook
                result['workbook_formulas'] = formula_workbook
        except OSError as error:
            from ezdxf.lldxf.validator import is_binary_dxf_file, is_dxf_file
            if (label != 'drawing' or error.errno is not None
                    or str(error) != f"File '{path}' is not a DXF file."):
                raise
            if is_binary_dxf_file(str(path)) or is_dxf_file(str(path)):
                raise
            result['errors'][label] = f'{type(error).__name__}: {error}'
        except (ValueError, KeyError, TypeError, UnicodeError, ParseError, ezdxf.DXFError, zipfile.BadZipFile,
                openpyxl.utils.exceptions.InvalidFileException) as error:
            result['errors'][label] = f'{type(error).__name__}: {error}'
        finally:
            if loaded_workbook is not None and result['workbook'] is None:
                loaded_workbook.close()
    return result


def worksheet_bounds(sheet, formula_sheet):
    # Streaming writers may omit <dimension> or leave a stale value. Both
    # views share one worksheet XML; the formula view also sees uncached cells.
    for view in (sheet, formula_sheet):
        if view is not None and hasattr(view, 'reset_dimensions'):
            view.reset_dimensions()
    scan = formula_sheet if formula_sheet is not None else sheet
    height = width = 0
    for index, row in enumerate(scan.iter_rows(max_col=48, values_only=True), 1):
        for column in range(len(row), 0, -1):
            if row[column - 1] is not None:
                height = index
                width = max(width, column)
                break
    return height, width


def extract_workbook(workbook, formula_workbook=None) -> dict:
    if workbook is None:
        return {'present': False, 'sheets': []}
    sheets = []
    selected_names = [name for name in SHEET_NAMES if name in workbook.sheetnames]
    selected_names += [name for name in workbook.sheetnames if name not in selected_names][:2]
    for name in selected_names[:4]:
        sheet = workbook[name]
        formula_sheet = formula_workbook[name] if formula_workbook else None
        total, width = worksheet_bounds(sheet, formula_sheet)
        selected = set(sample_indices(total, MAX_ROWS))
        rows = []
        nonempty_count = 0
        identifier_counts = Counter()

        def content_rows(view):
            if not total:
                return iter(())
            return view.iter_rows(max_row=total, max_col=width, values_only=True)

        formula_rows = content_rows(formula_sheet) if formula_sheet is not None else None
        for index, row in enumerate(content_rows(sheet)):
            values = [json_value(value) for value in row]
            if formula_rows is not None:
                formulas = next(formula_rows, ())
                for column, formula in enumerate(formulas):
                    if values[column] is None and isinstance(formula, str) and formula.startswith('='):
                        values[column] = 'UNCACHED_EXCEL_FORMULA:' + formula
            while values and values[-1] is None:
                values.pop()
            if not values:
                continue
            nonempty_count += 1
            if values and isinstance(values[0], str) and re.fullmatch(r'[BJ][\w.-]+', values[0]):
                identifier_counts[values[0][0]] += 1
            if index in selected or index < 8:
                rows.append({'excel_row': index + 1, 'cells': values})
        sheets.append({'name': name, 'total_rows': total, 'nonempty_rows': nonempty_count,
                       'first_column_id_counts': dict(identifier_counts), 'rows': rows,
                       'sampling': 'All rows if <=800; otherwise uniform rows plus first 8.'})
    return {'present': True, 'all_sheet_names': workbook.sheetnames, 'sheets': sheets}


def vector(value) -> list[float]:
    return [round(float(component), 6) for component in value]


def extract_drawing(document) -> dict:
    if document is None:
        return {'present': False, 'texts': [], 'geometry': []}
    texts = []
    geometry = []
    counts = Counter()
    layout_counts = {}
    for layout in document.layouts:
        layout_counts[layout.name] = len(layout)
        for entity in disassemble.recursive_decompose(layout):
            kind = entity.dxftype()
            counts[kind] += 1
            entry = {'space': layout.name, 'kind': kind, 'layer': entity.dxf.layer}
            if kind in ('TEXT', 'MTEXT', 'ATTRIB', 'ATTDEF'):
                entry.update(text=text_excerpt(entity.plain_text()), at=vector(entity.dxf.insert))
                texts.append(entry)
            elif kind == 'LINE':
                entry.update(start=vector(entity.dxf.start), end=vector(entity.dxf.end))
                geometry.append(entry)
            elif kind in ('CIRCLE', 'ARC'):
                entry.update(center=vector(entity.dxf.center), radius=float(entity.dxf.radius))
                if kind == 'ARC':
                    entry.update(start_angle=entity.dxf.start_angle, end_angle=entity.dxf.end_angle)
                geometry.append(entry)
            elif kind == 'LWPOLYLINE':
                points = list(entity.get_points())
                entry.update(points=[vector(points[index]) for index in sample_indices(len(points), 128)],
                             closed=entity.closed, point_count=len(points))
                geometry.append(entry)
            elif kind == 'POLYLINE':
                points = list(entity.points())
                entry.update(points=[vector(points[index]) for index in sample_indices(len(points), 128)],
                             closed=entity.is_closed, point_count=len(points))
                geometry.append(entry)
            elif kind in ('SPLINE', 'ELLIPSE', 'SOLID', '3DFACE'):
                primitive = disassemble.make_primitive(entity)
                points = list(primitive.vertices())
                entry.update(points=[vector(points[index]) for index in sample_indices(len(points), 64)])
                geometry.append(entry)
    return {'present': True, 'units_code': document.units, 'layouts': layout_counts,
            'entity_counts': dict(counts), 'total_texts': len(texts), 'total_geometry': len(geometry),
            'texts': [texts[index] for index in sample_indices(len(texts), MAX_TEXT)],
            'geometry': [geometry[index] for index in sample_indices(len(geometry), MAX_GEOMETRY)],
            'sampling': 'All ordinary deliverable entities; fixed uniform sample above 1400 texts/1800 geometries. Coordinates are actual DXF coordinates, not label claims.'}


def pack_strings(value) -> dict:
    templates = []
    lookup = {}

    def encode(item):
        if isinstance(item, str) and len(item) > 24:
            arguments = []

            def replace(match):
                arguments.append(match[0])
                return '{ID' + str(len(arguments) - 1) + '}'

            template = re.sub(r'\b[BJ]\d+\b', replace, item)
            if template not in lookup:
                lookup[template] = len(templates)
                templates.append(template)
            return {'text_template': lookup[template], 'IDs': arguments}
        if isinstance(item, list):
            return [encode(part) for part in item]
        if isinstance(item, dict):
            return {key: encode(part) for key, part in item.items()}
        return item

    data = encode(value)
    return {'encoding': 'Each text_template indexes templates; substitute {ID0}, {ID1}, etc. from IDs. All other values are literal. This is lossless repetition compression, not an author assessment.',
            'templates': templates, 'data': data}


def write_evidence(path: Path, data) -> Path:
    payload = json.dumps(pack_strings(data), ensure_ascii=False, separators=(',', ':'))
    original_size = len(payload.encode('utf-8'))
    for depth in range(8):
        if len(payload.encode('utf-8')) <= 240000:
            break
        data = reduce_evidence(data, depth)
        payload = json.dumps(pack_strings({'sampling_notice': {
            'original_encoded_bytes': original_size, 'reduction_depth': depth + 1,
            'rule': 'Fixed uniform record selection and relevant text excerpts. Do not treat sampling as an output defect.'},
            'selected_evidence': data}), ensure_ascii=False, separators=(',', ':'))
    path.write_text(payload, encoding='utf-8')
    return path


def reduce_evidence(value, depth: int, key: str = ''):
    if isinstance(value, str):
        return text_excerpt(value, max(60, 2400 // (2 ** depth)))
    if isinstance(value, list):
        if key in ('rows', 'texts', 'geometry', 'points') and len(value) > 8:
            value = [value[index] for index in sample_indices(len(value), max(8, len(value) // 2))]
        return [reduce_evidence(part, depth) for part in value]
    if isinstance(value, dict):
        return {name: reduce_evidence(part, depth, name) for name, part in value.items()}
    return value


def render_drawing(document, destination: Path) -> list[Path]:
    if document is None:
        return []
    import matplotlib
    matplotlib.use('Agg')
    from matplotlib import pyplot
    from ezdxf.addons.drawing import Frontend, RenderContext
    from ezdxf.addons.drawing.config import BackgroundPolicy, ColorPolicy, Configuration
    from ezdxf.addons.drawing.matplotlib import MatplotlibBackend

    destination.mkdir(parents=True, exist_ok=True)
    for style in document.styles:
        style.dxf.font = 'NotoSansCJK-Regular.ttc'
    configuration = Configuration(background_policy=BackgroundPolicy.WHITE,
                                  color_policy=ColorPolicy.BLACK, min_lineweight=0.08)
    files = []
    layouts = list(document.layouts)
    selected_layouts = [layouts[index] for index in sample_indices(len(layouts), 3)]
    for layout_index, layout in enumerate(selected_layouts):
        figure = pyplot.figure(figsize=(18, 12), dpi=120)
        axes = figure.add_axes((0.02, 0.02, 0.96, 0.96))
        context = RenderContext(document)
        backend = MatplotlibBackend(axes)
        frontend = Frontend(context, backend, config=configuration)
        entities = list(layout)
        selected_indices = sample_indices(len(entities), MAX_RENDER_ENTITIES)
        allowed = {entities[index].dxf.handle for index in selected_indices}
        model_entities = list(document.modelspace())
        allowed.update(model_entities[index].dxf.handle
                       for index in sample_indices(len(model_entities), MAX_RENDER_ENTITIES))
        frontend.draw_layout(layout, filter_func=lambda entity: entity.dxf.handle in allowed
                             or entity.dxf.handle is None)
        figure.set_size_inches(18, 12, forward=True)
        axes.set_aspect('equal', adjustable='box')
        path = destination / f'layout-{layout_index}.png'
        figure.savefig(path, dpi=120)
        files.append(path)
        if layout.name == 'Model':
            horizontal = axes.get_xlim()
            vertical = axes.get_ylim()
            width = horizontal[1] - horizontal[0]
            height = vertical[1] - vertical[0]
            for tile in range(4):
                if width >= height:
                    lower = horizontal[0] + width * tile / 4
                    axes.set_xlim(lower - width / 40, lower + width * 0.275)
                    axes.set_ylim(vertical)
                else:
                    lower = vertical[0] + height * tile / 4
                    axes.set_ylim(lower - height / 40, lower + height * 0.275)
                    axes.set_xlim(horizontal)
                path = destination / f'model-tile-{tile}.png'
                figure.savefig(path, dpi=100)
                files.append(path)
        pyplot.close(figure)
    return files


def sheet_for(workbook_evidence: dict, role: str) -> dict:
    sheets = workbook_evidence.get('sheets', [])
    selected = None
    for sheet in sheets:
        if sheet['name'] == role:
            selected = sheet
            break
    words = ('对象', '编号', '局部高度', '关联板件') if role == '对象登记' else ('处理', '责任', '确认前', '采用值')
    selected = selected or max(sheets, key=lambda sheet: sum(word in str(sheet['rows'][:8]) for word in words),
                               default={'name': role, 'rows': [], 'missing': True})
    selected = dict(selected)
    content = str(selected['rows'])
    if 'UNCACHED_EXCEL_FORMULA:' in content:
        selected['formula_note'] = 'Uncached Excel formulas are preserved, not missing values. Evaluate their arithmetic and cell references using Excel row numbers and array columns A, B, etc.'
        selected['referenced_sheets'] = [sheet for sheet in sheets if sheet['name'] != selected['name']
                                        and (sheet['name'] + '!' in content or "'" + sheet['name'] + "'!" in content)]
    return selected


def build_bundle(submission: dict, destination: Path, render: bool = True) -> dict:
    destination.mkdir(parents=True, exist_ok=True)
    workbook = extract_workbook(submission['workbook'], submission.get('workbook_formulas'))
    drawing = extract_drawing(submission['drawing'])
    register = sheet_for(workbook, '对象登记')
    clarification = sheet_for(workbook, '交底澄清')
    return {
        'register': write_evidence(destination / 'register.json', register),
        'clarification': write_evidence(destination / 'clarification.json', clarification),
        'drawing': write_evidence(destination / 'drawing.json', drawing),
        'notes': write_evidence(destination / 'drawing-notes.json', {
            key: value for key, value in drawing.items() if key != 'geometry'}),
        'renders': render_drawing(submission['drawing'], destination / 'views') if render else [],
        'register_data': register, 'clarification_data': clarification, 'drawing_data': drawing,
    }
