import collections
import itertools
import json
import math
from pathlib import Path
import sys

import sexpdata
from shapely import affinity, make_valid
from shapely.errors import GEOSException
from shapely.geometry import LineString, Point, Polygon, box
from shapely.ops import unary_union
from shapely.strtree import STRtree


def children(node, tag):
    return [item for item in node if isinstance(item, list) and item and str(item[0]) == tag]


def value(node, tag, default=None):
    found = children(node, tag)
    return found[0][1:] if found else default


def corridor_width(shape, terminals, first, second, cache):
    def connected(width):
        if width not in cache:
            reduced = shape.buffer(-width / 2, quad_segs=16)
            parts = list(reduced.geoms) if hasattr(reduced, 'geoms') else [reduced]
            cache[width] = set()
            for part in parts:
                pins = sorted(pin for pin, geometry in terminals.items() if part.intersects(geometry))
                cache[width].update(itertools.combinations(pins, 2))
        return tuple(sorted((first, second))) in cache[width]
    if not connected(0):
        return 0.0
    lower, upper = 0.0, 4.0
    for step in range(10):
        middle = (lower + upper) / 2
        if connected(middle):
            lower = middle
        else:
            upper = middle
    return lower


def arc_geometry(node):
    start, middle, end = [value(node, tag) for tag in ['start', 'mid', 'end']]
    determinant = 2 * (start[0] * (middle[1] - end[1]) + middle[0] * (end[1] - start[1]) + end[0] * (start[1] - middle[1]))
    if abs(determinant) < 1e-12:
        return LineString([start, end])
    norms = [point[0] ** 2 + point[1] ** 2 for point in [start, middle, end]]
    center = ((norms[0] * (middle[1] - end[1]) + norms[1] * (end[1] - start[1]) + norms[2] * (start[1] - middle[1])) / determinant,
              (norms[0] * (end[0] - middle[0]) + norms[1] * (start[0] - end[0]) + norms[2] * (middle[0] - start[0])) / determinant)
    angles = [math.atan2(point[1] - center[1], point[0] - center[0]) for point in [start, middle, end]]
    sweep = (angles[2] - angles[0]) % (2 * math.pi)
    if (angles[1] - angles[0]) % (2 * math.pi) > sweep:
        sweep -= 2 * math.pi
    radius = math.dist(center, start)
    step = 2 * math.acos(max(-1, min(1, 1 - 0.0001 / radius)))
    count = max(2, math.ceil(abs(sweep) / step))
    assert count < 10000
    return LineString([(center[0] + radius * math.cos(angles[0] + sweep * index / count),
                        center[1] + radius * math.sin(angles[0] + sweep * index / count)) for index in range(count + 1)])


