import collections
import hashlib
import io
import json
import math
import re
import stat
from pathlib import Path

import ezdxf
import fitz
from PIL import Image, ImageChops
from ezdxf.addons.drawing import RenderContext, layout, pymupdf
from ezdxf.addons.drawing.frontend import UniversalFrontend
from ezdxf.addons.drawing.pipeline import RenderPipeline2d
from ezdxf.addons.drawing.config import BackgroundPolicy, Configuration
from ezdxf.document import Drawing
from ezdxf.filemanagement import dxf_stream_info
from ezdxf.fonts import fonts
from ezdxf.lldxf.tagger import binary_tags_loader
from ezdxf.lldxf.validator import is_dxf_stream
from ezdxf.math import BoundingBox2d, Vec2


STEM = '混凝土顶管钢筋笼加工交底图'
MAX_TEXT_BYTES = 180000
REGISTER_KEYS = {f'R{n:02}' for n in range(6, 21)} | {'R31', 'R32', 'R35', 'R36'}
TERMS = {
    'R04': ['IRHD', '坐标', '定位', '登记'],
    'R05': ['坐标', '原点', '逆时针', '标高', '+Z', '正Z', 'Y'],
    'R06': ['纵筋', '纵向', '内层', '内环', '③'],
    'R07': ['纵筋', '纵向', '外层', '外环', '④'],
    'R08': ['纵筋', '纵向', '坐标', '相位', '③'],
    'R09': ['纵筋', '纵向', '坐标', '相位', '④'],
    'R10': ['连续', '环筋', '螺旋', '起绕', '①', '②'],
    'R11': ['插口', '加强', '⑤', '592', '155'],
    'R12': ['承口', '加强', '⑥', '596', '90'],
    'R13': ['锚筋', '⑦', '300', '350', '折向'],
    'R14': ['锚筋', '⑧', '275', '弯曲', '半径'],
    'R15': ['环形', '⑨', '⑩', '150'],
    'R16': ['吊装', '锚筋', '⑮', '710'],
    'R17': ['垫板', '衬垫', '胶合板', '8块'],
    'R18': ['注浆', '孔', '堵头', '候选'],
    'R19': ['接口', '套管', '钢板', '接地', '锚筋', '支架', '钢环', '密封', '缓胀', '并焊', '30 14'],
    'R20': ['状态', '原图可确定', '条件计算', '待确认'],
    'R21': ['注浆', '吊装', '钢板', '套管', '候选'],
    'R22': ['保护层', '1040', '1146', '53.5', '66.8', '35.0', '50.0'],
    'R23': ['2500', '2650', '592', '596', '155', '150', '160', '局部'],
    'R24': ['理论', '圈数', '螺旋', '搭接', '折返', '计算'],
    'R25': ['材料', '牌号', '相位', '端点', '条件', '采购', '数量', '节数'],
    'R26': ['规范', '标准', '接地', '焊', '锚筋', '30 14'],
    'R27': ['吊装', '对称', '锚筋', '⑦', '折向', '安装', '原示', '角度', '相位', '待定', '待确认'],
    'R28': ['确认', '责任', '设计', '加工'],
    'R29': ['资料', '用途', '确认', '补充'],
    'R30': ['确认前', '暂停', '不得', '定长', '成形', '焊装'],
    'R31': ['编号', '登记', '索引'],
    'R32': ['DG-', '来源', '出处', '视图'],
    'R33': ['横断面', '轴向', '成形', '接口', '理论', '登记', '澄清'],
    'R34': ['mm', '°', '圈', '毫米', '1:1', '0.1', '0.01'],
    'R35': ['核对', '对账', '圈注', '本件', '原图', '未标'],
    'R36': ['吊装', '锚筋', '⑮', '710'],
}


def regular_file(path: Path) -> bool:
    try:
        return stat.S_ISREG(path.lstat().st_mode)
    except FileNotFoundError:
        return False


