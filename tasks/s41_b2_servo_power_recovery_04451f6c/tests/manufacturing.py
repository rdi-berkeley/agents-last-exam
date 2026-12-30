import collections
import hashlib
import math
import re
import sys
import warnings
from pathlib import Path

from shapely import make_valid
from shapely.affinity import affine_transform, scale
from shapely.geometry import GeometryCollection, LineString, Point, Polygon, box
from shapely.ops import unary_union

from native import UnionFind, pad_layers


class InvalidManufacturing(ValueError):
    pass


def confirmed_gerber_syntax(error):
    cause = error.__cause__
    if type(cause) is not SyntaxError or cause.__cause__ is not None:
        return False
    return any(re.fullmatch(pattern, str(cause)) for pattern in (
        r'Invalid aperture number \d+: Aperture number must be >= 10\.',
        r'Tried to access undefined aperture \d+',
        r'Interpolation attempted without selecting aperture first',
        r'DO3 flash statement inside region',
        r'Region end command \(G37\) outside of region',
    ))


def parser_types():
    asset = Path(__file__).parent / 'assets/gerbonara-1.5.0.zip'
    if not asset.is_file():
        raise RuntimeError('Verifier-owned Gerber/Excellon parser dependency is missing')
    if str(asset) not in sys.path:
        sys.path.insert(0, str(asset))
    from gerbonara import GerberFile, ExcellonFile, MM
    return GerberFile, ExcellonFile, MM


def arc_vertices(start, finish, center, clockwise):
    radius = math.dist(start, center)
    angle = math.atan2(start[1] - center[1], start[0] - center[0])
    final = math.atan2(finish[1] - center[1], finish[0] - center[0])
    sweep = (angle - final) % math.tau if clockwise else (final - angle) % math.tau
    if math.dist(start, finish) < 1e-8:
        sweep = math.tau
    error_angle = 2 * math.acos(max(-1, 1 - .002 / radius)) if radius else math.pi
    steps = max(1, math.ceil(sweep / min(math.pi / 45, max(error_angle, 1e-5))))
    signed = -sweep if clockwise else sweep
    return [start] + [(center[0] + radius * math.cos(angle + signed * step / steps),
                       center[1] + radius * math.sin(angle + signed * step / steps)) for step in range(1, steps)] + [finish]


def primitive_shape(primitive):
    kind = type(primitive).__name__
    if kind == 'Circle':
        return Point(primitive.x, primitive.y).buffer(primitive.r, quad_segs=32)
    if kind == 'Line':
        return LineString([(primitive.x1, primitive.y1), (primitive.x2, primitive.y2)]).buffer(max(primitive.width / 2, 1e-7), quad_segs=32)
    if kind == 'Arc':
        points = arc_vertices((primitive.x1, primitive.y1), (primitive.x2, primitive.y2),
                              (primitive.cx, primitive.cy), primitive.clockwise)
        return LineString(points).buffer(max(primitive.width / 2, 1e-7), quad_segs=32)
    polygon = primitive.to_arc_poly()
    points = []
    for start, finish, (clockwise, center) in polygon.segments:
        points.extend([start] if clockwise is None else arc_vertices(start, finish, center, clockwise)[:-1])
    return make_valid(Polygon(points)) if len(points) >= 3 else GeometryCollection()


