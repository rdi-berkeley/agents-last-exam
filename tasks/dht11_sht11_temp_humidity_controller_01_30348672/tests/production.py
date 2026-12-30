"""Compare native and plotted copper in the same millimetre coordinate system."""

from itertools import groupby

from gerbonara import graphic_primitives as gp
from gerbonara.utils import MM, approximate_arc
from shapely import STRtree, affinity
from shapely.geometry import GeometryCollection, LineString, Point, Polygon, box
from shapely.ops import unary_union

from geometry import GEOMETRY_EPSILON


def arc_points(start, end, clockwise, center):
    points = list(approximate_arc(*center, *start, *end, clockwise, max_error=0.0005))
    # The exporter can round the centre and endpoints independently.
    points[-1] = end
    return points


def plotted_shape(item):
    if isinstance(item, gp.Circle):
        return Point(item.x, item.y).buffer(item.r, resolution=64)
    if isinstance(item, gp.Rectangle):
        shape = box(item.x-item.w/2, item.y-item.h/2, item.x+item.w/2, item.y+item.h/2)
        return affinity.rotate(shape, -item.rotation, use_radians=True)
    if isinstance(item, (gp.Line, gp.Arc)):
        start, end = (item.x1, item.y1), (item.x2, item.y2)
        path = [start, end]
        if isinstance(item, gp.Arc):
            path = arc_points(start, end, item.clockwise, (item.cx, item.cy))
        return LineString(path).buffer(item.width/2, resolution=32)
    if isinstance(item, gp.ArcPoly):
        points = []
        for start, end, (clockwise, center) in item.segments:
            if clockwise is None:
                points.append(start)
            else:
                points.extend(arc_points(start, end, clockwise, center)[:-1])
        # Region contours may double back to cut holes in a polygon.
        return Polygon(points).buffer(0)
    raise ValueError(f'Unsupported Gerber copper primitive: {type(item).__name__}')


def plotted_copper(layer):
    copper = GeometryCollection()
    primitives = (item for obj in layer.objects for item in obj.to_primitives(unit=MM))
    for dark, run in groupby(primitives, key=lambda item: item.polarity_dark):
        shape = unary_union([plotted_shape(item) for item in run])
        copper = copper.union(shape) if dark else copper.difference(shape)
    return copper


def terminal_groups(copper, terminals):
    """Return connected terminal sets on one layer, including plated bridge endpoints."""
    islands = list(getattr(copper, 'geoms', [copper]))
    tree = STRtree(islands)
    groups = {}
    for index, terminal in enumerate(terminals):
        locations = tree.query(terminal, predicate='intersects')
        if len(locations):
            # Prefer maximum overlap if a pad straddles a break in the artwork.
            island = max(locations, key=lambda i: terminal.intersection(islands[i]).area)
            groups.setdefault(island, set()).add(index)
    return {frozenset(group) for group in groups.values()}


def copper_findings(shapes, gerbers, offset):
    layers = gerbers['layers']
    drills = unary_union([plotted_shape(primitive) for drill in gerbers['drills']
                          for obj in drill.objects for primitive in obj.to_primitives(unit=MM)])
    drills = affinity.translate(drills, -offset[0], -offset[1])
    findings = []
    for layer_id, name in ((1, 'top_copper'), (2, 'bottom_copper')):
        if name not in layers:
            continue
        items = [item for item in shapes if item['layer'] == layer_id]
        expected = unary_union([item['shape'] for item in items])
        actual = affinity.translate(plotted_copper(layers[name]), -offset[0], -offset[1])
        # Allow small export/registration differences and expanded pour edges.
        # Never close gaps with this tolerance when comparing connectivity.
        missing = expected.difference(drills).difference(actual.buffer(0.02))
        if missing.area > GEOMETRY_EPSILON**2:
            findings.append({'layer': layer_id, 'missing_native_copper_mm2': missing.area,
                             'bounds_mm': missing.bounds})
        endpoints = [item for item in items if 'pin' in item]
        terminals = [item['shape'] for item in endpoints]
        native_groups = terminal_groups(expected, terminals)
        plotted_groups = terminal_groups(actual.difference(drills), terminals)
        if native_groups != plotted_groups:
            def labels(groups):
                return [[endpoints[i]['pin'] for i in group] for group in sorted(map(sorted, groups))]
            findings.append({'layer': layer_id,
                             'native_terminal_groups': labels(native_groups - plotted_groups),
                             'production_terminal_groups': labels(plotted_groups - native_groups)})
    return findings
