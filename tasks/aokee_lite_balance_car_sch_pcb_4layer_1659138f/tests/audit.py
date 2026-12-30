from collections import Counter, defaultdict
from io import BytesIO
import json
import math
from pathlib import Path
import re
import zipfile

import cairosvg
from gerbonara import GerberFile
from gerbonara.utils import MM
from PIL import Image, ImageChops, ImageDraw, ImageFont, UnidentifiedImageError
from bom import bom_summary, bom_identification_complete
from native import native_summary
from netlist import find_netlist, pads_nets
from placement import placement_comparison
from drills import parse_drills
from geometry import outline_check
from paste import copper_registration, paste_comparison
from schematic import schematic_summary


class CandidateGeometryError(ValueError):
    pass


def text_excerpt(text, limit=24000):
    if len(text) <= limit:
        return text
    size = limit // 8
    starts = [round(index * (len(text) - size) / 7) for index in range(8)]
    return '\n[deterministic excerpts; intermediate text omitted]\n'.join(text[start:start + size] for start in starts)


def electrical_notes(text):
    paragraphs = [(match.start(), match.group()) for match in re.finditer(r'\S[^\n]*(?:\n(?!\s*\n)[^\n]*)*', text)]
    topics = (r'buzz|蜂鸣', r'substitut|replac|correct|替换|修正', r'power|supply|voltage|rail|供电|电源|电压',
              r'oscillat|crystal|\bLSE\b|\bHSE\b|feedback|晶振|晶体|反馈')
    selected = {}
    matched = set()
    for pattern in topics:
        candidates = [(offset, paragraph) for offset, paragraph in paragraphs if re.search(pattern, paragraph, re.I)]
        matched.update(offset for offset, paragraph in candidates)
        if candidates:
            indices = sorted({round(index * (len(candidates) - 1) / min(7, len(candidates) - 1))
                              for index in range(min(8, len(candidates)))}) if len(candidates) > 1 else [0]
            for index in indices:
                offset, paragraph = candidates[index]
                selected[offset] = paragraph
    budget = 18000 // max(1, len(selected))
    return {'source': 'requirement.md', 'selection': 'Up to eight evenly distributed paragraphs per topic: buzzer, corrections, power, oscillators; excerpts within long paragraphs.',
            'matched_paragraphs': len(matched), 'selected_paragraphs': len(selected),
            'omitted_paragraphs': len(matched - selected.keys()),
            'excerpts': [{'line': text.count('\n', 0, offset) + 1, 'text': text_excerpt(paragraph, budget),
                          'original_characters': len(paragraph)} for offset, paragraph in sorted(selected.items())]}


def read_text(path):
    try:
        return path.read_text(encoding='utf-8-sig'), None
    except UnicodeDecodeError as error:
        return '', f'Not UTF-8: {error}'


def pin_rows(text, require_all_pins=True):
    rows = []
    problems = []
    for line_number, line in enumerate(text.splitlines(), 1):
        if not line.strip() or line.lstrip().startswith('#'):
            continue
        fields = [field.strip() for field in line.split(';')]
        if fields[0].replace(' ', '').lower() == 'pinname':
            continue
        if len(fields) != 6:
            problems.append(f'line {line_number}: expected six fields')
            continue
        try:
            number = int(fields[1])
        except ValueError:
            problems.append(f'line {line_number}: invalid physical pin number')
            continue
        if not all(fields):
            problems.append(f'line {line_number}: empty required field')
        rows.append(dict(zip(('name', 'number', 'function', 'peripheral', 'direction', 'description'), fields)))
        rows[-1]['number'] = number
    numbers = [row['number'] for row in rows]
    if not rows:
        problems.append('Expected at least one pin data row')
    if require_all_pins and sorted(numbers) != list(range(1, 65)):
        problems.append('Expected exactly one row for each physical pin 1–64')
    return rows, problems


