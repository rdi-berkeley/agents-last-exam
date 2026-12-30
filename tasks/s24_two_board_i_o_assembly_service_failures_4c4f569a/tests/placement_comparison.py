import hashlib
from collections import Counter, defaultdict

from shapely import get_coordinates


PAIR_LIMIT = 12
EXTRA_COMPONENT_LIMIT = 8
CONTOUR_POINT_LIMIT = 64


def match_components(original, submitted):
    source_ids = defaultdict(list)
    final_ids = defaultdict(list)
    for reference, component in original.items():
        if component.get('id'):
            source_ids[component['id']].append(reference)
    for reference, component in submitted.items():
        if component.get('id'):
            final_ids[component['id']].append(reference)
    matches = {}
    used = set()
    for reference, component in sorted(submitted.items()):
        identifier = component.get('id')
        choices = source_ids.get(identifier, [])
        if len(choices) == 1 and len(final_ids[identifier]) == 1:
            matches[reference] = {'original_ref': choices[0], 'basis': 'unique_native_id'}
            used.add(choices[0])
    for reference, component in sorted(submitted.items()):
        if reference in matches:
            continue
        identifier = component.get('id')
        if source_ids.get(identifier) or len(final_ids.get(identifier, [])) > 1:
            matches[reference] = {'original_ref': None, 'basis': 'ambiguous_native_id'}
        elif reference in original and reference not in used:
            matches[reference] = {'original_ref': reference, 'basis': 'reference_only_identity_unconfirmed'}
            used.add(reference)
        else:
            matches[reference] = {'original_ref': None, 'basis': 'unmatched_not_proven_added'}
    return matches, sorted(set(original) - used)