def pad_geometry(pad, position, rotation):
    location = value(pad, 'at')
    pad_center = (position[0] + location[0] * math.cos(rotation) + location[1] * math.sin(rotation),
                  position[1] - location[0] * math.sin(rotation) + location[1] * math.cos(rotation))
    width, height = value(pad, 'size')
    shape = str(pad[3])
    if shape == 'circle':
        geometry = Point(0, 0).buffer(width / 2, quad_segs=32)
    elif shape == 'rect':
        geometry = box(-width / 2, -height / 2, width / 2, height / 2)
    elif shape == 'trapezoid':
        # KiCad PAD corners: delta X changes the two vertical spans,
        # delta Y the horizontal ones. The Y axis points down.
        x, y = width / 2, height / 2
        delta = value(pad, 'rect_delta', [0, 0])
        if len(delta) != 2 or not all(isinstance(v, (int, float)) and math.isfinite(v) for v in delta):
            raise ValueError('Invalid rect_delta')
        dx, dy = (v / 2 for v in delta)
        geometry = Polygon([(-x - dy, y + dx), (x + dy, y - dx),
                            (x - dy, -y + dx), (-x + dy, -y - dx)])
        if not geometry.is_valid or not geometry.area:
            raise ValueError('Invalid trapezoid dimensions')
    elif shape in ['oval', 'roundrect']:
        radius = min(width, height) / 2 if shape == 'oval' else min(width, height) * value(pad, 'roundrect_rratio')[0]
        geometry = box(-width/2 + radius, -height/2 + radius, width/2 - radius, height/2 - radius).buffer(radius, quad_segs=32)
    elif shape == 'custom':
        anchor = value(value(pad, 'options', []), 'anchor', ['circle'])[0]
        if str(anchor) not in {'circle', 'rect'}:
            raise ValueError(f'Unqualified custom anchor {anchor}')
        shapes = [Point(0, 0).buffer(width / 2, quad_segs=32) if str(anchor) == 'circle'
                  else box(-width / 2, -height / 2, width / 2, height / 2)]
        for primitive in value(pad, 'primitives', []):
            kind = str(primitive[0])
            thickness = value(primitive, 'width', [0])[0]
            if kind == 'gr_poly':
                vertices = value(primitive, 'pts', [])
                if any(str(row[0]) != 'xy' for row in vertices):
                    raise ValueError('Unqualified custom polygon vertex')
                points = [row[1:] for row in vertices]
                shapes.append(make_valid(Polygon(points)).buffer(thickness / 2) if thickness else make_valid(Polygon(points)))
            elif kind in ['gr_line', 'gr_arc']:
                line = LineString([value(primitive, 'start'), value(primitive, 'end')]) if kind == 'gr_line' else arc_geometry(primitive)
                shapes.append(line.buffer(thickness / 2, quad_segs=32))
            elif kind == 'gr_circle':
                primitive_center, edge = value(primitive, 'center'), value(primitive, 'end')
                radius = math.dist(primitive_center, edge)
                circle = Point(primitive_center).buffer(radius + thickness / 2, quad_segs=64)
                if str(value(primitive, 'fill', ['no'])[0]) != 'yes' and radius > thickness / 2:
                    circle = circle.difference(Point(primitive_center).buffer(radius - thickness / 2, quad_segs=64))
                shapes.append(circle)
            else:
                raise ValueError(f'Unqualified custom primitive {kind}')
        geometry = unary_union(shapes)
    else:
        raise ValueError(f'Unqualified pad shape {shape}')
    angle = location[2] if len(location) > 2 else 0
    drill = value(pad, 'drill')
    if drill:
        # A drill offset moves the land relative to the hole, even on
        # an SMT pad with no drill diameter. Rotate both about the pad.
        geometry = affinity.translate(geometry, *value(drill, 'offset', [0, 0]))
        drill = [item for item in drill if not isinstance(item, list)]
    if drill:
        if str(drill[0]) == 'oval':
            drill_width, drill_height = drill[1:3]
            radius = min(drill_width, drill_height) / 2
            hole = box(-drill_width / 2 + radius, -drill_height / 2 + radius,
                       drill_width / 2 - radius, drill_height / 2 - radius).buffer(radius, quad_segs=32)
        else:
            hole = Point(0, 0).buffer(drill[0] / 2, quad_segs=32)
        geometry = geometry.difference(hole)
    return affinity.translate(affinity.rotate(geometry, -angle, origin=(0, 0)), *pad_center)