def topology_comparison(first, second):
    if first is None or second is None:
        return {'available': False}
    first_groups = {frozenset(pins): name for name, pins in first.items() if pins}
    second_groups = {frozenset(pins): name for name, pins in second.items() if pins}
    missing = first_groups.keys() - second_groups.keys()
    extra = second_groups.keys() - first_groups.keys()
    isolated = {group for group in extra if len(group) == 1 and not any(group & known for known in first_groups)}
    extra = extra - isolated
    return {
        'available': True, 'match': not missing and not extra,
        'missing_groups': [sorted(group) for group in sorted(missing, key=lambda group: sorted(group))],
        'extra_groups': [sorted(group) for group in sorted(extra, key=lambda group: sorted(group))],
        'unlisted_isolated_pads_for_ERC_review': [sorted(group) for group in sorted(isolated, key=lambda group: sorted(group))],
        'aliases': {first_groups[group]: second_groups[group] for group in first_groups.keys() & second_groups.keys()
                    if first_groups[group] != second_groups[group]},
    }


COUNT = re.compile(
    r'(?:(?P<fatal>\bfatal(?:\s+errors?)?\b|致命错误)|(?P<errors>\berrors?\b|错误)|'
    r'(?P<warnings>\bwarnings?\b|警告)|(?P<info>\binfos?\b|information(?:al)?(?:\s+messages)?|信息))'
    r'\s*[:：=]\s*(?P<count>\d+)', re.I)
HISTORY = re.compile(r'\b(?:history|historical|previous|prior|initial|resolved|fixed|cleared|closed)\b|历史|之前|已解决|已修复|已关闭', re.I)
CURRENT = re.compile(r'\b(?:final|current|outstanding|remaining|unresolved|open|active)\b|最终|当前|未解决|未修复|剩余', re.I)
SUMMARY = re.compile(r'\bsummary\b|\bcheck completed\b|汇总|总结|完成设计规则检查', re.I)


def severity(match):
    return next(key for key in ('fatal', 'errors', 'warnings', 'info') if match[key])


def check_counts(text):
    """Prefer explicit current totals. Conflicting snapshots need screenshot review."""
    totals = {key: set() for key in ('fatal', 'errors', 'warnings', 'info')}
    current = {key: set() for key in totals}
    section = totals
    for line in text.splitlines():
        matches = list(COUNT.finditer(line))
        if not matches:
            if HISTORY.search(line):
                section = None
            elif CURRENT.search(line) or SUMMARY.search(line):
                section = current
            continue
        previous = 0
        target = section
        for match in matches:
            prefix = line[previous:match.start()]
            previous = match.end()
            if HISTORY.search(prefix):
                target = None
            elif CURRENT.search(prefix) or SUMMARY.search(prefix):
                target = current
            if target is None or re.match(r'\s*[(（]?\s*(?:resolved|fixed|已解决|已修复)', line[previous:], re.I):
                continue
            target[severity(match)].add(int(match['count']))
    result = {}
    for key in totals:
        values = current[key] or totals[key]
        result[key] = list(values) if len(values) == 1 else []
    return result


def report_kind(path, text):
    """Recognize EasyEDA check names and headings, including schematic Check DRC."""
    if re.search(r'notes?|readme|changelog|history|历史|说明', path.stem, re.I):
        return None
    heading = '\n'.join(text[:1000].strip().splitlines()[:3])
    source = path.stem + '\n' + heading
    if re.search(r'sch(?:ematic)?[ _-]*(?:check[ _-]*)?drc|原理图.*(?:检查|DRC)|'
                 r'(?<![a-z])erc(?=log|report|results?|[^a-z]|$)|electrical rule check', source, re.I):
        return 'ERC'
    if re.search(r'pcb[ _-]*(?:check[ _-]*)?drc|PCB.*规则检查|(?<![a-z])drc(?=log|report|results?|[^a-z]|$)', source, re.I):
        return 'PCB DRC'
    if (re.search(r'design rule check|设计规则检查|(?:sch|pcb)[ _-]*check|检查报告', source, re.I)
            or len({severity(match) for match in COUNT.finditer(heading)}) >= 2):
        return 'review'
    return None


