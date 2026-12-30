import collections
import hashlib
from pathlib import Path
from zipfile import ZipFile

from shapely.affinity import affine_transform
from shapely.geometry import GeometryCollection, Point
from shapely.ops import unary_union

from manufacturing import align_to_outline, artwork_role, geometric_difference, in_mm, parse_artwork


ROLES = ('mask_top', 'mask_bottom', 'silkscreen_top', 'silkscreen_bottom')


def inverse_transform(transform):
    horizontal, cross_horizontal, cross_vertical, vertical, offset_horizontal, offset_vertical = transform
    determinant = horizontal * vertical - cross_horizontal * cross_vertical
    return [vertical / determinant, -cross_horizontal / determinant, -cross_vertical / determinant, horizontal / determinant,
            (cross_horizontal * offset_vertical - vertical * offset_horizontal) / determinant,
            (cross_vertical * offset_horizontal - horizontal * offset_vertical) / determinant]


def native_surfaces(exports, layers, outline, holes, transform):
    shapes = collections.defaultdict(list)
    readbacks = []
    for filename in exports:
        parsed = []
        with ZipFile(filename) as archive:
            for member in sorted(archive.namelist()):
                if member.endswith('/'):
                    continue
                data = archive.read(member)
                sample = data[:4096].decode('utf-8-sig', errors='replace')
                from discovery import fabrication_format
                kind = fabrication_format(sample)
                if kind is None:
                    continue
                artwork = parse_artwork(data, kind, member)
                artwork['role'] = artwork_role(artwork, layers)
                parsed.append(artwork)
        exported_outline = unary_union([entry['centerlines'] for entry in parsed if entry['role'] == 'outline'])
        exported_holes = [hole for entry in parsed for hole in entry['holes']]
        registration = align_to_outline(outline, exported_outline, holes, exported_holes)
        if registration is None:
            raise RuntimeError(f'Independent native surface export has no registerable outline: {filename}')
        reverse = inverse_transform(registration)
        for entry in parsed:
            if entry['role'] in ROLES:
                shapes[entry['role']].append(affine_transform(affine_transform(entry['shape'], reverse), transform))
        readbacks.append({'file': str(filename), 'sha256': hashlib.sha256(Path(filename).read_bytes()).hexdigest(),
                         'native_to_editor_transform': registration,
                         'surface_members': [{'file': entry['label'], 'role': entry['role'], 'sha256': entry['sha256']}
                                             for entry in parsed if entry['role'] in ROLES]})
    return {role: unary_union(entries) for role, entries in shapes.items()}, readbacks


def pad_opening_evidence(pads, expected, actual):
    expanded = actual.buffer(.025)
    measurements = []
    for terminal, shape in pads.items():
        intended = shape.intersection(expected)
        if intended.is_empty or intended.area <= 1e-8:
            continue
        missing = intended.difference(expanded)
        measurements.append({'terminal': terminal, 'center_mm': list(shape.centroid.coords[0]),
                             'native_exposed_pad_area_mm2': round(intended.area, 6),
                             'uncovered_area_mm2': round(missing.area, 6),
                             'exposed_fraction': round(1 - missing.area / intended.area, 6),
                             'opening_distance_mm': round(shape.centroid.distance(actual), 6) if not actual.is_empty else None})
    ranked = sorted(measurements, key=lambda entry: (entry['exposed_fraction'], -entry['uncovered_area_mm2'], entry['terminal']))
    return {'native_exposed_pad_count': len(measurements),
            'native_exposed_pad_area_mm2': round(sum(entry['native_exposed_pad_area_mm2'] for entry in measurements), 6),
            'uncovered_pad_area_mm2': round(sum(entry['uncovered_area_mm2'] for entry in measurements), 6),
            'least_covered_pads': ranked[:16], 'omitted_pad_rows': max(0, len(ranked) - 16)}


