from collections import Counter
from io import BytesIO
import hashlib
import json
import math
from pathlib import Path

import cairosvg
from PIL import Image, ImageChops, ImageDraw, ImageFilter
from gerbonara.utils import MM


PASTE_RULE = (
    'Top paste must describe the submitted final native PCB, not merely exist. Use top-paste-comparison.json and '
    'its registered overlay/detail images. Cyan is native expected paste, black is actual paste over expected, '
    'red is actual paste outside the nominal native aperture. Registration comes from independent copper/pad '
    'anchors, never from fitting paste. Missing required apertures, off-pad deposits, wrong pad sizes/shapes or '
    'stale layouts fail delivery only. Native suppressed paste, bottom-only and through-hole pads do not '
    'automatically require paste. Accept sensible reduction, rounded corners, splitting/windowing and equivalent '
    'Gerber regions/strokes/flashes when they still serve the actual pads. Coverage and centroid discrepancies '
    'are diagnostic, NOT fixed acceptance thresholds; window webs and reduced paste area alone do not fail. '
    'Inspect the worst-difference details, not only aggregate area or counts. No oracle geometry is used.'
)


def native_paste(document, documents, components):
    from native import records
    defaults = {}
    selectors = {}
    for header, value in records(document, 'RULE'):
        identity = json.loads(header['id'])
        if len(identity) > 2 and identity[1] == 'PASTE':
            defaults[identity[2]] = value['ruleContext']
            if value.get('ruleState') == 'DEFAULT':
                defaults['default'] = value['ruleContext']
    for header, value in records(document, 'RULE_SELECTOR'):
        identity = json.loads(header['id'])
        if len(identity) > 1 and isinstance(identity[1], list) and identity[1][0] == 'NET':
            selectors[identity[1][1]] = value.get('ruleKeyValue', {}).get('PASTE')
    nets = {}
    for header, value in records(document, 'PAD_NET'):
        identity = json.loads(header['id'])
        nets[(str(identity[1]), str(identity[3]))] = value.get('padNet')
    result = []
    sources = [(document, {'id': '', 'x': 0, 'y': 0, 'angle': 0, 'layerId': 1, 'attributes': {}})]
    sources.extend((documents[str(component['attributes']['Footprint'])], component) for component in components
                   if str(component['attributes'].get('Footprint')) in documents)
    for source, component in sources:
        bottom = component.get('layerId') == 2
        for header, pad in records(source, 'PAD'):
            layer = component.get('layerIdReplacements', {}).get(str(pad['layerId']), pad['layerId'])
            if layer != (2 if bottom else 1):
                continue
            shape = next((item['pad'] for item in pad.get('specialPad', [])
                          if item['startLayer'] == layer or item['endLayer'] == layer), pad['defaultPad'])
            net = nets.get((str(component['id']), str(header['id'])), pad.get('netName'))
            rule = defaults.get(selectors.get(net), defaults.get('default', {}))
            expansion = pad.get('bottomPasteExpansion' if bottom else 'topPasteExpansion')
            if expansion is None:
                key = ('testPoint' if pad.get('padType') in ('TEST', 'MARKER', 1, 2) else 'pad') + ('BotExpan' if bottom else 'TopExpan')
                expansion = rule.get(key, -1000 if pad.get('padType') in ('TEST', 'MARKER', 1, 2) else 0)
                expansion *= {'mm': 1, 'mil': 0.0254, 'inch': 25.4}.get(rule.get('unit', 'mil'), 0.0254)
            else:
                expansion *= 0.0254
            angle = math.radians(pad.get('padAngle') or 0)
            offset_x, offset_y = pad.get('padOffsetX', 0), pad.get('padOffsetY', 0)
            center = [pad['centerX'] + offset_x * math.cos(angle) - offset_y * math.sin(angle),
                      pad['centerY'] + offset_x * math.sin(angle) + offset_y * math.cos(angle)]
            result.append({'id': f"{component['attributes'].get('Designator', 'PAD')}.{pad.get('num', '')}:{header['id']}",
                           'shape': shape, 'center_mil': center,
                           'pad_angle': pad.get('padAngle') or 0, 'component_mil': [component['x'], component['y']],
                           'component_angle': component.get('angle') or 0, 'bottom_component': bottom,
                           'expansion_mm': expansion, 'pad_function': pad.get('padType'), 'net': net})
        for header, value in source['records'].values():
            if isinstance(value, dict) and header['type'] not in ('LAYER', 'PAD') and value.get('layerId') == (8 if bottom else 7):
                result.append({'id': f"{component['attributes'].get('Designator', 'PCB')}:{header['id']}",
                               'primitive': header['type'], 'definition': value,
                               'component_mil': [component['x'], component['y']], 'component_angle': component.get('angle') or 0,
                               'bottom_component': bottom, 'expansion_mm': 0})
    return result