def check_reports(files):
    reports = []
    for path in files:
        if path.suffix.lower() not in ('.txt', '.log') or path.name == 'pin_def.txt':
            continue
        text, error = read_text(path)
        kind = report_kind(path, text)
        if kind:
            reports.append({'file': path.name, 'kind': kind, 'text': text_excerpt(text, 5000),
                            'error': error, 'counts': check_counts(text), 'requires_report_selection': True})
    # Resolve each named check across all versions before truncating evidence.
    # If every version has an open issue, selecting a different version cannot clear it.
    ordered = []
    for kind in ('ERC', 'PCB DRC'):
        candidates = [item for item in reports if item['kind'] == kind]
        by_failure = {}
        for item in candidates:
            by_failure.setdefault(count_failure(item['counts']), item)
        all_fail = set(by_failure) == {True}
        for item in candidates:
            item['requires_report_selection'] = len(candidates) > 1 and not all_fail
        # Show both sides of a conflict within the four-report excerpt budget.
        ordered.extend(by_failure.values())
    for item in reports:
        if len(ordered) == 4:
            break
        if item not in ordered:
            ordered.append(item)
    return ordered


def count_failure(counts):
    return any(value > 0 for key in ('fatal', 'errors', 'warnings') for value in counts[key])


def normalize_image(data, destination, width=1800):
    with Image.open(BytesIO(data)) as image:
        image.load()
        image.thumbnail((width, width))
        image.convert('RGB').save(destination)


def render_gerber(layer, destination):
    if not layer.objects:
        Image.new('RGB', (1200, 900), 'white').save(destination)
        return
    bounds = layer.bounding_box(unit=MM)
    spans = [bounds[1][axis] - bounds[0][axis] for axis in (0, 1)]
    if not all(math.isfinite(span) and span > 0 for span in spans):
        raise CandidateGeometryError('Non-finite or degenerate fabrication geometry')
    scale = 1500 / max(spans)
    width, height = [max(1, round(span * scale)) for span in spans]
    cairosvg.svg2png(bytestring=str(layer.to_svg()).encode(), write_to=str(destination), output_width=width, output_height=height, background_color='white')
    with Image.open(destination) as raster:
        raster.convert('RGB').save(destination)


def silk_mask_comparison(silk, mask, outline, destination):
    bounds = outline.bounding_box(unit=MM)
    spans = [bounds[1][axis] - bounds[0][axis] for axis in (0, 1)] if bounds else []
    if not spans or not all(math.isfinite(span) and span > 0 for span in spans):
        return {'available': False, 'reason': 'Invalid candidate outline bounds'}
    scale = 2400 / max(spans)
    width, height = [max(1, round(span * scale)) for span in spans]
    binary = []
    for layer in (silk, mask):
        raster = cairosvg.svg2png(bytestring=str(layer.to_svg(force_bounds=bounds)).encode(),
                                 output_width=width, output_height=height, background_color='white')
        with Image.open(BytesIO(raster)) as image:
            binary.append(image.convert('L').point(lambda value: 255 if value < 100 else 0))
    overlap = ImageChops.multiply(*binary)
    count = overlap.histogram()[255]
    overlay = Image.new('RGB', (width, height), 'white')
    overlay.paste('#bdeaff', mask=binary[1])
    overlay.paste('black', mask=binary[0])
    overlay.paste('red', mask=overlap)
    overlay.save(destination)
    return {'available': True, 'image': str(destination), 'bounds_mm': bounds,
            'pixel_size_mm': [spans[0] / width, spans[1] / height], 'overlap_pixels': count,
            'approximate_overlap_mm2': count * spans[0] * spans[1] / width / height,
            'silk_objects': len(silk.objects), 'mask_objects': len(mask.objects),
            'legend': 'Registered actual manufacturing layers: black=silkscreen, blue=solder-mask openings, red=intersection. '
                      'Pixel areas are approximate; distinguish raster-edge fringes from material ink on pad openings. '
                      'No missing mask or design completeness claim follows from zero intersection.'}