def discover(directory: Path, suffix: str) -> Path | None:
    exact = directory / (STEM + suffix)
    if regular_file(exact):
        return exact
    try:
        directory_mode = directory.stat().st_mode
    except FileNotFoundError:
        return None
    if not stat.S_ISDIR(directory_mode):
        return None
    matches = []
    for path in directory.iterdir():
        if path.suffix.lower() == suffix and regular_file(path):
            matches.append(path)
            if len(matches) > 1:
                return None
    return matches[0] if len(matches) == 1 else None


def digest(path: Path) -> str | None:
    if not regular_file(path):
        return None
    result = hashlib.sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            result.update(chunk)
    return result.hexdigest()


def paper_size(space) -> tuple[float, float]:
    attributes = space.dxf_layout.dxf
    factor = 25.4 if attributes.get('plot_paper_units', 1) == 0 else 1.0
    width = attributes.get('paper_width', 0) * factor
    height = attributes.get('paper_height', 0) * factor
    if attributes.get('plot_rotation', 0) in (1, 3):
        width, height = height, width
    return width, height


def is_a0(width: float, height: float) -> bool:
    return abs(width - 1189) <= 1 and abs(height - 841) <= 1


def choose_layout(document):
    spaces = [space for space in document.layouts if space.name != 'Model']
    return max(spaces, key=lambda space: (is_a0(*paper_size(space)), len(space))) if spaces else document.modelspace()


def flattened(entities, ancestors=()):
    for entity in entities:
        if entity.dxftype() == 'INSERT':
            name = entity.dxf.name
            if name in ancestors:
                continue
            yield from entity.attribs
            inserts = entity.multi_insert() if entity.mcount > 1 else [entity]
            for insert in inserts:
                yield from flattened(insert.virtual_entities(), (*ancestors, name))
        elif entity.dxftype() == 'DIMENSION':
            yield from flattened(entity.virtual_entities(), ancestors)
        else:
            yield entity


class SheetPipeline(RenderPipeline2d):
    """Collect positioned text runs during the same pass that produces the DXF image."""

    def __init__(self, backend, sheet, box):
        super().__init__(backend)
        self.sheet = sheet
        self.box = box
        self.rows = []
        self.native_records = set()

    def enter_viewport(self, vp):
        # DXF group 90 can switch off a viewport even with positive status.
        return not (vp.dxf.flags & 0x20000) and super().enter_viewport(vp)

    def draw_text(self, text, transform, properties, cap_height, dxftype='TEXT'):
        start = len(self.backend.records)
        super().draw_text(text, transform, properties, cap_height, dxftype)
        end = len(self.backend.records)
        if start == end or not text.strip():
            return
        # Only transcribe whole runs. A clipped fragment must not supply an
        # entire off-sheet MTEXT field. Leave ambiguous runs for the images.
        font = properties.font or self.default_font_face
        width = self.text_engine.get_text_line_width(text, font, cap_height)
        corners = [(0, 0), (width, 0), (width, cap_height), (0, cap_height)]
        points = [self.clipping_portal.clip_point(Vec2(transform.transform(p))) for p in corners]
        if any(p is None or (self.box is not None and not self.box.inside(p)) for p in points):
            return
        anchor = points[0]
        self.rows.append({'space': self.sheet.name, 'x': round(anchor.x, 2),
                          'y': round(anchor.y, 2), 'text': text})
        self.native_records.update(range(start, end))


class SheetFrontend(UniversalFrontend):
    def draw_entities_callback(self, ctx, entities):
        # Nested INSERTs must inherit viewport layer overrides too.
        original = self.ctx
        self.ctx = ctx
        try:
            super().draw_entities_callback(ctx, entities)
        finally:
            self.ctx = original


def row_text(row) -> str:
    return f"[{row['space']} x={row['x']:g} y={row['y']:g}] {row['text']}"