def surface_audit(artworks, native, geometry, outline, holes, transform, exports, stage, copper_files=()):
    expected, readbacks = native_surfaces(exports, geometry['layers'], outline, holes, transform)
    if not exports:
        raise RuntimeError('Native mask/silkscreen inspection export is unavailable; do not grade correspondence from missing evidence')
    side_pads = {side: {terminal: affine_transform(in_mm(entry['shape']), transform)
                        for terminal, entry in geometry['pad_geometry'].items() if layer in entry['layers']}
                 for side, layer in [('top', 1), ('bottom', 2)]}
    component_locations = collections.defaultdict(list)
    for reference, part in sorted(native['parts'].items()):
        placement = part['placement']
        side = 'bottom' if placement.get('layerId') == 2 else 'top'
        point = affine_transform(in_mm(Point(placement['x'], placement['y'])), transform)
        component_locations[side].append({'reference': reference, 'center_mm': list(point.coords[0])})
    comparisons = []
    observations = []
    for role in ROLES:
        if role not in expected:
            raise RuntimeError(f'Native editor surface inspection did not provide {role}; do not silently omit it')
        side = role.rsplit('_', 1)[1]
        sources = [artwork for artwork in artworks if artwork['role'] == role]
        for artwork in sources or [{'label': None, 'shape': GeometryCollection()}]:
            difference, missing, extra = geometric_difference(expected[role], artwork['shape'])
            observation = {'role': role, 'file': artwork['label'], 'file_present': artwork['label'] is not None,
                           'native_side_component_count': len(component_locations[side]), **difference}
            if role.startswith('mask'):
                observation['pad_openings'] = pad_opening_evidence(side_pads[side], expected[role], artwork['shape'])
            observations.append(observation)
            comparisons.append({'role': role, 'side': side, 'expected': expected[role], 'actual': artwork['shape'],
                                'missing': missing, 'extra': extra, 'observation': observation,
                                'pads': side_pads[side], 'components': component_locations[side]})
    unresolved = [role for role in ROLES if not any(artwork['role'] == role for artwork in artworks)]
    unknown = [artwork for artwork in artworks if artwork['role'] in ('mask_unknown', 'silkscreen_unknown')
               or (unresolved and artwork['role'] == 'unassigned' and artwork['label'] not in copper_files)]
    crosschecks = []
    intended_pads = {side: unary_union(list(pads.values())).intersection(expected['mask_' + side])
                     for side, pads in side_pads.items()} if unknown else {}
    expected_buffers = {role: expected[role].buffer(.025) for role in ROLES} if unknown else {}
    for artwork in unknown:
        roles = unresolved if artwork['role'] == 'unassigned' else [artwork['role'].replace('unknown', side) for side in ('top', 'bottom')]
        actual = artwork['shape']
        actual_buffer = actual.buffer(.025)
        for role in roles:
            side = role.rsplit('_', 1)[1]
            missing = expected[role].difference(actual_buffer)
            extra = actual.difference(expected_buffers[role])
            observation = {'file': artwork['label'], 'role': artwork['role'], 'possible_role_not_assignment': role,
                           'expected_area_mm2': round(expected[role].area, 5), 'actual_area_mm2': round(actual.area, 5),
                           'missing_area_mm2': round(missing.area, 5), 'extra_area_mm2': round(extra.area, 5),
                           'missing_bounds_mm': list(missing.bounds) if not missing.is_empty else None,
                           'extra_bounds_mm': list(extra.bounds) if not extra.is_empty else None}
            if role.startswith('mask'):
                uncovered = intended_pads[side].difference(actual_buffer)
                observation['native_exposed_pad_region_mm2'] = round(intended_pads[side].area, 5)
                observation['uncovered_pad_region_mm2'] = round(uncovered.area, 5)
                observation['uncovered_pad_bounds_mm'] = list(uncovered.bounds) if not uncovered.is_empty else None
            crosschecks.append(observation)
            comparisons.append({'role': role, 'side': side, 'expected': expected[role], 'actual': artwork['shape'],
                                'missing': missing, 'extra': extra, 'observation': observation,
                                'pads': side_pads[side], 'components': component_locations[side]})
    ambiguous_roles = {entry['possible_role_not_assignment'] for entry in crosschecks}
    observations = [({'role': entry['role'], 'file': None, 'role_unresolved_not_a_missing_file_finding': True,
                      'evidence': 'Use the named-file spatial crosschecks and submitted manufacturing index to resolve the role; absent intrinsic tags do not establish an absent deliverable.'}
                     if entry['file'] is None and entry['role'] in ambiguous_roles else entry) for entry in observations]
    images = render_surfaces(comparisons, affine_transform(outline, transform), stage)
    result = {'method': 'Actual positive Gerber mask openings and silk strokes against same-side pads and an independent editor export of this submitted native design. Native rule-based mask expansions, via tenting, footprint transforms, labels and glyphs are resolved by the installed editor. Native and production exports register ONLY by outline/drills; no surface is independently shifted, rotated or mirrored to fit. Each submitted surface file is inspected separately, never unioned to hide defects. Pad exposure excludes intentionally masked areas in the native export and does not require openings for all vias.',
            'interpretation': '0.025mm is the existing geometric export-rounding tolerance, not a score cutoff. Residuals alone do not prove an assembly defect: reasonable process expansion/reduction, pad-defined openings, font/stroke variation or harmless legend movement may be valid. Judge usable assembly meaning under original bands. Empty back layers with no required backside assembly content are valid. Native export is a candidate readback, NOT a protected reference or unique required CAM serialization.',
            'native_readbacks': readbacks, 'layers': observations,
            'unknown_side_files': [entry['label'] for entry in unknown],
            'image_selection': 'Four role-specific overview panels and two detail locations per role (largest discrepancy and assembly connector/component location). With multiple exports of a role, render the largest geometric residual; all selected files retain separate measurements. Maximum two images regardless of output size.'}
    if crosschecks:
        result['unassigned_surface_crosschecks'] = crosschecks
        result['unassigned_role_policy'] = 'Ordinary Gerber need not carry X2 layer tags or conventional filename suffixes. Every selected unassigned non-copper artwork is spatially compared with each unresolved mask/silk role, with the same fixed registration. These are alternative pairings, NOT role assignments or extra required layers. Resolve the actual pairing from the submitted manufacturing index/stack notes and grade that named file, not the best match irrespective of its declared use. Explicit side tags are never reassigned. Overview/detail panels show the closest geometric pairing only for intrinsically unresolved roles and label the actual source file; all pairings, including misplaced openings, remain in this table. A supplied file with the correct geometry and a documented side/role is not missing because it lacks a tag or preferred name. Unassigned document/paste/drawing layers need not match any mask/silk role. Selection is bounded upstream to48 unassigned files and2 per other role; maximum192 generic pairings plus the side-unknown pairs, no extra Judge calls.'
    return result, images