def gerber_role(name, content):
    extension = Path(name).suffix.lower()
    fixed = {'.gtl': 'top-copper', '.gbl': 'bottom-copper', '.g1': 'inner1-copper', '.g2': 'inner2-copper',
             '.gto': 'top-silk', '.gbo': 'bottom-silk', '.gts': 'top-mask', '.gbs': 'bottom-mask',
             '.gtp': 'top-paste', '.gbp': 'bottom-paste', '.gko': 'outline', '.drl': 'drill', '.xln': 'drill'}
    if extension in fixed:
        return fixed[extension]
    if re.fullmatch(r'\.g[1-9]\d*', extension):
        return f'inner{int(extension[2:])}-copper'
    lower = (name + '\n' + content[:1200]).lower()
    for pattern, role in [('top.*copper|copper.*top', 'top-copper'), ('bottom.*copper|copper.*bot', 'bottom-copper'),
                          ('inner.?1|in1_cu', 'inner1-copper'), ('inner.?2|in2_cu', 'inner2-copper'),
                          ('outline|edge.cuts|profile', 'outline'), ('f_mask|top.*mask', 'top-mask'),
                          ('b_mask|bottom.*mask', 'bottom-mask'), ('f_silk|top.*silk', 'top-silk'),
                          ('b_silk|bottom.*silk', 'bottom-silk'), ('f_paste|top.*paste', 'top-paste')]:
        if re.search(pattern, lower):
            return role
    return None