def bounded_rows(rows: list[dict], terms: list[str], budget=MAX_TEXT_BYTES) -> tuple[str, dict]:
    serialized = [row_text(row) for row in rows]
    total = sum(len(line.encode()) + 1 for line in serialized)
    if total <= budget:
        return '\n'.join(serialized), {'rows': len(rows), 'selected': len(rows), 'complete': True, 'total_bytes': total}
    matching_levels = collections.defaultdict(set)
    for row in rows:
        if any(term.casefold() in row['text'].casefold() for term in terms):
            matching_levels[row['space']].add(round(row['y'], 1))
    ranked = sorted(range(len(rows)), key=lambda index: (
        -int(round(rows[index]['y'], 1) in matching_levels[rows[index]['space']]),
        -sum(term.casefold() in rows[index]['text'].casefold() for term in terms),
        hashlib.sha256(serialized[index].encode()).hexdigest(),
    ))
    selected = set()
    used = 0
    for index in ranked:
        size = len(serialized[index].encode()) + 1
        if used + size <= budget:
            selected.add(index)
            used += size
    return '\n'.join(line for index, line in enumerate(serialized) if index in selected), {
        'rows': len(rows), 'selected': len(selected), 'complete': False, 'total_bytes': total,
        'selection': 'criterion terms and full geometric row bands, then deterministic content-hash sample',
    }


def geometry(document) -> dict:
    model = list(flattened(document.modelspace()))
    kinds = collections.Counter(entity.dxftype() for entity in model)
    result = {'insunits': document.units, 'model_entity_counts': dict(kinds), 'samples': []}
    by_type = collections.defaultdict(list)
    for entity in model:
        by_type[entity.dxftype()].append(entity)
    selected = []
    for kind in sorted(by_type):
        entities = by_type[kind]
        selected.extend(entities[:8])
        selected.extend(sorted(entities[8:], key=lambda entity: hashlib.sha256(str(entity.dxf.handle).encode()).hexdigest())[:8])
    selected = selected[:256]
    for entity in selected:
        kind = entity.dxftype()
        record = {'type': kind, 'layer': entity.dxf.layer}
        for key in ['center', 'radius', 'start', 'end', 'insert', 'elevation', 'thickness']:
            if entity.dxf.hasattr(key):
                value = entity.dxf.get(key)
                record[key] = list(value) if hasattr(value, 'x') else value
        if kind in ('LWPOLYLINE', 'POLYLINE'):
            points = list(entity.get_points('xy')) if kind == 'LWPOLYLINE' else [list(point) for point in entity.points()]
            record['vertex_count'] = len(points)
            record['vertices'] = points[:32]
            if points:
                record['bounds'] = [[min(point[axis] for point in points), max(point[axis] for point in points)] for axis in range(len(points[0]))]
            if kind == 'POLYLINE' and entity.is_3d_polyline and len(points) > 1:
                sampled = []
                for index in range(65):
                    position = (len(points) - 1) * index / 64
                    lower = int(position)
                    upper = min(lower + 1, len(points) - 1)
                    fraction = position - lower
                    sampled.append([points[lower][axis] * (1 - fraction) + points[upper][axis] * fraction for axis in range(3)])
                record['curve_samples'] = sampled
        if kind == 'SPLINE':
            record['curve_samples'] = [list(point) for point in entity.construction_tool().approximate(64)]
        if 'curve_samples' in record:
            radii = [math.hypot(point[0], point[1]) for point in record['curve_samples']]
            record['sampled_world_xy_radius_range'] = [min(radii), max(radii)]
            record['coordinate_note'] = 'World-coordinate diagnostic, not automatically the pipe frame. Actual curve points, not spline control points.'
        if kind not in ('TEXT', 'MTEXT'):
            result['samples'].append(record)
    result['layouts'] = [{'name': space.name, 'paper_mm': paper_size(space), 'entities': len(space)} for space in document.layouts if space.name != 'Model']
    return result


def read_dxf_bytes(data: bytes):
    if data.startswith(b'AutoCAD Binary DXF\r\n\x1a\x00'):
        return Drawing.load(binary_tags_loader(data))
    header = data.decode('utf-8', errors='ignore')
    if not is_dxf_stream(io.StringIO(header, newline=None)):
        raise ezdxf.DXFStructureError('No DXF SECTION in the supplied bytes')
    info = dxf_stream_info(io.StringIO(header, newline=None))
    return ezdxf.read(io.StringIO(data.decode(info.encoding, errors='surrogateescape'), newline=None))