def draw_shape(axis, geometry, color, alpha=1):
    from matplotlib.collections import PatchCollection
    from matplotlib.path import Path as PlotPath
    from matplotlib.patches import PathPatch
    from shapely.geometry.polygon import orient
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
    axis.add_collection(PatchCollection(patches, facecolors=color, edgecolors='none', alpha=alpha))


def render_surfaces(comparisons, outline, stage):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plot
    from shapely.geometry import box
    chosen = []
    for role in ROLES:
        candidates = [entry for entry in comparisons if entry['role'] == role]
        explicit = [entry for entry in candidates if entry['observation']['role'] == role and entry['observation']['file'] is not None]
        ambiguous = [entry for entry in candidates if entry['observation']['file'] is not None]
        residual = lambda entry: entry['missing'].area + entry['extra'].area
        chosen.append(max(explicit, key=residual) if explicit else min(ambiguous, key=residual) if ambiguous else candidates[0])
    figure, axes = plot.subplots(2, 2, figsize=(16, 10), dpi=150)
    for axis, entry in zip(axes.flat, chosen):
        draw_shape(axis, unary_union(list(entry['pads'].values())), '#e3b66e', .6)
        draw_shape(axis, entry['expected'], '#40b9bb', .55)
        draw_shape(axis, entry['actual'], '#242424', .8)
        draw_shape(axis, entry['missing'], '#ee4035', .7)
        axis.set_xlim(outline.bounds[0] - 2, outline.bounds[2] + 2)
        axis.set_ylim(outline.bounds[1] - 2, outline.bounds[3] + 2)
        axis.set_aspect('equal')
        label = '\nPossible pairing: ' + Path(entry['observation']['file']).name[-64:] if entry['observation']['role'] != entry['role'] else ''
        axis.set_title(entry['role'] + '\nActual black; native cyan; missing red; pads tan' + label, fontsize=9)
    figure.tight_layout()
    overview = stage / 'assembly-surfaces.png'
    figure.savefig(overview)
    plot.close(figure)
    figure, axes = plot.subplots(4, 4, figsize=(16, 14), dpi=150)
    for row, entry in enumerate(chosen):
        residual = entry['missing'].union(entry['extra'])
        regions = list(residual.geoms) if hasattr(residual, 'geoms') else [residual]
        worst = max(regions, key=lambda region: region.area).representative_point() if not residual.is_empty else None
        components = sorted(entry['components'], key=lambda part: (not part['reference'].upper().startswith(('H', 'J', 'CN')), part['reference']))
        assembly = Point(components[0]['center_mm']) if components else outline.centroid
        centers = [worst if worst is not None else assembly, assembly]
        for index, center in enumerate(centers):
            window = box(center.x - 6, center.y - 6, center.x + 6, center.y + 6)
            for column, (source, title) in enumerate([(entry['expected'], 'Native editor readback'), (entry['actual'], 'ACTUAL PRODUCTION')]):
                axis = axes[row, index * 2 + column]
                draw_shape(axis, unary_union(list(entry['pads'].values())).intersection(window), '#e3b66e', .55)
                draw_shape(axis, source.intersection(window), '#161616')
                for component in components:
                    point = Point(component['center_mm'])
                    if window.contains(point):
                        axis.plot(point.x, point.y, '+', color='#2679ca', markersize=4)
                        axis.annotate(component['reference'], (point.x, point.y), color='#2679ca', fontsize=6)
                axis.set_xlim(window.bounds[0], window.bounds[2])
                axis.set_ylim(window.bounds[1], window.bounds[3])
                axis.set_aspect('equal')
                label = '\nCandidate: ' + Path(entry['observation']['file']).name[-64:] if column == 1 and entry['observation']['role'] != entry['role'] else ''
                axis.set_title(f"{entry['role']} {title}\n{'Largest residual' if index == 0 else 'Assembly location'}; blue labels are audit annotations" + label, fontsize=7)
    figure.tight_layout()
    detail = stage / 'assembly-surface-details.png'
    figure.savefig(detail)
    plot.close(figure)
    return [str(overview.resolve()), str(detail.resolve())]