def polygon_svg(path):
    if path[0] == 'CIRCLE':
        return f'<circle cx="{path[1]}" cy="{path[2]}" r="{path[3]}"/>'
    if path[0] == 'R':
        return (f'<rect x="{path[1]}" y="{path[2] - path[4]}" width="{path[3]}" height="{path[4]}" '
                f'rx="{path[6]}" transform="rotate({path[5]} {path[1]} {path[2]})"/>')
    horizontal, vertical = path[:2]
    commands = [f'M {horizontal} {vertical}']
    index, command = 2, 'L'
    while index < len(path):
        if isinstance(path[index], str):
            command = path[index]
            index += 1
        if command == 'L':
            horizontal, vertical = path[index:index + 2]
            commands.append(f'L {horizontal} {vertical}')
            index += 2
        elif command == 'C':
            values = path[index:index + 6]
            commands.append('C ' + ' '.join(map(str, values)))
            horizontal, vertical = values[-2:]
            index += 6
        elif command in ('ARC', 'CARC'):
            angle, end_x, end_y = path[index:index + 3]
            if abs(angle) < 1e-8:
                commands.append(f'L {end_x} {end_y}')
            else:
                radius = math.hypot(end_x - horizontal, end_y - vertical) / (2 * abs(math.sin(math.radians(angle) / 2)))
                commands.append(f'A {radius} {radius} 0 {int(abs(angle) > 180)} {int(angle > 0)} {end_x} {end_y}')
            horizontal, vertical = end_x, end_y
            index += 3
        else:
            raise ValueError(f'Unsupported native paste path command: {command}')
    return '<path d="' + ' '.join(commands) + ' Z"/>'


def shape_svg(item):
    if 'primitive' in item:
        definition = item['definition']
        kind = item['primitive']
        if kind in ('FILL', 'REGION'):
            paths = definition['path']
            paths = paths if isinstance(paths[0], list) else [paths]
            return ''.join(polygon_svg(path) for path in paths)
        if kind == 'POLY':
            return f'<g fill="none" stroke="black" stroke-width="{definition["width"]}">{polygon_svg(definition["path"])}</g>'
        if kind == 'LINE':
            return (f'<path d="M {definition["startX"]} {definition["startY"]} L {definition["endX"]} {definition["endY"]}" '
                    f'fill="none" stroke="black" stroke-linecap="round" stroke-width="{definition["width"]}"/>')
        raise ValueError(f'Unsupported native paste primitive: {kind}')
    shape = item['shape']
    if shape['padType'] == 'POLYGON':
        return polygon_svg(shape['path'])
    width, height = shape['width'], shape['height']
    if shape['padType'] == 'ELLIPSE':
        return f'<ellipse rx="{width / 2}" ry="{height / 2}"/>'
    if shape['padType'] in ('RECT', 'OVAL', 'ROUND'):
        radius = min(width, height) / 2 if shape['padType'] != 'RECT' else shape.get('radius', 0)
        return f'<rect x="{-width / 2}" y="{-height / 2}" width="{width}" height="{height}" rx="{radius}"/>'
    raise ValueError(f'Unsupported native paste shape: {shape["padType"]}')