def parse_artwork(data, kind, label):
    gerber_class, drill_class, millimeters = parser_types()
    text = data.decode('utf-8-sig')
    normalizations = {}
    if kind == 'drill':
        coordinate = r'(?:[XY][+-]?(?:\d+(?:\.\d*)?|\.\d+))'
        slot = re.compile(r'^(' + coordinate + r'{0,2})G85(' + coordinate + r'{1,2})\s*$', re.M)
        text, count = slot.subn(lambda matched: ('G00' + matched[1] + '\n' if matched[1] else '') + 'M15\nG01' + matched[2] + '\nM16\nG05', text)
        normalizations['G85_slots_to_equivalent_route'] = count
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter('always')
        try:
            parsed = drill_class.from_string(text, filename=label) if kind == 'drill' else gerber_class.from_string(text, filename=label)
        except SyntaxError as error:
            unsupported = any('Unknown statement' in str(item.message) or 'not implemented' in str(item.message) for item in caught)
            if kind != 'gerber' or unsupported or not confirmed_gerber_syntax(error):
                raise
            raise InvalidManufacturing(f'Confirmed invalid Gerber content: {error}') from error
    unknown = [str(item.message) for item in caught if 'Unknown statement' in str(item.message) or 'not implemented' in str(item.message)]
    if unknown:
        raise RuntimeError(f'Incomplete manufacturing parser coverage for {label}: {unknown[:3]}; not candidate missing geometry')
    result = GeometryCollection()
    batch = []
    previous_polarity = True
    holes = []
    centerlines = []
    for index, graphic in enumerate(parsed.objects):
        if kind == 'drill':
            diameter = graphic.tool.diameter
            if not math.isfinite(diameter) or diameter <= 0:
                raise InvalidManufacturing(f'{label}: drill object {index} uses a nonpositive or nonfinite tool diameter {diameter!r}')
        dark = getattr(graphic, 'polarity_dark', True)
        positive = []
        negative = []
        for primitive in graphic.to_primitives(unit=millimeters):
            shape = primitive_shape(primitive)
            (positive if primitive.polarity_dark == dark else negative).append(shape)
            if type(primitive).__name__ == 'Line':
                centerlines.append(LineString([(primitive.x1, primitive.y1), (primitive.x2, primitive.y2)]))
            elif type(primitive).__name__ == 'Arc':
                centerlines.append(LineString(arc_vertices((primitive.x1, primitive.y1), (primitive.x2, primitive.y2), (primitive.cx, primitive.cy), primitive.clockwise)))
        shape = unary_union(positive)
        if negative:
            shape = shape.difference(unary_union(negative))
        if kind == 'drill':
            require_hole_geometry([shape], f'{label} drill object {index}')
            holes.append(shape)
        if dark != previous_polarity and batch:
            merged = unary_union(batch)
            result = result.union(merged) if previous_polarity else result.difference(merged)
            batch = []
        previous_polarity = dark
        batch.append(shape)
    if batch:
        merged = unary_union(batch)
        result = result.union(merged) if previous_polarity else result.difference(merged)
    return {'shape': make_valid(result), 'holes': holes, 'centerlines': unary_union(centerlines),
            'objects': len(parsed.objects), 'warnings': sorted({str(item.message) for item in caught}),
            'attributes': getattr(parsed, 'file_attrs', {}), 'text': text[:4096], 'kind': kind,
            'label': label, 'sha256': hashlib.sha256(data).hexdigest(), 'normalizations': normalizations}


def artwork_role(artwork, layers):
    attrs = ' '.join(str(value) for value in artwork['attributes'].values()).lower()
    headers = ' '.join(re.findall(r'(?:G04\s+Layer:|;Layer:)([^\n*]+)', artwork['text'], re.I)).lower()
    text = attrs + ' ' + headers
    if artwork['kind'] == 'drill':
        return 'drill'
    if any(word in text for word in ('profile', 'boardoutline', 'board outline')):
        return 'outline'
    if 'copper' in text or re.search(r'inner\s*\d|innerlayer', text):
        if 'top' in text:
            return 1
        if 'bottom' in text or 'bot' in text:
            return 2
        matched = re.search(r'inner(?:layer|copper)?\s*(\d+)', text)
        if matched:
            return 14 + int(matched[1])
        matched = re.search(r'\b[lL](\d+)\b', attrs)
        if matched and 0 < int(matched[1]) <= len(layers):
            return layers[int(matched[1]) - 1]
    for role, words in [('mask', ('soldermask', 'solder mask')), ('silkscreen', ('silkscreen', 'legend')), ('paste', ('paste',))]:
        if any(word in text for word in words):
            side = 'bottom' if 'bot' in text else 'top' if 'top' in text else 'unknown'
            if side == 'unknown':
                extension = Path(artwork['label']).suffix.lower()
                side = 'bottom' if extension in ('.gbs', '.gbo', '.gbp') else 'top' if extension in ('.gts', '.gto', '.gtp') else side
            return role + '_' + side
    extension = Path(artwork['label']).suffix.lower()
    known = {'.gtl': 1, '.gbl': 2, '.gko': 'outline', '.gm1': 'outline', '.gts': 'mask_top', '.gbs': 'mask_bottom',
             '.gto': 'silkscreen_top', '.gbo': 'silkscreen_bottom', '.gtp': 'paste_top', '.gbp': 'paste_bottom'}
    if extension in known:
        return known[extension]
    matched = re.fullmatch(r'\.g(\d+)', extension)
    return 14 + int(matched[1]) if matched else 'unassigned'