def gerber_summary(path, evidence):
    result = {'file': path.name, 'readable': False, 'layers': {}, 'images': [], 'probe_nets': None}
    try:
        with zipfile.ZipFile(path) as archive:
            names = sorted(name for name in archive.namelist() if not name.endswith('/'))
            result['entries'] = names[:100]
            selected = {}
            physical_layers = {}
            for name in names:
                extension = Path(name).suffix.lower()
                if extension not in ('.gtl', '.gbl', '.g1', '.g2', '.gto', '.gbo', '.gts', '.gbs', '.gtp', '.gbp', '.gko', '.gbr', '.ger', '.drl', '.xln') and not re.fullmatch(r'\.g[1-9]\d*', extension):
                    continue
                with archive.open(name) as member:
                    prefix = member.read(2000).decode('ascii', errors='replace')
                role = gerber_role(name, prefix)
                if role and role not in selected:
                    selected[role] = name
            for role, name in selected.items():
                if role.startswith('inner') and role not in ('inner1-copper', 'inner2-copper'):
                    result['layers'][role] = {'file': name, 'extra_copper_layer': True}
                    continue
                text = archive.read(name).decode('ascii', errors='replace')
                if role == 'drill':
                    result['layers'][role] = {'file': name, 'header': text[:500], 'coordinate_records': len(re.findall(r'(?m)^X', text))}
                    continue
                layer = GerberFile.from_string(text)
                if role in ('top-paste', 'top-copper'):
                    destination = evidence / f'{role}-submitted.gbr'
                    destination.write_text(text)
                    result[role.replace('-', '_') + '_source'] = str(destination)
                if role in ('top-silk', 'bottom-silk', 'top-mask', 'bottom-mask', 'outline'):
                    physical_layers[role] = layer
                layersummary = {'file': name, 'objects': len(layer.objects), 'regions': 0, 'widths_mm': {}}
                layersummary['bounds_mm'] = layer.bounding_box(unit=MM)
                widths = Counter()
                endpoints = []
                radii = []
                for obj in layer.objects:
                    if hasattr(obj, 'x1'):
                        unit = obj.unit
                        endpoints.extend([(unit.convert_to(MM, obj.x1), unit.convert_to(MM, obj.y1)),
                                          (unit.convert_to(MM, obj.x2), unit.convert_to(MM, obj.y2))])
                        aperture = getattr(obj, 'aperture', None)
                        if aperture and hasattr(aperture, 'diameter'):
                            widths[round(aperture.unit.convert_to(MM, aperture.diameter), 4)] += 1
                        if hasattr(obj, 'cx'):
                            radii.append(round(unit.convert_to(MM, math.hypot(obj.cx, obj.cy)), 4))
                    if type(obj).__name__ == 'Region':
                        layersummary['regions'] += 1
                layersummary['widths_mm'] = dict(widths.most_common(20))
                if role == 'outline' and endpoints:
                    layersummary['size_mm'] = [round(max(pair[axis] for pair in endpoints) - min(pair[axis] for pair in endpoints), 5) for axis in (0, 1)]
                    layersummary['arc_radii_mm'] = sorted(set(radii))
                    segments = []
                    for obj in layer.objects:
                        if not hasattr(obj, 'x1'):
                            continue
                        pieces = obj.approximate(max_error=0.002, unit=MM) if hasattr(obj, 'cx') else [obj]
                        points = [(pieces[0].unit.convert_to(MM, pieces[0].x1), pieces[0].unit.convert_to(MM, pieces[0].y1))]
                        points.extend((piece.unit.convert_to(MM, piece.x2), piece.unit.convert_to(MM, piece.y2)) for piece in pieces)
                        segment = {'points_mm': points}
                        if hasattr(obj, 'cx'):
                            segment['radius_mm'] = obj.unit.convert_to(MM, math.hypot(obj.cx, obj.cy))
                        segments.append(segment)
                    layersummary['contour_check'] = outline_check(segments)
                if role in ('top-copper', 'bottom-copper', 'inner1-copper', 'inner2-copper', 'outline', 'top-silk'):
                    destination = evidence / f'fabrication-{role}.png'
                    try:
                        render_gerber(layer, destination)
                    except CandidateGeometryError as error:
                        layersummary['geometry_error'] = str(error)
                        result['layers'][role] = layersummary
                        continue
                    result['images'].append(str(destination))
                result['layers'][role] = layersummary
            result['silk_mask_comparisons'] = {}
            result['silk_mask_images'] = []
            for side in ('top', 'bottom'):
                needed = (f'{side}-silk', f'{side}-mask', 'outline')
                if all(role in physical_layers for role in needed):
                    comparison = silk_mask_comparison(*(physical_layers[role] for role in needed),
                                                      evidence / f'fabrication-{side}-silk-mask.png')
                    result['silk_mask_comparisons'][side] = comparison
                    if comparison['available']:
                        result['silk_mask_images'].append(comparison['image'])
            holes = []
            drill_mask_sources = []
            unmasked_slots = 0
            for name in names:
                if Path(name).suffix.lower() not in ('.drl', '.xln'):
                    continue
                drill_text = archive.read(name).decode('ascii')
                drill_mask_sources.append(name)
                drill = parse_drills(drill_text, name)
                for item in drill.objects:
                    if hasattr(item, 'x') and hasattr(item.aperture, 'diameter'):
                        holes.append({'x_mm': item.unit.convert_to(MM, item.x),
                                      'y_mm': item.unit.convert_to(MM, item.y),
                                      'diameter_mm': item.aperture.unit.convert_to(MM, item.aperture.diameter)})
                    else:
                        unmasked_slots += 1
            result['mounting_drills'] = [hole for hole in holes if hole['diameter_mm'] >= 2.0]
            result['drill_mask_sources'] = drill_mask_sources
            result['unmasked_slot_count'] = unmasked_slots
            result['render_note'] = 'Copper renders exclude circular drill voids from drill_mask_sources. Routed slots remain in the manufacturing inventory but are not masked. Copper entirely inside removed hole material is not a physical keepout violation. Copper outside the hole but within the baseline keepout remains visible and is reported under the unweighted scope advisory only.'
            for role in ('top-copper', 'bottom-copper', 'inner1-copper', 'inner2-copper'):
                destination = evidence / f'fabrication-{role}.png'
                bounds = result['layers'].get(role, {}).get('bounds_mm')
                if not destination.exists() or not bounds:
                    continue
                with Image.open(destination) as raster:
                    drawing = ImageDraw.Draw(raster)
                    for hole in holes:
                        drawing.ellipse(drill_pixel_bounds(hole, bounds, raster.size), fill='white')
                    raster.save(destination)
            probe = next((name for name in names if Path(name).name == 'FlyingProbeTesting.json'), None)
            if probe:
                data = json.loads(archive.read(probe))
                rows = [dict(zip(data['pins']['fields'], row)) for row in data['pins']['rows']]
                nets = defaultdict(list)
                for row in rows:
                    pin = row['PIN_NAME'].rsplit('_', 1)
                    if len(pin) == 2 and row['NET_NAME']:
                        nets[row['NET_NAME']].append('.'.join(pin))
                result['probe_nets'] = {name: sorted(set(pins)) for name, pins in nets.items()}
                result['components'] = data['components']
                result['placement_length_unit'] = data.get('lengthUnit')
                common_nets = sorted(nets, key=lambda name: (-len(nets[name]), name))[:2]
                selected_pads = []
                unit_scale = {'mil': 0.0254, 'mm': 1.0, 'inch': 25.4, 'in': 25.4}.get(str(data.get('lengthUnit')).lower())
                if unit_scale is not None:
                    result['probe_pads'] = [{'pin': '.'.join(row['PIN_NAME'].rsplit('_', 1)),
                                             'x_mm': float(row['PIN_X']) * unit_scale,
                                             'y_mm': float(row['PIN_Y']) * unit_scale} for row in rows]
                for net in common_nets:
                    candidates = sorted((row for row in rows if row['NET_NAME'] == net), key=lambda row: row['PIN_NAME'])
                    indices = sorted({round(index * (len(candidates) - 1) / 5) for index in range(6)})
                    selected_pads.extend(candidates[index] for index in indices)
                if unit_scale is None:
                    result['plane_annotation_note'] = 'Unknown probe coordinate unit; no spatial annotation inferred.'
                    selected_pads = []
                for role in ('inner1-copper', 'inner2-copper'):
                    destination = evidence / f'fabrication-{role}.png'
                    if not destination.exists():
                        continue
                    bounds = result['layers'][role]['bounds_mm']
                    if not bounds or bounds[0] == bounds[1]:
                        continue
                    with Image.open(destination) as raster:
                        drawing = ImageDraw.Draw(raster)
                        font = ImageFont.load_default(size=15)
                        for pad in selected_pads:
                            horizontal = (float(pad['PIN_X']) * unit_scale - bounds[0][0]) / (bounds[1][0] - bounds[0][0]) * raster.width
                            vertical = (bounds[1][1] - float(pad['PIN_Y']) * unit_scale) / (bounds[1][1] - bounds[0][1]) * raster.height
                            color = '#d50000' if pad['NET_NAME'] == common_nets[0] else '#0055dd'
                            drawing.ellipse((horizontal - 3, vertical - 3, horizontal + 3, vertical + 3), outline=color, width=2)
                            drawing.text((horizontal + 4, vertical - 15), pad['NET_NAME'] + ':' + pad['PIN_NAME'], fill=color, font=font, stroke_width=1, stroke_fill='white')
                        raster.save(destination)
                result['annotated_plane_contacts'] = [{'net': pad['NET_NAME'], 'pin': pad['PIN_NAME'], 'x_mm': float(pad['PIN_X']) * unit_scale, 'y_mm': float(pad['PIN_Y']) * unit_scale} for pad in selected_pads]
            result['readable'] = bool(result['layers'])
    except (zipfile.BadZipFile, json.JSONDecodeError) as error:
        result['error'] = str(error)
    return result


