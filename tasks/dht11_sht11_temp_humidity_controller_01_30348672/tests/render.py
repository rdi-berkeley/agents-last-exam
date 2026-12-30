import io
import math
from pathlib import Path

import cairosvg
from gerbonara.graphic_objects import Arc, Line
from gerbonara.utils import MM
from PIL import Image, ImageChops, ImageDraw, ImageFont
from shapely import affinity
from shapely.geometry import MultiPoint

from geometry import copper_shapes
from production import copper_findings
from outline import assemble_outline, board_outline, mounting_shapes, outline_bounds, pad_drill


def frame(board):
    return outline_bounds(board)


def draw_shape(draw, shape, project, color):
    if shape.is_empty:
        return
    if hasattr(shape, 'geoms'):
        for member in shape.geoms:
            draw_shape(draw, member, project, color)
    elif shape.geom_type == 'Polygon':
        draw.polygon([project(point) for point in shape.exterior.coords], fill=color)
        for interior in shape.interiors:
            draw.polygon([project(point) for point in interior.coords], fill='#172028')


def render_board(board, shapes, target, label='Candidate', outline_available=True):
    target = Path(target)
    bounds = frame(board) if outline_available else MultiPoint([pad['position_mm'] for pad in board['pads']]).envelope.buffer(3).bounds
    if not outline_available:
        label += ' (outline inspection unavailable)'
    left, bottom, right, top = bounds
    scale = 1500 / max(right - left, top - bottom)
    size = (int((right-left) * scale) + 80, int((top-bottom) * scale) + 100)
    project = lambda point: (40 + (point[0]-left)*scale, 60 + (top-point[1])*scale)
    font = ImageFont.truetype('DejaVuSans.ttf', 15)
    small = ImageFont.truetype('DejaVuSans.ttf', 12)
    colors = {'pour': '#30513a', 'track': '#dc7060', 'pad': '#e6ba55', 'via': '#efebca'}
    paths = []
    for layer in (1, 2):
        image = Image.new('RGB', size, '#172028')
        draw = ImageDraw.Draw(image)
        draw.text((18, 12), f'{label}: native {"TOP" if layer == 1 else "BOTTOM"} copper; TOP view, mm. White annotations are NOT silk.', font=small, fill='white')
        if outline_available:
            outline = board_outline(board)
            for line in getattr(outline['linework'], 'geoms', [outline['linework']]):
                if not line.is_empty:
                    draw.line([project(point) for point in line.coords], fill='#c0c0c0', width=2)
        for kind in ('pour', 'track', 'pad', 'via'):
            for item in shapes:
                if item['layer'] == layer and item['kind'] == kind:
                    draw_shape(draw, item['shape'], project, colors[kind])
        for part in board['pads']:
            hole = pad_drill(part)
            if hole:
                center_x, center_y = project(part['position_mm'])
                radius = hole['diameter_mm'] * scale / 2
                draw.ellipse((center_x-radius, center_y-radius, center_x+radius, center_y+radius), fill='#172028')
        for hole in mounting_shapes(board, include_outline=outline_available):
            draw_shape(draw, hole, project, '#101010')
        for name, component in board['components'].items():
            position = project(component['position_mm'])
            draw.text(position, name, font=font, fill='white', stroke_width=1, stroke_fill='black')
        path = target / f'native-layer-{layer}.png'
        image.save(path)
        paths.append(path)
    return paths


def gerber_image(layer, bounds, width=1800, foreground='#f4ecd5', background='#172028'):
    svg = str(layer.to_svg(force_bounds=((bounds[0], bounds[1]), (bounds[2], bounds[3])), fg=foreground, bg=background))
    height = max(1, round(width * (bounds[3]-bounds[1]) / (bounds[2]-bounds[0])))
    return Image.open(io.BytesIO(cairosvg.svg2png(bytestring=svg.encode(), output_width=width, output_height=height))).convert('RGB')