def in_mm(shape):
    return scale(shape, xfact=.0254, yfact=.0254, origin=(0, 0))


def require_hole_geometry(holes, source):
    for index, hole in enumerate(holes):
        if hole.is_empty or not math.isfinite(hole.area) or hole.area <= 0 or not all(math.isfinite(value) for value in hole.bounds):
            raise RuntimeError(f'Unusable {source} hole geometry at index {index}; inspect the source/parser before scoring, never omit the hole')


def align_to_outline(outline, actual_outline, expected_holes, actual_holes):
    from scipy.spatial import cKDTree
    require_hole_geometry(expected_holes, 'native')
    require_hole_geometry(actual_holes, 'manufacturing')
    if outline.is_empty or actual_outline.is_empty:
        return None
    target = actual_outline.bounds
    drill_centers = [(hole.centroid.x, hole.centroid.y) for hole in actual_holes]
    tree = cKDTree(drill_centers) if drill_centers else None
    candidates = []
    for matrix in ((1, 0, 0, 1), (1, 0, 0, -1), (-1, 0, 0, 1), (-1, 0, 0, -1),
                   (0, 1, 1, 0), (0, 1, -1, 0), (0, -1, 1, 0), (0, -1, -1, 0)):
        transformed = affine_transform(outline, [*matrix, 0, 0])
        bounds = transformed.bounds
        offset = [(target[axis] + target[axis + 2] - bounds[axis] - bounds[axis + 2]) / 2 for axis in (0, 1)]
        transform = [*matrix, *offset]
        boundary_error = max(abs((bounds[axis + 2] - bounds[axis]) - (target[axis + 2] - target[axis])) for axis in (0, 1))
        points = [affine_transform(hole, transform).centroid for hole in expected_holes]
        hole_error = float(tree.query([(point.x, point.y) for point in points])[0].mean()) if tree is not None and points else 0
        candidates.append((boundary_error + hole_error, transform))
    return min(candidates, key=lambda item: item[0])[1]


def geometric_difference(expected, actual, tolerance=.025):
    missing = expected.difference(actual.buffer(tolerance))
    extra = actual.difference(expected.buffer(tolerance))
    return {'expected_area_mm2': round(expected.area, 5), 'actual_area_mm2': round(actual.area, 5),
            'missing_area_mm2': round(missing.area, 5), 'extra_area_mm2': round(extra.area, 5),
            'expected_covered_fraction': round(1 - missing.area / expected.area, 7) if expected.area else 1,
            'missing_bounds_mm': list(missing.bounds) if not missing.is_empty else None,
            'extra_bounds_mm': list(extra.bounds) if not extra.is_empty else None}, missing, extra