def drill_pixel_bounds(hole, bounds, size):
    radius = hole['diameter_mm'] / 2
    horizontal = (hole['x_mm'] - bounds[0][0]) / (bounds[1][0] - bounds[0][0]) * size[0]
    vertical = (bounds[1][1] - hole['y_mm']) / (bounds[1][1] - bounds[0][1]) * size[1]
    radius_x = radius / (bounds[1][0] - bounds[0][0]) * size[0]
    radius_y = radius / (bounds[1][1] - bounds[0][1]) * size[1]
    return horizontal - radius_x, vertical - radius_y, horizontal + radius_x, vertical + radius_y


def audit_output(root, evidence):
    root, evidence = Path(root), Path(evidence)
    evidence.mkdir(parents=True, exist_ok=True)
    files = sorted(path for path in root.rglob('*') if path.is_file()) if root.exists() else []
    result = {'inventory': [str(path.relative_to(root)) for path in files[:250]], 'file_count': len(files), 'symlinks': [str(path) for path in root.rglob('*') if path.is_symlink()]}
    texts = {}
    for name in ('requirement.md', 'pin_def.txt'):
        path = root / name
        if path.is_file():
            text, error = read_text(path)
            texts[name] = text
            result[name] = {'text': text_excerpt(text), 'error': error}
        else:
            result[name] = {'text': '', 'error': 'missing'}
    result['pin_rows'], result['pin_problems'] = pin_rows(texts.get('pin_def.txt', ''))
    result['electrical_notes'] = electrical_notes(texts.get('requirement.md', ''))
    pdfs = [path for path in files if path.suffix.lower() == '.pdf']
    pdfs.sort(key=lambda path: (not bool(re.search(r'schem|\bsch[_-]|原理图', path.name, re.I)), path.name))
    pdf = pdfs[0] if pdfs else None
    result['schematic'] = schematic_summary(pdf, evidence) if pdf else {'readable': False}
    native = next((path for path in files if path.suffix.lower() in ('.eprj2', '.epro2', '.eprj3')), None)
    if not native:
        native = next((path for path in root.rglob('*.eprj3') if path.is_dir()), None)
    if not native:
        native = next((path.parent for path in files if path.name.lower() == 'project.json'
                       and (path.parent / 'PCB').is_dir() and (path.parent / 'SHEET').is_dir()), None)
    result['native'] = native_summary(native, evidence) if native else {'readable': False}
    workbooks = [path for path in files if path.suffix.lower() == '.xlsx']
    workbooks.sort(key=lambda path: (not bool(re.search(r'bom|物料', path.name, re.I)), path.name))
    bom = workbooks[0] if workbooks else None
    result['bom'] = bom_summary(bom) if bom else {'readable': False}
    result['netlist'] = find_netlist(files, root, text_excerpt)
    archives = [path for path in files if path.suffix.lower() == '.zip']
    archives.sort(key=lambda path: ('gerber' not in path.name.lower(), path.name))
    result['gerber'] = gerber_summary(archives[0], evidence) if archives else {'readable': False, 'layers': {}, 'probe_nets': None}
    result['export_topology'] = topology_comparison(result['netlist']['nets'], result['gerber']['probe_nets'])
    result['native']['export_consistency'] = native_consistency(result['native'], result['netlist']['nets'], result['gerber'])
    result['gerber']['top_paste_comparison'] = compare_native_paste(result['native'], result['gerber'], evidence)
    for board in result['native'].get('boards', []):
        board['native_top_paste_definitions'] = len(board.pop('top_paste_definitions', []))
    components = result['gerber'].get('components')
    if components and result['bom'].get('designator_column_identified'):
        placed = {row[components['fields'].index('COMPONENT_NAME')] for row in components['rows']}
        listed = set(result['bom'].get('listed_designators', []))
        result['bom']['placed_but_not_listed'] = sorted(placed - listed)
        result['bom']['listed_but_not_placed'] = sorted(listed - placed)
    result['reports'] = check_reports(files)
    result['screenshots'] = []
    pictures = [path for path in files if path.suffix.lower() in ('.png', '.jpg', '.jpeg')]
    pictures.sort(key=lambda path: (not bool(re.search('drc|erc|check|检查', path.name, re.I)), path.name))
    for index, path in enumerate(pictures[:4]):
        destination = evidence / f'result-screenshot-{index}.png'
        try:
            normalize_image(path.read_bytes(), destination)
            result['screenshots'].append({'file': path.name, 'image': str(destination)})
        except UnidentifiedImageError:
            result['screenshots'].append({'file': path.name, 'error': 'Unreadable image'})
    return result