def pdf_content_error(error: fitz.FileDataError) -> bool:
    cause = error.__cause__ or error.__context__
    while cause is not None:
        if not isinstance(cause, (fitz.FileDataError, fitz.mupdf.FzErrorFormat, fitz.mupdf.FzErrorSyntax)):
            return False
        cause = cause.__cause__ or cause.__context__
    return True


def read_delivery(directory: Path) -> dict:
    result = {'dxf_path': discover(directory, '.dxf'), 'pdf_path': discover(directory, '.pdf'), 'document': None, 'pdf': None, 'errors': {}}
    if result['dxf_path']:
        data = result['dxf_path'].read_bytes()
        try:
            result['document'] = read_dxf_bytes(data)
            result['document'].filename = str(result['dxf_path'])
        except ezdxf.DXFStructureError as error:
            result['errors']['dxf'] = str(error)
    if result['pdf_path']:
        data = result['pdf_path'].read_bytes()
        try:
            pdf = fitz.open(stream=data, filetype='pdf')
            if pdf.is_pdf and not pdf.needs_pass and len(pdf):
                result['pdf'] = pdf
            else:
                pdf.close()
                result['errors']['pdf'] = 'Not an accessible nonempty PDF'
        except fitz.FileDataError as error:
            if not pdf_content_error(error):
                raise
            result['errors']['pdf'] = str(error)
    return result


def delivery_scores(delivery: dict) -> dict:
    document = delivery['document']
    pdf = delivery['pdf']
    count = int(document is not None) + int(pdf is not None)
    names = all(delivery[key] is not None and delivery[key].name == STEM + suffix for key, suffix in [('dxf_path', '.dxf'), ('pdf_path', '.pdf')])
    dxf_a0 = document is not None and any(is_a0(*paper_size(space)) for space in document.layouts if space.name != 'Model')
    pdf_a0 = pdf is not None and len(pdf) == 1 and is_a0(pdf[0].rect.width * 25.4 / 72, pdf[0].rect.height * 25.4 / 72)
    return {'R02': count / 2, 'R03': float(names and dxf_a0 and pdf_a0)}


def render_dxf(document, destination: Path) -> tuple[list[dict], list]:
    for style in document.styles:
        if not fonts.font_manager.has_font(style.dxf.font):
            style.dxf.font = 'NotoSerifCJK-Regular.ttc'
    sheet = choose_layout(document)
    backend = pymupdf.PyMuPdfBackend()
    width, height = paper_size(sheet)
    paper = sheet.name != 'Model' and width > 0 and height > 0
    rotation = sheet.dxf_layout.dxf.get('plot_rotation', 0) if paper else 0
    box_width, box_height = (height, width) if rotation in (1, 3) else (width, height)
    box = BoundingBox2d([(0, 0), (box_width, box_height)]) if paper else None
    pipeline = SheetPipeline(backend, sheet, box)
    SheetFrontend(RenderContext(document, export_mode=True), pipeline,
                  config=Configuration(background_policy=BackgroundPolicy.WHITE)).draw_layout(sheet)
    destination.write_bytes(backend.get_pdf_bytes(
        layout.Page(width if paper else 1189, height if paper else 841),
        settings=layout.Settings(fit_page=not paper, content_rotation=rotation * 90), render_box=box,
    ))
    rows = sorted(pipeline.rows, key=lambda row: (-row['y'], row['x'], row['text']))
    # PyMuPDF backend replay has transformed the records into PDF points,
    # including the selected layout's plot rotation. Ignore native glyphs.
    marks = []
    for i, record in enumerate(backend.records):
        if i in pipeline.native_records:
            continue
        # A single filled HATCH can contain a whole line of outlined glyphs.
        if hasattr(record, 'paths'):
            marks.extend(path.bbox() for path in record.paths if len(path))
        else:
            marks.append(record.bbox())
    return rows, marks