def registered_point(position, registration):
    horizontal = position[0] - registration['source_center_mm'][0]
    vertical = (position[1] - registration['source_center_mm'][1]) * registration['reflection']
    cosine, sine = math.cos(registration['angle_radians']), math.sin(registration['angle_radians'])
    return (horizontal * cosine - vertical * sine + registration['target_center_mm'][0],
            horizontal * sine + vertical * cosine + registration['target_center_mm'][1])


def copper_registration(items, copper):
    identity = {'source_center_mm': [0, 0], 'target_center_mm': [0, 0], 'angle_radians': 0, 'reflection': 1}
    centers = []
    for item in items:
        if 'shape' in item:
            bounds = item_bounds(item, identity)
            centers.append(tuple((bounds[0][axis] + bounds[1][axis]) / 2 for axis in (0, 1)))
    centers = sorted(set(centers))
    targets = sorted({(obj.unit.convert_to(MM, obj.x), obj.unit.convert_to(MM, obj.y)) for obj in copper.objects
                      if type(obj).__name__ == 'Flash'})
    if len(centers) < 2 or len(targets) < 2:
        return None
    tolerance = 0.025
    buckets = {}
    for point in targets:
        key = tuple(math.floor(value / tolerance) for value in point)
        buckets.setdefault(key, []).append(point)
    def matched(point):
        cell = tuple(math.floor(value / tolerance) for value in point)
        return any(math.dist(point, target) <= tolerance for offset_x in (-1, 0, 1) for offset_y in (-1, 0, 1)
                   for target in buckets.get((cell[0] + offset_x, cell[1] + offset_y), []))
    if all(matched(point) for point in centers):
        return {**identity, 'basis': 'Independent top-copper flash centers; identity verified'}
    first = centers[0]
    second = max(centers, key=lambda point: math.dist(first, point))
    distance = math.dist(first, second)
    sampled = [centers[round(index * (len(centers) - 1) / 15)] for index in range(16)]
    for target_first in targets:
        for target_second in targets:
            if abs(math.dist(target_first, target_second) - distance) > 2 * tolerance:
                continue
            for reflection in (1, -1):
                angle = math.atan2(target_second[1] - target_first[1], target_second[0] - target_first[0]) - math.atan2(reflection * (second[1] - first[1]), second[0] - first[0])
                registration = {'source_center_mm': first, 'target_center_mm': target_first,
                                'angle_radians': angle, 'reflection': reflection}
                if all(matched(registered_point(point, registration)) for point in sampled) and all(matched(registered_point(point, registration)) for point in centers):
                    return {**registration, 'basis': 'Independent top-copper flash centers; all native top-pad centers verified'}
    return None


def item_svg(item, registration):
    cosine, sine = math.cos(registration['angle_radians']), math.sin(registration['angle_radians'])
    reflection = registration['reflection']
    origin = registered_point((0, 0), registration)
    matrix = f'matrix({cosine} {sine} {-sine * reflection} {cosine * reflection} {origin[0]} {origin[1]})'
    center = item.get('center_mil', [0, 0])
    component = item['component_mil']
    return (f'<g transform="{matrix} scale(0.0254) translate({component[0]} {component[1]}) '
            f'rotate({item["component_angle"]}) scale({-1 if item["bottom_component"] else 1} 1) '
            f'translate({center[0]} {center[1]}) rotate({item.get("pad_angle", 0)})">{shape_svg(item)}</g>')