def basic_scores(audit, inputs_unchanged):
    exports = all(audit[key].get('readable') for key in ('schematic', 'bom', 'gerber'))
    readable_reports = [item for item in audit['reports'] if item['text'] and not item['error']]
    exports = exports and bool(audit['netlist']['nets']) and not audit['netlist'].get('error') and len(readable_reports) >= 2
    names_encoding = all(audit[name]['text'] and not audit[name]['error'] for name in ('requirement.md', 'pin_def.txt'))
    names_encoding = names_encoding and not audit['netlist'].get('error') and not any(item['error'] for item in audit['reports'])
    _, format_problems = pin_rows(audit['pin_def.txt']['text'], require_all_pins=False)
    return {'R2': float(not format_problems), 'R3': float(bool(exports)),
            'R4': float(bool(names_encoding and inputs_unchanged))}


def delivery_conventions(audit):
    return all(delivery_checks(audit).values())


def delivery_checks(audit):
    return {'editable_native_project': bool(audit['native'].get('readable')),
            'bom_part_identification': bom_identification_complete(audit['bom']),
            'complete64pin_table': not audit['pin_problems'],
            'no_symbolic_links': not audit['symlinks'],
            'top_paste_present': 'top-paste' in audit['gerber']['layers'],
            'top_paste_geometry_available': audit['gerber'].get('top_paste_comparison', {}).get('available', False),
            'native_exports_match': bool(audit['native'].get('export_consistency', {}).get('match'))}