def register_details(drawing, pdf, marks, directory: Path) -> list[str]:
    """Find compact groups of strokes or outlines anywhere on the issued page."""
    page = drawing[0].rect
    regions = collections.defaultdict(list)
    for mark in marks:
        if not mark.has_data:
            continue
        rect = fitz.Rect(*mark.extmin, *mark.extmax)
        # Exclude long frame/grid lines from the ranking. Small line segments
        # (including zero-width or zero-height ones) can be glyph strokes.
        if max(rect.width, rect.height) > page.width / 12:
            continue
        x, y = mark.center
        if 0 <= x < page.width and 0 <= y < page.height:
            regions[int(3 * y / page.height), int(3 * x / page.width)].append(rect)

    files = []
    # A bounded sample shared by all register checks, independent of wording
    # and the presence of native titles. Pad the crops to include adjacent cells.
    for number, group in enumerate(sorted(regions.values(), key=len, reverse=True)[:4]):
        margin = page.width / 40
        clip = fitz.Rect(min(r.x0 for r in group) - margin, min(r.y0 for r in group) - margin,
                         max(r.x1 for r in group) + margin, max(r.y1 for r in group) + margin) & page
        for label, doc in [('dxf', drawing), ('pdf', pdf)]:
            if doc is None:
                continue
            region = clip * page.torect(doc[0].rect)
            scale = min(1800 / region.width, 1300 / region.height)
            path = directory / f'register-{number}-{label}.png'
            # Eight single-channel details plus the colour overview fit the
            # judge's 32 MiB limit even for noisy, poorly compressible crops.
            doc[0].get_pixmap(matrix=fitz.Matrix(scale, scale), clip=region,
                              colorspace=fitz.csGRAY, alpha=False).save(path)
            files.append(str(path.resolve()))
    return files


def page_images(pdf, destination: Path, prefix: str, tiles: bool) -> list[str]:
    page = pdf[0]
    scale = min(1800 / page.rect.width, 1300 / page.rect.height)
    path = destination / f'{prefix}-overview.png'
    page.get_pixmap(matrix=fitz.Matrix(scale, scale), alpha=False).save(path)
    images = [str(path.resolve())]
    if tiles:
        for row in range(3):
            for column in range(3):
                clip = fitz.Rect(page.rect.width * column / 3, page.rect.height * row / 3, page.rect.width * (column + 1) / 3, page.rect.height * (row + 1) / 3)
                scale = min(1600 / clip.width, 1200 / clip.height)
                path = destination / f'{prefix}-{row}-{column}.png'
                page.get_pixmap(matrix=fitz.Matrix(scale, scale), clip=clip, alpha=False).save(path)
                images.append(str(path.resolve()))
    return images


def compare_canvases(drawing, pdf, directory: Path) -> list[str]:
    canvases = []
    for document in (drawing, pdf):
        page = document[0]
        scale = min(8400 / page.rect.width, 6000 / page.rect.height)
        pixels = page.get_pixmap(matrix=fitz.Matrix(scale, scale), colorspace=fitz.csGRAY, alpha=False)
        canvases.append(Image.frombytes('L', (pixels.width, pixels.height), pixels.samples))
    if canvases[1].size != canvases[0].size:
        canvases[1] = canvases[1].resize(canvases[0].size)
    difference = ImageChops.difference(*canvases)
    histogram = difference.histogram()
    total = sum(histogram)
    different = total - histogram[0]
    metric_path = directory / 'carrier-comparison.json'
    metric_path.write_text(json.dumps({
        'pixels_compared': total,
        'different_pixels': different,
        'identical_raster': different == 0,
        'meaning': 'Equal rendered canvases establish visible equality. Differences alone do not imply failure: fonts and layout may differ. Crops show largest differing regions for semantic review.',
    }, indent=2))
    files = [str(metric_path.resolve())]
    if different:
        width, height = difference.size
        tiles = []
        for bottom in range(0, height, 512):
            for left in range(0, width, 512):
                box = (left, bottom, min(left + 512, width), min(bottom + 512, height))
                counts = difference.crop(box).histogram()
                amount = sum(counts[1:])
                if amount:
                    tiles.append((amount, box))
        for number, (_, box) in enumerate(sorted(tiles, reverse=True)[:6]):
            for label, document in [('dxf', drawing), ('pdf', pdf)]:
                page = document[0]
                clip = fitz.Rect(box[0] / width * page.rect.width, box[1] / height * page.rect.height, box[2] / width * page.rect.width, box[3] / height * page.rect.height)
                scale = min(1600 / clip.width, 1600 / clip.height)
                path = directory / f'carrier-difference-{number}-{label}.png'
                page.get_pixmap(matrix=fitz.Matrix(scale, scale), clip=clip, alpha=False).save(path)
                files.append(str(path.resolve()))
    return files