def item_bounds(item, registration):
    shape = item.get('shape', {})
    if 'width' in shape and 'height' in shape:
        radius = math.hypot(shape['width'], shape['height']) / 2
    else:
        def numbers(value):
            if isinstance(value, (list, tuple)):
                return sum(numbers(part) for part in value)
            if isinstance(value, dict):
                return sum(numbers(part) for part in value.values())
            return abs(value) if type(value) in (int, float) else 0
        radius = numbers(shape or item['definition'])
    horizontal, vertical = item.get('center_mil', [0, 0])
    if item['bottom_component']:
        horizontal = -horizontal
    angle = math.radians(item['component_angle'])
    center = registered_point(((horizontal * math.cos(angle) - vertical * math.sin(angle) + item['component_mil'][0]) * 0.0254,
                               (horizontal * math.sin(angle) + vertical * math.cos(angle) + item['component_mil'][1]) * 0.0254), registration)
    radius = radius * 0.0254 + max(0, item['expansion_mm']) + 0.05
    return ((center[0] - radius, center[1] - radius), (center[0] + radius, center[1] + radius))


def raster_svg(content, bounds, size):
    (left, bottom), (right, top) = bounds
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="{left} {-top} {right-left} {top-bottom}">'
           f'<g transform="scale(1 -1)" fill="black">{content}</g></svg>')
    rendered = cairosvg.svg2png(bytestring=svg.encode(), output_width=size[0], output_height=size[1])
    return Image.open(BytesIO(rendered)).convert('RGBA').getchannel('A').point(lambda pixel: 255 if pixel >= 128 else 0)


def pixel_count(image):
    return image.histogram()[255]