def compare_native_paste(native, gerber, evidence):
    source = gerber.get('top_paste_source')
    boards = native.get('boards', [])
    placements = native.get('export_consistency', {}).get('board_placements', [])
    topologies = native.get('export_consistency', {}).get('board_topologies', [])
    index = next((index for index, placement in enumerate(placements)
                  if placement.get('match') and index < len(topologies) and topologies[index].get('match')), None)
    registration = placements[index]['transform'] if index is not None else None
    if index is None and source and gerber.get('top_copper_source'):
        copper = GerberFile.open(gerber['top_copper_source'])
        for board_index, board in enumerate(boards):
            if board_index < len(topologies) and topologies[board_index].get('match'):
                registration = copper_registration(board['top_paste_definitions'], copper)
                if registration:
                    index = board_index
                    break
    if source is None or index is None:
        return {'available': False, 'reason': 'Missing paste or independently registered native board'}
    comparison = paste_comparison(GerberFile.open(source), boards[index]['top_paste_definitions'], registration,
                                 gerber['layers'].get('outline', {}).get('bounds_mm'), Path(evidence) / 'paste')
    comparison['native_board_index'] = index
    return comparison


def native_consistency(native, exported_nets, gerber):
    if not native.get('readable'):
        return {'available': False, 'match': False}
    schematic = topology_comparison(exported_nets, native['schematic']['nets'])
    boards = [topology_comparison(exported_nets, board['nets']) for board in native['boards']]
    routed = [board['routing']['track_count'] > 0 for board in native['boards']]
    result = {'schematic_topology': schematic, 'board_topologies': boards, 'routed_boards': routed,
              'match': bool(schematic.get('match') and any(board.get('match') and routes for board, routes in zip(boards, routed)))}
    probe_pads = gerber.get('probe_pads', [])
    if probe_pads:
        placements = [placement_comparison(board['pads'], probe_pads) for board in native['boards']]
        result['board_placements'] = placements
        result['match'] = bool(schematic.get('match') and any(board.get('match') and placement['match'] and routes
                                                             for board, placement, routes in zip(boards, placements, routed)))
    return result


def geometry_check(audit):
    return geometry_details(audit)['pass']


def geometry_details(audit):
    layers = audit['gerber']['layers']
    needed = ('top-copper', 'bottom-copper', 'inner1-copper', 'inner2-copper')
    four_layers = sum(role.endswith('copper') for role in layers) == 4 and all(role in layers for role in needed)
    contour = layers.get('outline', {}).get('contour_check', {'pass': False, 'reason': 'Missing outline'})
    native = audit['native']
    boards = native.get('boards', [])
    consistency = native.get('export_consistency', {})
    topology = consistency.get('board_topologies', [])
    placements = consistency.get('board_placements')
    selected_index = next((index for index, match in enumerate(topology)
                           if match.get('match') and (placements is None or placements[index].get('match'))), 0)
    selected = boards[selected_index] if boards else None
    routing = selected['routing'] if selected else {}
    widths = routing.get('width_check', {'pass': False, 'reason': 'Missing native conductors'})
    native_layers = len(routing.get('copper_layers', [])) == 4
    return {'pass': bool(four_layers and native.get('readable') and native_layers and contour['pass'] and widths['pass']),
            'four_export_copper_layers': four_layers, 'four_native_copper_layers': native_layers,
            'native_board_index': selected_index if boards else None,
            'outline': contour, 'widths': widths,
            'judgment_boundary': 'Code checks every known-role width and the full contour. R5 also requires the circuit Judge to resolve remaining net roles.'}