def make_evidence(delivery: dict, directory: Path) -> dict:
    directory.mkdir(parents=True, exist_ok=True)
    document, pdf = delivery['document'], delivery['pdf']
    rows, details = [], []
    pdf_text = pdf[0].get_text(sort=True) if pdf is not None else ''
    text_path = directory / 'pdf-text.txt'
    text_path.write_text(pdf_text[:60000], encoding='utf-8')
    images = {'dxf': [], 'pdf': []}
    comparison_files = []
    if document is not None:
        rendered = directory / 'dxf-render.pdf'
        rows, marks = render_dxf(document, rendered)
        with fitz.open(rendered) as drawing:
            details = register_details(drawing, pdf, marks, directory)
            images['dxf'] = page_images(drawing, directory, 'dxf', True)
            if pdf is not None:
                comparison_files = compare_canvases(drawing, pdf, directory)
    if pdf is not None:
        images['pdf'] = page_images(pdf, directory, 'pdf', True)
    pdf_rows = []
    if not rows and pdf is not None:
        pdf_rows = [{'space': 'PDF (DXF text unavailable)', 'x': block[0], 'y': -block[1], 'text': block[4]} for block in pdf[0].get_text('blocks') if len(block) > 4 and isinstance(block[4], str)]
    metrics = geometry(document) if document is not None else {'missing_dxf': True}
    metrics['parse_errors'] = delivery['errors']
    metrics['pdf_text_characters'] = len(pdf_text)
    metrics['reference_calculation'] = {
        str(diameter): {'turns': 2500 / pitch, 'length_mm': 2500 / pitch * math.hypot(math.pi * diameter, pitch)}
        for diameter, pitch in [(1040, 53.5), (1146, 66.8)]
    }
    metric_path = directory / 'geometry.json'
    metric_path.write_text(json.dumps(metrics, ensure_ascii=False, indent=2), encoding='utf-8')
    files = {}
    coverage = {}
    for key, terms in TERMS.items():
        register = key in REGISTER_KEYS and document is not None
        # Never let incidental PDF text replace a blank DXF register.
        text, coverage[key] = bounded_rows(rows if register else rows or pdf_rows, terms)
        path = directory / f'{key}-drawing-text.txt'
        if register:
            coverage[key]['visual_sample'] = {
                'sheet': choose_layout(document).name,
                'detail_regions': len(details) // (2 if pdf is not None else 1),
                'note': 'DXF overview plus sampled details paired by number with PDF when present. Completeness refers only to extracted runs.',
            }
        path.write_text('Sheet anchors are drawing coordinates. Model geometry samples do not establish plotted content.\n' + json.dumps(coverage[key], ensure_ascii=False) + '\n' + text, encoding='utf-8')
        files[key] = [str(path.resolve())]
        if key == 'R04':
            files[key] += [str(text_path.resolve()), *comparison_files, *images['dxf'], *images['pdf']]
        elif key == 'R33':
            files[key] += images['dxf'][:4] or images['pdf'][:4]
        elif key in ('R08', 'R09', 'R24', 'R34'):
            files[key].append(str(metric_path.resolve()))
            if key == 'R34':
                files[key] += images['dxf'][:1] or images['pdf'][:1]
        if register:
            files[key] += [*images['dxf'][:1], *details]
        elif not rows:
            files[key] += images['pdf']
        files[key] = list(dict.fromkeys(files[key]))
    (directory / 'coverage.json').write_text(json.dumps(coverage, indent=2))
    return {'files': files, 'coverage': coverage, 'metrics': metrics}