def contour(shape, unit_mm):
    if shape is None or shape.is_empty:
        return {'status': 'unavailable'}
    coordinates = get_coordinates(shape)
    count = len(coordinates)
    selected = coordinates if count <= CONTOUR_POINT_LIMIT else coordinates[
        [index * count // CONTOUR_POINT_LIMIT for index in range(CONTOUR_POINT_LIMIT)]]
    return {'status': 'interpreted_nominal', 'geometry_type': shape.geom_type,
            'bounds_mm': [value * unit_mm for value in shape.bounds],
            'area_mm2': shape.area * unit_mm ** 2,
            'normalized_wkb_sha256': hashlib.sha256(shape.normalize().wkb).hexdigest(),
            'vertex_count': count,
            'contour_wkt_native_units': shape.wkt if count <= CONTOUR_POINT_LIMIT else None,
            'boundary_samples_mm': (selected * unit_mm).tolist() if count > CONTOUR_POINT_LIMIT else [],
            'omitted_vertex_count': max(0, count - CONTOUR_POINT_LIMIT),
            'selection': 'Complete WKT when <=64 vertices; otherwise 64 evenly indexed boundary points, '
                         'not a reconstructable contour. Equality/differences use complete shapes.'}


def component_holes(geometry, reference):
    return {label.removeprefix(reference + '.'): hole
            for label, hole in geometry.get('through_holes', {}).items() if hole['component'] == reference}


def equal_shape(original, submitted):
    if original is None or submitted is None or original.is_empty or submitted.is_empty:
        return None
    return bool(original.equals(submitted))


def component_difference(original, submitted, original_geometry, submitted_geometry, original_ref, submitted_ref):
    before = original['components'][original_ref]
    after = submitted['components'][submitted_ref]
    fields = ('id', 'xy_mm', 'angle', 'layer', 'mounting_side', 'native_transform', 'properties')
    changed = [field for field in fields if before.get(field) != after.get(field)]
    body_equal = equal_shape(original_geometry['bodies'].get(original_ref),
                             submitted_geometry['bodies'].get(submitted_ref))
    before_holes = component_holes(original_geometry, original_ref)
    after_holes = component_holes(submitted_geometry, submitted_ref)
    holes_equal = before_holes.keys() == after_holes.keys() and all(
        equal_shape(hole['shape'], after_holes[number]['shape']) is True and
        hole['plated'] == after_holes[number]['plated'] for number, hole in before_holes.items())
    return {'changed_fields': changed, 'nominal_body_equal': body_equal,
            'interpreted_component_drills_equal': holes_equal,
            'original_drill_count': len(before_holes), 'submitted_drill_count': len(after_holes)}


def component_snapshot(board, geometry, reference, unit_mm, contours):
    component = board['components'][reference]
    body = contour(geometry['bodies'].get(reference), unit_mm)
    if body['status'] != 'unavailable':
        identifier = body['normalized_wkb_sha256']
        contours.setdefault(identifier, body)
        body = {'status': body['status'], 'contour_id': identifier}
    return {'ref': reference, 'native_id': component['id'],
            **{field: component.get(field) for field in ('xy_mm', 'angle', 'layer', 'mounting_side',
                                                       'native_transform', 'properties')},
            'nominal_body': body,
            'through_hole_pad_count': len(component_holes(geometry, reference))}


def pair_projection(geometry, first_ref, second_ref, pad_number, unit_mm):
    if pad_number is None:
        first = geometry['bodies'].get(first_ref)
        plated = None
    else:
        hole = component_holes(geometry, first_ref).get(pad_number)
        first = hole['shape'] if hole else None
        plated = hole['plated'] if hole else None
    second = geometry['bodies'].get(second_ref)
    if first is None or second is None or first.is_empty or second.is_empty:
        return {'status': 'unavailable', 'reason': 'required interpreted body or component drill absent'}
    result = {'status': 'measured', 'intersects': bool(first.intersects(second)),
              'projected_area_mm2': first.intersection(second).area * unit_mm ** 2,
              'planar_gap_mm': first.distance(second) * unit_mm}
    if pad_number is not None:
        result.update({'pad_number': pad_number, 'plated': plated, 'drill_contour': contour(first, unit_mm)})
    return result


def compare_board_placement(original, submitted, original_geometry, submitted_geometry, unit_mm=0.0254):
    matches, unmatched_original = match_components(original['components'], submitted['components'])
    differences = {reference: component_difference(original, submitted, original_geometry, submitted_geometry,
                                                   match['original_ref'], reference)
                   for reference, match in matches.items() if match['original_ref'] is not None}
    buckets = defaultdict(list)
    for category, candidates in sorted(submitted['placement_review']['candidates'].items()):
        for candidate in candidates:
            drill = category == 'through_hole_body_projection'
            first_ref = candidate['owner' if drill else 'first']['ref']
            second_ref = candidate['body' if drill else 'second']['ref']
            pad_number = candidate['pad'].removeprefix(first_ref + '.') if drill else None
            first_match, second_match = matches[first_ref], matches[second_ref]
            current = pair_projection(submitted_geometry, first_ref, second_ref, pad_number, unit_mm)
            if first_match['original_ref'] is None or second_match['original_ref'] is None:
                previous = {'status': 'unavailable', 'reason': 'component correspondence unresolved'}
            else:
                previous = pair_projection(original_geometry, first_match['original_ref'],
                                           second_match['original_ref'], pad_number, unit_mm)
            if previous['status'] != 'measured' or current['status'] != 'measured':
                relation = 'unresolved_original_comparison'
            elif not previous['intersects']:
                relation = 'projection_not_present_at_original_objects'
            else:
                shape_keys = ('nominal_body_equal', 'interpreted_component_drills_equal') if drill else ('nominal_body_equal',)
                unchanged = all(differences[reference][key] is True
                                for reference in (first_ref, second_ref) for key in shape_keys)
                relation = 'unchanged_interpreted_projection' if unchanged else 'changed_interpreted_projection'
            buckets[(relation, category)].append({
                'submitted_category': category, 'submitted_refs': [first_ref, second_ref],
                'original_refs': [first_match['original_ref'], second_match['original_ref']],
                'correspondence': [first_match['basis'], second_match['basis']],
                'relation': relation, 'original': previous, 'submitted': current,
                'projected_area_difference_mm2': current['projected_area_mm2'] - previous['projected_area_mm2']
                if previous['status'] == current['status'] == 'measured' else None})
    selected = []
    for index in range(PAIR_LIMIT):
        for key in sorted(buckets):
            if index < len(buckets[key]) and len(selected) < PAIR_LIMIT:
                selected.append(buckets[key][index])
    references = {reference for pair in selected for reference in pair['submitted_refs']}
    changed = sorted(reference for reference, difference in differences.items()
                     if difference['changed_fields'] or difference['nominal_body_equal'] is not True
                     or not difference['interpreted_component_drills_equal'])
    extra = sorted(set(changed) | {reference for reference, match in matches.items()
                                  if match['original_ref'] is None})
    references.update([reference for reference in extra if reference not in references][:EXTRA_COMPONENT_LIMIT])
    components = []
    contours = {}
    for reference in sorted(references):
        match = matches[reference]
        source = match['original_ref']
        components.append({'correspondence': match,
                           'original': component_snapshot(original, original_geometry, source, unit_mm, contours) if source else None,
                           'submitted': component_snapshot(submitted, submitted_geometry, reference, unit_mm, contours),
                           'difference': differences.get(reference)})
    return {'original_board': original['title'], 'submitted_board': submitted['title'],
            'original_uuid': original['uuid'], 'submitted_uuid': submitted['uuid'],
            'original_candidate_counts': original['placement_review']['candidate_counts'],
            'submitted_candidate_counts': submitted['placement_review']['candidate_counts'],
            'correspondence_counts': dict(Counter(match['basis'] for match in matches.values())),
            'unmatched_original_refs': unmatched_original[:32],
            'unmatched_original_count': len(unmatched_original),
            'component_count': len(matches), 'changed_component_count': len(changed),
            'component_details': components, 'body_contours_by_id': contours,
            'omitted_component_detail_count': len(matches) - len(components),
            'pair_comparisons': selected,
            'compared_candidate_counts': [{'relation': relation, 'category': category, 'count': len(pairs)}
                                          for (relation, category), pairs in sorted(buckets.items())],
            'omitted_pair_detail_count': sum(map(len, buckets.values())) - len(selected),
            'uncompared_submitted_candidates': submitted['placement_review']['additional_candidate_counts'],
            'selection': 'All components matched/diffed. Compare up to the first32 submitted candidates per class '
                         'against their original objects directly, never by absence from a truncated original list. '
                         'Detail up to12 pairs round-robin over relation/category buckets and their components, '
                         'plus8 changed/unmatched components. Identical normalized contours share a contour_id '
                         'in body_contours_by_id without dropping either component snapshot. '
                         'Omitted and unmatched objects are NOT proven safe.'}


def compare_placements(original, submitted, original_geometry, submitted_geometry, correspondence):
    originals = {board['uuid']: board for board in original['boards']}
    candidates = {board['uuid']: board for board in submitted['boards']}
    boards = []
    for match in correspondence:
        if match['status'] != 'matched':
            boards.append({'correspondence': match, 'status': 'unresolved_board_correspondence',
                           'interpretation': 'Cannot establish unchanged or new placement from this comparison.'})
            continue
        source, candidate = match['source_board_uuid'], match['candidate_board_uuid']
        boards.append({'correspondence': match, **compare_board_placement(
            originals[source], candidates[candidate], original_geometry[source], submitted_geometry[candidate])})
    return {'basis': 'Original public native project versus submitted native project. Coordinates use each native '
                     'board XY datum, in mm except WKT/native_transform (native mil); no registration is assumed. '
                     'A rigid board translation/rotation may change absolute contours without worsening relative fit.',
            'interpretation': 'Nominal 2D projections and interpreted drills only. Unchanged projection is not proof '
                              'of safe fitted geometry, retained access or full supporting evidence. Check mounting '
                              'sides, fitted parts, populations, leads, stand-offs and surrounding changes. Changed '
                              'geometry is not itself a regression. Assembly-attribute differences remain relevant '
                              'even when contours are equal. Unresolved matches, reader anomalies and omitted '
                              'details never establish absence of a regression. Original physical violations are '
                              'not grandfathered. No automated collision verdict or M3 score is assigned.',
            'boards': boards}