def inspect(filename, geometry_only=False, diagnostic_ids=()):
    diagnostic_ids = set(diagnostic_ids)
    root = sexpdata.loads(filename.read_text())
    copper_layers = [str(row[1]) for row in value(root, 'layers') if str(row[1]).endswith('.Cu')]
    nets = collections.defaultdict(list)
    omissions = collections.defaultdict(list)
    def add(net, layers, geometry, identity, pad_name=None):
        if not net or geometry.is_empty:
            return
        nets[net].append({'layers': layers, 'geometry': make_valid(geometry), 'identity': identity, 'pad': pad_name})
    for node in root:
        if not isinstance(node, list) or not node:
            continue
        kind = str(node[0])
        net = value(node, 'net', [''])[0]
        identity = value(node, 'uuid', [''])[0]
        if kind in ['segment', 'arc']:
            geometry = LineString([value(node, 'start'), value(node, 'end')]) if kind == 'segment' else arc_geometry(node)
            add(net, value(node, 'layer'), geometry.buffer(value(node, 'width')[0] / 2, quad_segs=16), identity)
        elif kind == 'via':
            geometry = Point(value(node, 'at')).buffer(value(node, 'size')[0] / 2, quad_segs=32)
            geometry = geometry.difference(Point(value(node, 'at')).buffer(value(node, 'drill')[0] / 2, quad_segs=32))
            endpoints = [copper_layers.index(str(layer)) for layer in value(node, 'layers')]
            via_layers = copper_layers[min(endpoints):max(endpoints) + 1]
            add(net, via_layers, geometry, identity)
        elif kind == 'zone':
            for index, polygon in enumerate(children(node, 'filled_polygon')):
                points = [row[1:] for row in value(polygon, 'pts') if str(row[0]) == 'xy']
                if len(points) >= 3:
                    add(net, value(polygon, 'layer'), Polygon(points), str(identity) + ':' + str(index))
        elif kind == 'footprint':
            name = next(item[2] for item in children(node, 'property') if item[1] == 'Reference')
            transform = value(node, 'transform')
            position, rotation = value(transform, 'translate'), math.radians(value(transform, 'rotate')[0])
            for pad in children(node, 'pad'):
                if str(pad[2]) == 'np_thru_hole':
                    continue
                net = value(pad, 'net', [''])[0]
                if not net:
                    continue
                pad_name = name + '.' + str(pad[1])
                layer_names = value(pad, 'layers')
                layers = copper_layers if '*.Cu' in layer_names else [item for item in layer_names if str(item).endswith('.Cu')]
                if not layers:
                    continue
                try:
                    geometry = pad_geometry(pad, position, rotation)
                    if geometry.is_empty:
                        raise ValueError('Empty pad geometry')
                    add(net, layers, geometry, value(pad, 'uuid')[0], pad_name)
                except (ValueError, GEOSException) as error:
                    # Never invent a bounding rectangle or a partial custom
                    # anchor: either can produce a false electrical bridge.
                    omissions[net].append({'pad': pad_name, 'reason': str(error)})
    if geometry_only:
        return nets
    result = {}
    for net in omissions:
        nets.setdefault(net, [])
    for net, items in nets.items():
        parents = list(range(len(items)))
        def find(index):
            while parents[index] != index:
                parents[index] = parents[parents[index]]
                index = parents[index]
            return index
        for layer in copper_layers:
            indexes = [index for index, item in enumerate(items) if layer in item['layers']]
            geometries = [items[index]['geometry'].buffer(0.0005, quad_segs=8) for index in indexes]
            if not geometries:
                continue
            tree = STRtree(geometries)
            for local, geometry in enumerate(geometries):
                for neighbour in tree.query(geometry, predicate='intersects'):
                    first, second = find(indexes[local]), find(indexes[int(neighbour)])
                    if first != second:
                        parents[second] = first
        groups = collections.defaultdict(set)
        for index, item in enumerate(items):
            if item['pad']:
                groups[find(index)].add(item['pad'])
        result[net] = {'pad_groups': sorted([sorted(group) for group in groups.values()]),
                       'copper_objects': len(items), 'all_copper_islands': len({find(index) for index in range(len(items))}),
                       'diagnostic_object_islands': [
                           {'object_uuid': item['identity'], 'own_net_pad_count': len(groups.get(find(index), set())),
                            'own_net_pad_examples': sorted(groups.get(find(index), set()))[:12]}
                           for index, item in enumerate(items) if str(item['identity']).split(':')[0] in diagnostic_ids]}
        if net in omissions:
            result[net]['omitted_pad_geometry'] = omissions[net]
    return result