def drill_comparison(expected, actual):
    from scipy.spatial import cKDTree
    require_hole_geometry(expected, 'native')
    require_hole_geometry(actual, 'manufacturing')
    if not actual:
        return {'expected_holes': len(expected), 'actual_unique_holes': 0, 'missing_count': len(expected), 'extra_count': 0, 'mismatch_examples': []}
    unique = {}
    for hole in actual:
        key = tuple(round(value, 4) for value in (*hole.centroid.coords[0], hole.area))
        unique[key] = hole
    actual = list(unique.values())
    tree = cKDTree([hole.centroid.coords[0] for hole in actual])
    matched = set()
    discrepancies = []
    for hole in expected:
        distance, index = tree.query(hole.centroid.coords[0])
        observed = actual[int(index)]
        shape_error = hole.hausdorff_distance(observed)
        if distance <= .025 and shape_error <= .025:
            matched.add(int(index))
        else:
            discrepancies.append({'center_mm': list(hole.centroid.coords[0]), 'nearest_center_error_mm': round(float(distance), 5),
                                  'hole_shape_error_mm': round(shape_error, 5)})
    expected_tree = cKDTree([hole.centroid.coords[0] for hole in expected]) if expected else None
    extra = []
    subset_duplicates = 0
    for index, hole in enumerate(actual):
        if index in matched:
            continue
        distance, nearest = expected_tree.query(hole.centroid.coords[0]) if expected_tree is not None else (math.inf, 0)
        if distance <= .025 and hole.hausdorff_distance(expected[int(nearest)]) <= .025:
            subset_duplicates += 1
        else:
            extra.append({'center_mm': list(hole.centroid.coords[0]), 'bounds_mm': list(hole.bounds)})
    return {'expected_holes': len(expected), 'actual_unique_holes': len(actual), 'missing_count': len(discrepancies),
            'extra_count': len(extra), 'equivalent_subset_duplicates': subset_duplicates,
            'mismatch_examples': discrepancies[:16], 'extra_examples': extra[:16]}


def production_connectivity(native, geometry, copper, drills, transform):
    from shapely.strtree import STRtree
    islands = {}
    trees = {}
    for layer, shape in copper.items():
        islands[layer] = list(shape.geoms) if hasattr(shape, 'geoms') else [shape]
        trees[layer] = STRtree(islands[layer])
    topology = UnionFind()
    def touched(point, span, radius=.001):
        probe = point.buffer(radius)
        return [(layer, int(index)) for layer in span if layer in trees
                for index in trees[layer].query(probe, predicate='intersects')]
    drill_union = unary_union(drills).buffer(.025)
    for net, links in geometry['links'].items():
        for center, span in links:
            point = affine_transform(in_mm(Point(center)), transform)
            if not drill_union.covers(point):
                continue
            nodes = touched(point, span)
            for node in nodes[1:]:
                topology.join(nodes[0], node)
    terminal_nodes = {}
    terminal_nets = {}
    absent = []
    for pad in native['pads']:
        if not pad['net']:
            continue
        point = affine_transform(in_mm(Point(pad['center'])), transform)
        nodes = touched(point, pad_layers(pad, geometry['layers']))
        if nodes:
            terminal_nodes[pad['terminal']] = topology.root(nodes[0])
            terminal_nets[pad['terminal']] = pad['net']
        else:
            absent.append(pad['terminal'])
    groups = collections.defaultdict(lambda: collections.defaultdict(list))
    roots = collections.defaultdict(set)
    for terminal, node in terminal_nodes.items():
        net = terminal_nets[terminal]
        root = topology.root(node)
        groups[net][root].append(terminal)
        roots[root].add(net)
    splits = [{'net': net, 'islands': list(nodes.values())} for net, nodes in groups.items() if len(nodes) > 1]
    shorts = [sorted(nets) for nets in roots.values() if len(nets) > 1]
    return {'unlanded_terminal_count': len(absent), 'unlanded_examples': absent[:24],
            'split_net_count': len(splits), 'split_net_examples': splits[:12],
            'mixed_net_island_count': len(shorts), 'mixed_net_examples': shorts[:12],
            'method': 'Actual production copper islands, native terminal identities and via spans, and submitted drill presence; 1um contact probe. Screens, not active-rule DRC.'}


