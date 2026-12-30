import collections
import json
import math
from pathlib import Path
import statistics
import sys
import uuid

import sexpdata
from source import boards, components, load_project, records


def children(node, tag):
    return [item for item in node if isinstance(item, list) and item and str(item[0]) == tag]


def field(tag, *values):
    return [sexpdata.Symbol(tag), *values]


def replace(node, tag, values):
    node[:] = [item for item in node if not isinstance(item, list) or not item or str(item[0]) != tag]
    node.append(field(tag, *values))


def path_points(path):
    points = [(path[0], path[1])]
    index = 2
    while index < len(path):
        if path[index] == 'L':
            index += 1
        if path[index] == 'ARC':
            sweep = math.radians(path[index + 1])
            end = (path[index + 2], path[index + 3])
            start = points[-1]
            delta = (end[0] - start[0], end[1] - start[1])
            factor = 1 / (2 * math.tan(sweep / 2))
            center = ((start[0] + end[0]) / 2 - delta[1] * factor,
                      (start[1] + end[1]) / 2 + delta[0] * factor)
            radius = math.dist(start, center)
            start_angle = math.atan2(start[1] - center[1], start[0] - center[0])
            step = 2 * math.acos(max(-1, min(1, 1 - 0.0001 / (0.0254 * radius))))
            count = max(1, math.ceil(abs(sweep) / step))
            assert count <= 4096
            points.extend((center[0] + radius * math.cos(start_angle + sweep * fraction / count),
                           center[1] + radius * math.sin(start_angle + sweep * fraction / count))
                          for fraction in range(1, count))
            points.append(end)
            index += 4
        else:
            assert isinstance(path[index], (int, float)), path[index]
            points.append((path[index], path[index + 1]))
            index += 2
    return points


source, destination = Path(sys.argv[1]), Path(sys.argv[2])
project = load_project(source)
summary = {}
for label, board in boards(project).items():
    filename = destination / label / (label + '.kicad_pcb')
    root = sexpdata.loads(filename.read_text())
    original = components(board, project)
    offsets = []
    for footprint in children(root, 'footprint'):
        name = next(item[2] for item in children(footprint, 'property') if item[1] == 'Reference')
        if name in original:
            position = children(children(footprint, 'transform')[0], 'translate')[0][1:]
            offsets.append((position[0] - original[name]['x_mm'], position[1] + original[name]['y_mm']))
    origin = tuple(round(statistics.median(pair[index] for pair in offsets), 3) for index in [0, 1])
    def point(horizontal, vertical):
        return field('xy', round(origin[0] + horizontal * 0.0254, 6), round(origin[1] - vertical * 0.0254, 6))
    layers = {1: 'F.Cu', 2: 'B.Cu', 15: 'In1.Cu', 16: 'In2.Cu'}
    root[:] = [item for item in root if not isinstance(item, list) or not item or str(item[0]) != 'zone'
               or not any(str(name[1]).startswith('source-teardrop:') for name in children(item, 'name'))]
    teardrops = records(board, 'TEARDROP')
    for identity, teardrop in teardrops.items():
        points = [point(*position) for position in path_points(teardrop['path'])]
        if points[-1] == points[0]:
            points.pop()
        root.append([sexpdata.Symbol('zone'), field('net', teardrop['netName']),
                     field('layer', layers[teardrop['layerId']]),
                     field('uuid', str(uuid.uuid5(uuid.NAMESPACE_URL, label + ':teardrop:' + identity))),
                     field('name', 'source-teardrop:' + identity), field('hatch', sexpdata.Symbol('edge'), 0.5),
                     field('priority', 600), field('connect_pads', sexpdata.Symbol('yes'), field('clearance', 0)),
                     field('min_thickness', 0), field('filled_areas_thickness', sexpdata.Symbol('no')),
                     field('fill', sexpdata.Symbol('yes'), field('thermal_gap', 0), field('thermal_bridge_width', 0),
                           field('island_removal_mode', 2), field('island_area_min', 0)),
                     field('polygon', field('pts', *points)),
                     field('filled_polygon', field('layer', layers[teardrop['layerId']]), field('pts', *points))])
    copper_rule = next(value['ruleContext'] for identity, value in records(board, 'RULE').items()
                       if json.loads(identity)[1] == 'COPPER' and value['ruleState'] == 'DEFAULT')
    thermal = copper_rule['sglPad']['content'][0]
    for zone in children(root, 'zone'):
        if any(str(name[1]).startswith('source-teardrop:') for name in children(zone, 'name')):
            continue
        fills = children(zone, 'fill')
        if fills:
            replace(fills[0], 'thermal_gap', [round(thermal['spoSpac'] * 0.0254, 6)])
            replace(fills[0], 'thermal_bridge_width', [round(thermal['spoWidth'] * 0.0254, 6)])
    filename.write_text(sexpdata.dumps(root))
    summary[label] = {'restored_teardrops': len(teardrops), 'source_origin_mm': origin,
                      'thermal_gap_mm': thermal['spoSpac'] * 0.0254,
                      'thermal_width_mm': thermal['spoWidth'] * 0.0254,
                      'source_physical_stack': records(board, 'LAYER_PHYS')}
(destination / 'restoration-audit.json').write_text(json.dumps(summary, indent=2))
print(json.dumps({label: {key: value for key, value in values.items() if key != 'source_physical_stack'}
                  for label, values in summary.items()}, indent=2))