def render_production(gerbers, target):
    layers = gerbers['layers']
    if 'outline' not in layers:
        return []
    low, high = layers['outline'].bounding_box()
    bounds = (low[0]-5, low[1]-5, high[0]+5, high[1]+5)
    paths = []
    for side in ('top', 'bottom'):
        if any(side + suffix not in layers for suffix in ('_silk', '_mask', '_copper')):
            continue
        silk = gerber_image(layers[side + '_silk'], bounds)
        mask = gerber_image(layers[side + '_mask'], bounds, foreground='white', background='black').convert('L')
        copper = gerber_image(layers[side + '_copper'], bounds, foreground='white', background='black').convert('L')
        path = Path(target) / f'production-{side}-full-copper.png'
        copper.save(path)
        paths.append(path)
        exposed = ImageChops.multiply(mask, copper)
        pads = Image.new('RGB', silk.size, '#172028')
        pads.paste('#40536e', mask=exposed)
        outline = gerber_image(layers['outline'], bounds, foreground='#42aab0')
        image = ImageChops.lighter(ImageChops.lighter(silk, pads), outline)
        for drill in gerbers['drills']:
            mask = gerber_image(drill, bounds, foreground='white', background='black').convert('L')
            image.paste('#000000', mask=mask)
        draw = ImageDraw.Draw(image)
        project = lambda point: ((point[0]-bounds[0])/(bounds[2]-bounds[0])*image.width,
                                 (bounds[3]-point[1])/(bounds[3]-bounds[1])*image.height)
        for cutout in production_outline(gerbers)['cutouts']:
            draw_shape(draw, cutout, project, '#000000')
        path = Path(target) / f'production-{side}-silk-copper.png'
        image.save(path)
        paths.append(path)
    return paths


def manufacturing_findings(board, gerbers, shapes=None):
    if 'outline' not in gerbers['layers']:
        return ['manufacturing outline unavailable']
    outline = production_outline(gerbers)
    if outline['outer'] is None:
        return ['unclosed manufacturing outline']
    bounds = outline['outer'].bounds
    native_bounds = frame(board)
    offset = [(bounds[axis]+bounds[axis+2]-native_bounds[axis]-native_bounds[axis+2])/2 for axis in (0, 1)]
    findings = copper_findings(copper_shapes(board) if shapes is None else shapes, gerbers, offset)
    native_outer = board_outline(board)['outer']
    if outline['findings'] or (native_outer is not None and
                               affinity.translate(native_outer, *offset).hausdorff_distance(outline['outer']) > 0.02 + 1e-9):
        findings.append('manufacturing outline invalid or different from native board')
    drill_facts = drill_measurements(gerbers)
    obligations = [hole for pad in board['pads'] if (hole := pad_drill(pad)) is not None and not hole['npth']]
    obligations += [{'name': f'via:{index}', 'position_mm': [via['centerX'] * 0.0254, via['centerY'] * 0.0254],
                     'diameter_mm': via['holeDiameter'] * 0.0254} for index, via in enumerate(board['vias'])]
    obligations += [{'name': f'mounting:{index}', 'position_mm': list(hole.centroid.coords)[0],
                     'diameter_mm': min(hole.bounds[2] - hole.bounds[0], hole.bounds[3] - hole.bounds[1]),
                     'npth': True, 'shape': hole} for index, hole in enumerate(mounting_shapes(board))]
    routed_cutouts = outline['cutouts']
    for hole in obligations:
        if hole.get('npth') and any(cutout.hausdorff_distance(affinity.translate(hole['shape'], *offset)) <= 0.025
                                    for cutout in routed_cutouts):
            continue
        position = [hole['position_mm'][axis]+offset[axis] for axis in (0, 1)]
        matches = [item for item in drill_facts if math.dist(item['center_mm'], position) <= 0.025]
        if not matches:
            findings.append({'missing_drill': hole['name']})
        elif not any(abs(item['diameter_mm'] - hole['diameter_mm']) <= 0.025 for item in matches):
            findings.append({'wrong_drill_size': hole['name'], 'required_mm': hole['diameter_mm'], 'actual': matches})
        elif not hole.get('npth') and all(item['plated'] is False for item in matches):
            findings.append({'unplated_bridge_drill': hole['name']})
        elif hole.get('npth') and all(item['plated'] is True for item in matches):
            findings.append({'plated_mounting_drill': hole['name']})
    return findings


def drill_measurements(gerbers):
    facts = []
    for program in gerbers['drills']:
        for item in program.objects:
            low, high = item.bounding_box(unit=MM)
            facts.append({'center_mm': [(low[axis] + high[axis]) / 2 for axis in (0, 1)],
                          'diameter_mm': item.tool.diameter * MM(1, item.tool.unit),
                          'plated': item.tool.plated})
    return facts


def production_outline(gerbers):
    if '_outline_geometry' not in gerbers:
        primitives = []
        for item in gerbers['layers']['outline'].objects:
            if isinstance(item, Arc):
                segments = item.approximate(max_error=0.0005, unit=MM)
            elif isinstance(item, Line):
                segments = [item]
            else:
                raise ValueError(f'Unsupported manufacturing outline primitive: {type(item).__name__}')
            for segment in segments:
                points = [MM(value, segment.unit)/0.0254 for value in (segment.x1, segment.y1, segment.x2, segment.y2)]
                primitives.append({'path': [*points[:2], 'L', *points[2:]]})
        gerbers['_outline_geometry'] = assemble_outline(primitives)
    return gerbers['_outline_geometry']