def render_differences(comparisons, destination):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plot
    from matplotlib.collections import PatchCollection
    from matplotlib.path import Path as PlotPath
    from matplotlib.patches import PathPatch
    from shapely.geometry.polygon import orient
    ranked = sorted(comparisons, key=lambda item: (-item['difference']['missing_area_mm2'] - item['difference']['extra_area_mm2'], str(item['layer'])))
    chosen = [next(entry for entry in ranked if entry['layer'] == layer) for layer in (1, 2) if any(entry['layer'] == layer for entry in ranked)]
    chosen.extend(entry for entry in ranked if entry not in chosen)
    chosen = chosen[:4]
    figure, axes = plot.subplots(2, 2, figsize=(13, 8), dpi=120)
    for axis, entry in zip(axes.flat, chosen):
        for geometry, color in [(entry['actual'], '#777777'), (entry['missing'], '#df302b'), (entry['extra'], '#227bc6')]:
            polygons = list(geometry.geoms) if hasattr(geometry, 'geoms') else [geometry]
            patches = []
            for polygon in polygons:
                if polygon.geom_type != 'Polygon' or polygon.is_empty:
                    continue
                polygon = orient(polygon, sign=1)
                vertices = []
                codes = []
                for ring in [polygon.exterior, *polygon.interiors]:
                    coordinates = list(ring.coords)
                    vertices.extend(coordinates)
                    codes.extend([PlotPath.MOVETO] + [PlotPath.LINETO] * (len(coordinates) - 2) + [PlotPath.CLOSEPOLY])
                patches.append(PathPatch(PlotPath(vertices, codes)))
            axis.add_collection(PatchCollection(patches, facecolors=color, edgecolors='none'))
        axis.autoscale()
        axis.set_aspect('equal')
        axis.set_title(f"Layer {entry['layer']}: actual gray, missing red, extra blue")
    for axis in list(axes.flat)[len(chosen):]:
        axis.set_visible(False)
    figure.tight_layout()
    figure.savefig(destination)
    plot.close(figure)