def paste_comparison(layer, items, registration, bounds, evidence):
    evidence = Path(evidence)
    evidence.mkdir(parents=True, exist_ok=True)
    if not bounds or not registration:
        return {'available': False, 'reason': 'Missing independent native/export registration or outline'}
    outline_bounds = bounds
    actual_bounds = layer.bounding_box(unit=MM)
    if actual_bounds:
        bounds = (tuple(min(bounds[0][axis], actual_bounds[0][axis]) for axis in (0, 1)),
                  tuple(max(bounds[1][axis], actual_bounds[1][axis]) for axis in (0, 1)))
    width, height = bounds[1][0] - bounds[0][0], bounds[1][1] - bounds[0][1]
    if not all(math.isfinite(value) and value > 0 for value in (width, height)):
        return {'available': False, 'reason': 'Invalid exported outline bounds'}
    scale = min(120, 6000 / max(width, height))
    size = (round(width * scale), round(height * scale))
    svg = str(layer.to_svg(force_bounds=bounds, fg='black', bg='white'))
    (evidence / 'top-paste-actual.svg').write_text(svg)
    (evidence / 'top-paste-native.json').write_text(json.dumps({'items': items, 'registration': registration}))
    actual = Image.open(BytesIO(cairosvg.svg2png(bytestring=svg.encode(), output_width=size[0], output_height=size[1], background_color='white'))).convert('L').point(lambda pixel: 255 if pixel < 128 else 0)
    expected = Image.new('L', size)
    findings = []
    suppressed = 0
    for item in items:
        shape = item.get('shape', {})
        if 'width' in shape and min(shape['width'], shape['height']) * 0.0254 + 2 * item['expansion_mm'] <= 0:
            suppressed += 1
            continue
        content = item_svg(item, registration)
        local = item_bounds(item, registration)
        box = (max(0, math.floor((local[0][0] - bounds[0][0]) * scale)),
               max(0, math.floor((bounds[1][1] - local[1][1]) * scale)),
               min(size[0], math.ceil((local[1][0] - bounds[0][0]) * scale)),
               min(size[1], math.ceil((bounds[1][1] - local[0][1]) * scale)))
        if box[2] <= box[0] or box[3] <= box[1]:
            findings.append({'id': item['id'], 'box_px': (0, 0, 1, 1), 'native_area_mm2': None,
                             'covered_fraction': 0, 'difference_fraction': 1, 'missing': True})
            continue
        local = ((bounds[0][0] + box[0] / scale, bounds[1][1] - box[3] / scale),
                 (bounds[0][0] + box[2] / scale, bounds[1][1] - box[1] / scale))
        native = raster_svg(content, local, (box[2] - box[0], box[3] - box[1]))
        radius = round(abs(item['expansion_mm']) * scale)
        if radius:
            native = native.filter((ImageFilter.MaxFilter if item['expansion_mm'] > 0 else ImageFilter.MinFilter)(2 * radius + 1))
        area = pixel_count(native)
        if not area:
            suppressed += 1
            continue
        expected.paste(ImageChops.lighter(expected.crop(box), native), box)
        aperture = actual.crop(box)
        overlap = ImageChops.multiply(native, aperture)
        covered = pixel_count(overlap)
        findings.append({'id': item['id'], 'box_px': box, 'native_area_mm2': round(area / scale**2, 5),
                         'covered_fraction': round(covered / area, 5),
                         'difference_fraction': round(1 - covered / area, 5),
                         'missing': covered == 0})
    margin = max(1, math.ceil(0.02 * scale))
    outside = ImageChops.subtract(actual, expected.filter(ImageFilter.MaxFilter(2 * margin + 1)))
    for item in findings:
        area = item['native_area_mm2']
        item['nearby_off_pad_mm2'] = round(pixel_count(outside.crop(item['box_px'])) / scale**2, 5)
        if area:
            item['difference_fraction'] += item['nearby_off_pad_mm2'] / area
    overlay = Image.new('RGB', size, 'white')
    overlay.paste('#55ccff', mask=expected)
    overlay.paste('red', mask=actual)
    overlay.paste('black', mask=ImageChops.multiply(actual, expected))
    image_path = evidence / 'top-paste-overlay.png'
    overlay.resize((round(size[0] * 2400 / max(size)), round(size[1] * 2400 / max(size)))).save(image_path)
    ranked = sorted(findings, key=lambda item: (-item['missing'], -item['difference_fraction'], item['id']))
    details = Image.new('RGB', (1600, 1200), 'white')
    drawing = ImageDraw.Draw(details)
    boxes = [(item['id'], item['box_px']) for item in ranked[:11]]
    if outside.getbbox():
        boxes.append(('Outside nominal paste + 0.02mm', outside.getbbox()))
    for index, (label, box) in enumerate(boxes):
        tile = overlay.crop((max(0, box[0]-12), max(0, box[1]-12), min(size[0], box[2]+12), min(size[1], box[3]+12)))
        zoom = min(390 / tile.width, 340 / tile.height)
        tile = tile.resize((max(1, round(tile.width * zoom)), max(1, round(tile.height * zoom))), Image.Resampling.NEAREST)
        horizontal, vertical = (index % 4) * 400, (index // 4) * 400
        details.paste(tile, (horizontal, vertical + 40))
        drawing.text((horizontal + 4, vertical + 4), label[:58], fill='black')
    detail_path = evidence / 'top-paste-details.png'
    details.save(detail_path)
    (evidence / 'top-paste-pad-metrics.json').write_text(json.dumps(findings, indent=2))
    actual.save(evidence / 'top-paste-raster.png')
    return {'available': True, 'expected_apertures': len(findings), 'suppressed_apertures': suppressed,
            'missing_count': sum(item['missing'] for item in findings),
            'outside_native_with_0_02mm_margin_mm2': round(pixel_count(outside) / scale**2, 5),
            'actual_area_mm2': round(pixel_count(actual) / scale**2, 5),
            'coverage_histogram': dict(Counter('missing' if item['missing'] else 'below_90_percent' if item['covered_fraction'] < 0.9 else '90_to_100_percent' for item in findings)),
            'worst_pad_findings': ranked[:24], 'other_pad_findings': max(0, len(ranked)-24),
            'registration': registration, 'pixel_mm': 1 / scale,
            'outline_bounds_mm': outline_bounds, 'actual_bounds_mm': actual_bounds,
            'actual_geometry_sha256': hashlib.sha256(svg.encode()).hexdigest(),
            'images': [str(image_path), str(detail_path)],
            'selection': 'All native apertures measured; 24 largest per-pad differences and 11 worst crops plus off-pad overview. No coverage threshold veto.',
            'judgment_rule': PASTE_RULE}