def manufacturing_audit(inputs, native, geometry, stage, surface_exports=()):
    artworks = []
    failures = []
    comparison_files = []
    for entry in inputs:
        if entry.get('comparison_declared'):
            comparison_files.append(entry['label'])
            continue
        try:
            artwork = parse_artwork(entry['data'], entry['kind'], entry['label'])
        except UnicodeDecodeError as error:
            failures.append({'file': entry['label'], 'invalid_encoding': str(error)})
            continue
        except InvalidManufacturing as error:
            failures.append({'file': entry['label'], 'invalid_content': str(error),
                             'parser_exception': type(error.__cause__).__name__})
            continue
        artwork['role'] = artwork_role(artwork, geometry['layers'])
        artworks.append(artwork)
    expected = {layer: in_mm(unary_union([shape for (net, current), shapes in geometry['shapes'].items() if current == layer for shape in shapes])) for layer in geometry['layers']}
    native_outline = in_mm(unary_union([LineString(points) for points in native.get('outline_paths', [])]))
    if not native_outline.is_empty and not any(artwork['role'] == 'outline' for artwork in artworks):
        from shapely.ops import polygonize
        native_sizes = sorted(native_outline.bounds[axis + 2] - native_outline.bounds[axis] for axis in (0, 1))
        for artwork in sorted(artworks, key=lambda entry: entry['sha256']):
            if artwork['role'] != 'unassigned' or artwork['centerlines'].is_empty:
                continue
            bounds = artwork['centerlines'].bounds
            sizes = sorted(bounds[axis + 2] - bounds[axis] for axis in (0, 1))
            closed = list(polygonize(artwork['centerlines']))
            if closed and max(abs(left - right) for left, right in zip(native_sizes, sizes)) <= .025:
                artwork['role'] = 'outline'
                artwork['inferred_role'] = 'Closed outline geometry; confirm this file role against the submitted manufacturing index.'
                break
    outlines = [artwork['centerlines'] for artwork in artworks if artwork['role'] == 'outline']
    actual_outline = unary_union(outlines)
    actual_holes = [hole for artwork in artworks if artwork['kind'] == 'drill' for hole in artwork['holes']]
    native_holes = [in_mm(hole['shape']) for hole in geometry['holes']]
    transform = align_to_outline(native_outline, actual_outline, native_holes, actual_holes)
    result = {'method': 'Full Gerber/Excellon primitives through EOF, polarity/regions/macros/arcs/units handled by vendored Gerbonara. One common orthogonal transform/origin from outline and holes; no per-layer registration. Shape tolerance 0.025mm accommodates export rounding and native polygon sampling; residuals are evidence for unchanged expert bands, not a replacement score.',
              'files': [{'file': artwork['label'], 'sha256': artwork['sha256'], 'kind': artwork['kind'], 'role': artwork['role'], 'objects': artwork['objects'], 'area_mm2': round(artwork['shape'].area, 5), 'warnings': artwork['warnings'][:4], 'normalizations': artwork['normalizations']} for artwork in artworks],
              'confirmed_unreadable': failures, 'common_native_to_export_transform': transform,
              'declared_issued_comparison_artwork_not_compared_to_released_board': comparison_files,
              'geometry_inferred_outline': [artwork['label'] for artwork in artworks if artwork.get('inferred_role')],
              'scope': 'Candidate production vs candidate native, never expert-layout identity. Drill subset duplicates are deduplicated geometrically. Header presence alone gives no correspondence credit.'}
    if transform is None:
        result['correspondence'] = 'No usable submitted/native outline to register; no manufacturing correspondence established.'
        return result, []
    copper = {}
    copper_sources = collections.defaultdict(list)
    for artwork in artworks:
        if isinstance(artwork['role'], int):
            copper_sources[artwork['role']].append(artwork)
    unassigned = [artwork for artwork in artworks if artwork['role'] == 'unassigned']
    for layer, shape in expected.items():
        if layer in copper_sources:
            continue
        transformed = affine_transform(shape, transform)
        for artwork in sorted(unassigned, key=lambda entry: entry['sha256']):
            if not transformed.area or abs(artwork['shape'].area - transformed.area) / transformed.area > .02:
                continue
            difference, missing, extra = geometric_difference(transformed, artwork['shape'])
            if missing.area + extra.area < max(.01, .001 * transformed.area):
                copper_sources[layer].append(artwork)
                result.setdefault('geometry_inferred_layer_associations', []).append({'file': artwork['label'], 'layer': layer,
                    'scope': 'Shape matches the native layer. Confirm the declared production stack assigns this file to that layer; matching geometry does not supply missing manufacturing instructions.'})
                unassigned.remove(artwork)
                break
    comparisons = []
    for layer, shape in expected.items():
        expected_shape = affine_transform(shape, transform)
        sources = copper_sources.get(layer) or [{'label': None, 'shape': GeometryCollection()}]
        alternatives = []
        for artwork in sources:
            actual_shape = artwork['shape']
            difference, missing, extra = geometric_difference(expected_shape, actual_shape)
            compared = {'layer': layer, 'file': artwork['label'], 'difference': difference, 'actual': actual_shape, 'missing': missing, 'extra': extra}
            alternatives.append(compared)
            comparisons.append(compared)
        if copper_sources.get(layer):
            representative = min(alternatives, key=lambda entry: entry['difference']['missing_area_mm2'] + entry['difference']['extra_area_mm2'])
            copper[layer] = representative['actual']
            if len(alternatives) > 1:
                result.setdefault('multiple_exports_of_layer', []).append({'layer': layer, 'connectivity_representative': representative['file'],
                    'scope': 'Each submitted layer file is compared separately, never unioned to hide missing copper. Connectivity uses the closest native match; discrepancies in other exports remain for release-index adjudication.'})
    result['copper_layers'] = [{'layer': entry['layer'], 'file': entry['file'], **entry['difference']} for entry in comparisons]
    result['missing_copper_layers'] = sorted(set(expected) - set(copper))
    result['extra_copper_layers'] = sorted(set(copper_sources) - set(expected))
    transformed_outline = affine_transform(native_outline, transform)
    result['outline_hausdorff_mm'] = round(transformed_outline.hausdorff_distance(actual_outline), 6)
    result['drills'] = drill_comparison([affine_transform(hole, transform) for hole in native_holes], actual_holes)
    result['production_connectivity'] = production_connectivity(native, geometry, copper, actual_holes, transform)
    destination = stage / 'manufacturing-correspondence.png'
    render_differences(comparisons, destination)
    from surfaces import surface_audit
    result['assembly_surfaces'], surface_images = surface_audit(
        artworks, native, geometry, native_outline, native_holes, transform, surface_exports, stage,
        {artwork['label'] for sources in copper_sources.values() for artwork in sources})
    return result, [str(destination.resolve()), *surface_images]
