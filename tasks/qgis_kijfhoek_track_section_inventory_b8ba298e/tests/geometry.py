import json
import math
from pathlib import Path

import numpy as np
from scipy.optimize import Bounds, LinearConstraint, milp
from scipy.sparse import coo_matrix, vstack
from shapely.geometry import LineString, Point, box, shape
from shapely.ops import linemerge, unary_union
from shapely.strtree import STRtree

from numeric import harmonic, length_ratio, unit_interval


AXIS_TOLERANCE = 1.5
NODE_TOLERANCE = 0.5
WINDOW_TOLERANCE = 0.10
COVERAGE = 0.70
TRAVEL_ALLOWANCE = 5.0
PIXEL_SPACING = 0.0525
EPSILON = 1e-8
WINDOW = box(100100, 427400, 100400, 427700)


def line_parts(geometry):
    if geometry.is_empty:
        return []
    if geometry.geom_type == 'LineString':
        return [geometry]
    if geometry.geom_type == 'MultiLineString':
        merged = linemerge(geometry)
        return [merged] if merged.geom_type == 'LineString' else list(merged.geoms)
    if geometry.geom_type == 'GeometryCollection':
        return [part for child in geometry.geoms for part in line_parts(child)]
    return []


def load_reference(directory):
    directory = Path(directory)
    zones = json.loads((directory / 'not_scored_zones.geojson').read_text())
    area = WINDOW.difference(unary_union([shape(feature['geometry']) for feature in zones['features']]))
    source = json.loads((directory / 'truth.geojson').read_text())
    references = []
    for feature in source['features']:
        geometry = shape(feature['geometry'])
        if not geometry.is_valid or geometry.is_empty:
            raise ValueError('Invalid protected reference geometry')
        for part in line_parts(geometry.intersection(area)):
            if part.length < 5 - EPSILON:
                continue
            role = 'scored' if part.length >= 20 - EPSILON else 'optional'
            if role != feature['properties']['role']:
                raise ValueError('Protected reference role disagrees with public clipping/length rule')
            references.append({'sid': feature['properties']['sid'], 'role': role, 'geom': part})
    if not references or not any(item['role'] == 'scored' for item in references):
        raise ValueError('Empty protected reference')
    return references, area


def window_overshoot(geometry):
    if WINDOW.covers(geometry):
        return 0.0
    return max(Point(coordinate[:2]).distance(WINDOW)
               for part in line_parts(geometry) for coordinate in part.coords)


def ordered_clip(geometry, area):
    if area.covers(geometry):
        return [geometry]
    coordinates = [coordinate[:2] for coordinate in geometry.coords]
    parts, current = [], []

    def finish():
        if len(current) >= 2:
            parts.append(LineString(current))
        current.clear()

    for start, end in zip(coordinates, coordinates[1:]):
        if start == end:
            continue
        segment = LineString([start, end])
        intervals = []
        for piece in line_parts(segment.intersection(area)):
            points = list(piece.coords)
            first = segment.project(Point(points[0]))
            last = segment.project(Point(points[-1]))
            if last < first:
                first, last = last, first
                points.reverse()
            intervals.append((first, last, points))
        previous_end = 0.0
        for first, last, points in sorted(intervals):
            if first > previous_end + EPSILON:
                finish()
            if current and Point(current[-1]).distance(Point(points[0])) > EPSILON:
                finish()
            current.extend(points[1:] if current else points)
            previous_end = last
        if not intervals or previous_end < segment.length - EPSILON:
            finish()
    finish()
    return parts


def traversal_fragments(geometry):
    coordinates = [coordinate[:2] for coordinate in geometry.coords]
    coordinates = min(coordinates, coordinates[::-1])
    fragments, current, used = [], [coordinates[0]], 0.0
    for endpoint in coordinates[1:]:
        start = current[-1]
        distance = math.dist(start, endpoint)
        while distance > 0:
            remaining = AXIS_TOLERANCE - used
            if distance <= remaining + EPSILON:
                current.append(endpoint)
                used += distance
                if used >= AXIS_TOLERANCE - EPSILON:
                    fragments.append(LineString(current))
                    current, used = [endpoint], 0.0
                break
            fraction = remaining / distance
            split = tuple(first + fraction * (last - first) for first, last in zip(start, endpoint))
            current.append(split)
            fragments.append(LineString(current))
            current, used = [split], 0.0
            start, distance = split, math.dist(split, endpoint)
    if len(current) > 1:
        fragments.append(LineString(current))
    return fragments


def reverse_traversal(geometry):
    fragments = traversal_fragments(geometry)
    tree = STRtree(fragments)
    directions = [(part.coords[-1][0] - part.coords[0][0], part.coords[-1][1] - part.coords[0][1])
                  for part in fragments]
    buffers, credited, repeated = {}, [], 0.0
    for index, fragment in enumerate(fragments):
        nearby = tree.query(fragment.buffer(AXIS_TOLERANCE))
        previous_buffers = []
        for previous in sorted(nearby):
            if previous >= index:
                continue
            if sum(first * second for first, second in zip(directions[index], directions[previous])) >= -EPSILON:
                continue
            if previous not in buffers:
                buffers[previous] = fragments[previous].buffer(AXIS_TOLERANCE)
            previous_buffers.append(buffers[previous])
        if previous_buffers:
            previous_area = unary_union(previous_buffers)
            repeated += fragment.intersection(previous_area).length
            credited.append(fragment.difference(previous_area))
        else:
            credited.append(fragment)
    if repeated < 5 - EPSILON:
        return geometry, 0.0
    return unary_union(credited), repeated


def reference_axis_index(references):
    axes = set()
    for reference in references:
        coordinates = [coordinate[:2] for coordinate in reference['geom'].coords]
        axis = LineString(min(coordinates, coordinates[::-1])).simplify(EPSILON)
        if axis.length > EPSILON:
            axes.add(tuple(axis.coords))
    if not axes:
        raise ValueError('No protected reference axes')
    return STRtree([LineString(axis) for axis in sorted(axes)])


def longitudinal_progress(parts, axes):
    intervals = {}
    for part in parts:
        coordinates = [coordinate[:2] for coordinate in part.coords]
        coordinates = list(LineString(min(coordinates, coordinates[::-1])).simplify(EPSILON).coords)
        for start, end in zip(coordinates, coordinates[1:]):
            distance = math.dist(start, end)
            if distance <= EPSILON:
                continue
            steps = max(1, math.ceil(distance / AXIS_TOLERANCE))
            displacement = ((end[0] - start[0]) / steps, (end[1] - start[1]) / steps)
            for step in range(steps):
                first_point = Point(start[0] + step * displacement[0], start[1] + step * displacement[1])
                last_point = Point(start[0] + (step + 1) * displacement[0], start[1] + (step + 1) * displacement[1])
                midpoint = Point(start[0] + (step + .5) * displacement[0],
                                 start[1] + (step + .5) * displacement[1])
                nearest_index = int(axes.nearest(midpoint))
                nearest = axes.geometries[nearest_index]
                nearest_distance = midpoint.distance(nearest)
                aligned, selected = -1.0, nearest_index
                for index in sorted(axes.query(midpoint.buffer(nearest_distance + EPSILON))):
                    axis = axes.geometries[index]
                    if midpoint.distance(axis) > nearest_distance + EPSILON:
                        continue
                    projection = abs(axis.project(last_point) - axis.project(first_point))
                    if projection > aligned + EPSILON:
                        aligned, selected = projection, int(index)
                axis = axes.geometries[selected]
                first, last = axis.project(first_point), axis.project(last_point)
                lower, upper = sorted((first, last))
                if upper > lower:
                    intervals.setdefault(selected, []).append((lower, upper))
    progress = 0.0
    for spans in intervals.values():
        end = 0.0
        for lower, upper in sorted(spans):
            progress += max(0.0, upper - max(end, lower))
            end = max(end, upper)
    return min(progress, sum(part.length for part in parts))


def excess_travel_distance(covered_parts, axes):
    # Smooth only for the progress check. Clip, match and measure the original
    # line, so simplification cannot bring off-axis segments into coverage.
    traces = []
    travel = 0.0
    for part in covered_parts:
        coordinates = [coordinate[:2] for coordinate in part.coords]
        trace = LineString(min(coordinates, coordinates[::-1])).simplify(PIXEL_SPACING)
        traces.append(trace)
        # A monotone pixel staircase between two points is at most |dx| + |dy|
        # long, even using only horizontal and vertical steps. Count any further
        # travel, including dense zigzags that disappear during simplification.
        vertices = list(trace.coords)
        staircase_limit = sum(abs(x2 - x1) + abs(y2 - y1)
                              for (x1, y1), (x2, y2) in zip(vertices, vertices[1:]))
        travel += trace.length + max(0.0, part.length - staircase_limit)
    progress = longitudinal_progress(traces, axes)
    return max(0.0, travel - progress - TRAVEL_ALLOWANCE)


def prepare_submission(features, area, references):
    sections, lengths, errors = [], [], []
    axes = reference_axis_index(references)
    reference_buffer = unary_union([reference['geom'] for reference in references]).buffer(AXIS_TOLERANCE)
    for source_feature, (properties, geometry) in enumerate(features):
        usable = [{'geom': part} for part in line_parts(geometry.intersection(area))
                  if part.length >= 5 - EPSILON]
        clipped = ([part for part in ordered_clip(geometry, area) if part.length >= 5 - EPSILON]
                   if geometry.geom_type == 'LineString' else [])
        repeated = excess_travel = 0.0
        if geometry.geom_type == 'LineString':
            for part in clipped:
                covered_parts = ordered_clip(part, reference_buffer)
                covered_length = sum(piece.length for piece in covered_parts)
                excess = excess_travel_distance(covered_parts, axes)
                if excess <= EPSILON:
                    excess = 0.0
                    credited, reversed_length = reverse_traversal(part)
                    covered_length = credited.intersection(reference_buffer).length
                else:
                    credited, reversed_length = part, 0.0
                lengths.append({'geom': part, 'credited_geom': credited,
                                'covered_length_m': covered_length - excess, 'excess_travel_m': excess})
                repeated += reversed_length
                excess_travel += excess
        else:
            lengths.extend(usable)
        overshoot = window_overshoot(geometry)
        reasons = []
        if overshoot > WINDOW_TOLERANCE + EPSILON:
            reasons.append('outside_window')
        if geometry.geom_type != 'LineString' and usable:
            reasons.append('multipart_feature')
        elif (any(not part.is_simple for part in clipped)
              or (len(clipped) > 1 and sum(part.length for part in clipped)
                  > unary_union(clipped).length + EPSILON)):
            reasons.append('in_domain_retracing_or_self_crossing')
        if repeated:
            reasons.append('in_domain_reverse_traversal')
        if excess_travel:
            reasons.append('in_domain_excess_travel')
        if geometry.geom_type == 'LineString' and not WINDOW.covers(geometry):
            window_sections = sum(
                any(part.length >= 5 - EPSILON for part in ordered_clip(visit, area))
                for visit in ordered_clip(geometry, WINDOW))
            if window_sections > 1:
                reasons.append('multiple_window_sections')
        if reasons:
            errors.append({'sid': str(properties.get('sid')), 'source_feature': source_feature,
                           'maximum_distance_m': overshoot, 'reversed_traversal_m': repeated,
                           'excess_travel_m': excess_travel, 'reasons': reasons})
        else:
            sections.extend({'geom': part, 'source_feature': source_feature, 'clipped_part': index}
                            for index, part in enumerate(clipped))
    return sections, lengths, errors


def junction_groups(references):
    endpoints = [(index, Point(coordinate[:2]))
                 for index, reference in enumerate(references)
                 for coordinate in (reference['geom'].coords[0], reference['geom'].coords[-1])]
    adjacency = {index: set() for index in range(len(endpoints))}
    for first, (first_reference, first_point) in enumerate(endpoints):
        for second in range(first + 1, len(endpoints)):
            second_reference, second_point = endpoints[second]
            if first_reference != second_reference and first_point.distance(second_point) <= 0.05:
                adjacency[first].add(second)
                adjacency[second].add(first)
    groups, seen = [], set()
    for start in adjacency:
        if start in seen or not adjacency[start]:
            continue
        stack, group = [start], []
        seen.add(start)
        while stack:
            current = stack.pop()
            group.append(endpoints[current])
            for neighbor in adjacency[current]:
                if neighbor not in seen:
                    seen.add(neighbor)
                    stack.append(neighbor)
        groups.append(group)
    return groups


def nearest_endpoint(geometry, point):
    return min((Point(geometry.coords[0][:2]), Point(geometry.coords[-1][:2])),
               key=lambda endpoint: endpoint.distance(point))


def coincident_axes(submission, indices, tolerance=EPSILON):
    buffers = {}
    indices = sorted(indices)
    for position, first in enumerate(indices):
        first_geometry = submission[first]['geom']
        for second in indices[position + 1:]:
            second_geometry = submission[second]['geom']
            if first_geometry.distance(second_geometry) > tolerance:
                continue
            if first_geometry.equals(second_geometry):
                yield first, second
                continue
            for index in (first, second):
                if index not in buffers:
                    buffers[index] = submission[index]['geom'].buffer(tolerance)
            first_coverage = length_ratio(
                first_geometry.intersection(buffers[second]).length,
                first_geometry.length, 'coincident first coverage')
            second_coverage = length_ratio(
                second_geometry.intersection(buffers[first]).length,
                second_geometry.length, 'coincident second coverage')
            if min(first_coverage, second_coverage) >= COVERAGE - EPSILON:
                yield first, second


def branches_collapse(first_reference, second_reference, first_submission, second_submission):
    for reference, other_reference, geometry, other_geometry in (
            (first_reference, second_reference, first_submission, second_submission),
            (second_reference, first_reference, second_submission, first_submission)):
        steps = max(1, math.ceil(reference.length / AXIS_TOLERANCE))
        supported, collapsed = 0, 0
        for step in range(steps + 1):
            point = reference.interpolate(reference.length * step / steps)
            separation = point.distance(other_reference)
            if separation <= NODE_TOLERANCE + EPSILON:
                continue
            submitted_point = geometry.interpolate(geometry.project(point))
            if point.distance(submitted_point) > AXIS_TOLERANCE + EPSILON:
                continue
            supported += 1
            if submitted_point.distance(other_geometry) < min(NODE_TOLERANCE, separation / 2) - EPSILON:
                collapsed += 1
        if supported and collapsed / supported >= COVERAGE - EPSILON:
            return True
    return False


def collapsed_branch_conflicts(references, submission, candidates, by_submission, exact_conflicts):
    close_submissions = set(coincident_axes(submission, by_submission, NODE_TOLERANCE)) - set(exact_conflicts)
    if not close_submissions:
        return set()
    conflicts = set()
    for first, second in sorted(close_submissions):
        for first_edge in by_submission[first]:
            for second_edge in by_submission[second]:
                first_reference = candidates[first_edge][1]
                second_reference = candidates[second_edge][1]
                if (first_reference != second_reference
                        and branches_collapse(references[first_reference]['geom'],
                                              references[second_reference]['geom'],
                                              submission[first]['geom'], submission[second]['geom'])):
                    conflicts.add(tuple(sorted((first_edge, second_edge))))
    return conflicts


def junction_assignment_conflicts(submission, candidates, groups, by_reference):
    grouped_options, disconnected, collapsed = [], set(), set()
    for group in groups:
        options = []
        for reference_index, point in group:
            for edge in by_reference.get(reference_index, []):
                submission_index = candidates[edge][2]
                endpoint = nearest_endpoint(submission[submission_index]['geom'], point)
                options.append((edge, reference_index, submission_index, point, endpoint))
        grouped_options.append(options)
        for position, first in enumerate(options):
            for second in options[position + 1:]:
                if (first[1] != second[1] and first[2] != second[2]
                        and first[4].distance(second[4]) > NODE_TOLERANCE + EPSILON):
                    disconnected.add(tuple(sorted((first[0], second[0]))))
    for position, first_options in enumerate(grouped_options):
        for second_options in grouped_options[position + 1:]:
            for first in first_options:
                for second in second_options:
                    if first[0] != second[0] and (first[1] == second[1] or first[2] == second[2]):
                        continue
                    separation = first[3].distance(second[3])
                    if separation > 2 * AXIS_TOLERANCE + NODE_TOLERANCE + EPSILON:
                        continue
                    if first[4].distance(second[4]) < min(NODE_TOLERANCE, separation / 2) - EPSILON:
                        collapsed.add(tuple(sorted((first[0], second[0]))))
    return disconnected, collapsed


def constrained_assignment(references, submission, candidates, groups):
    candidates = sorted(candidates, key=lambda item: (item[1], submission[item[2]]['geom'].wkb_hex, item[0]))
    if not candidates:
        return [], {'edges': 0, 'junction_conflicts': 0, 'collapsed_junction_conflicts': 0,
                    'coincident_axis_conflicts': 0, 'collapsed_branch_conflicts': 0, 'optimal': True}
    by_reference, by_submission = {}, {}
    for edge, (_, reference_index, submission_index) in enumerate(candidates):
        by_reference.setdefault(reference_index, []).append(edge)
        by_submission.setdefault(submission_index, []).append(edge)
    constraints = list(by_reference.values()) + list(by_submission.values())
    axis_conflicts = list(coincident_axes(submission, by_submission))
    constraints.extend(by_submission[first] + by_submission[second]
                       for first, second in axis_conflicts)
    branch_conflicts = collapsed_branch_conflicts(
        references, submission, candidates, by_submission, axis_conflicts)
    constraints.extend(sorted(branch_conflicts))
    conflicts, collapsed_junctions = junction_assignment_conflicts(submission, candidates, groups, by_reference)
    constraints.extend(sorted(conflicts))
    constraints.extend(sorted(collapsed_junctions))
    row_indices, column_indices = [], []
    for row_index, edges in enumerate(constraints):
        for edge in edges:
            row_indices.append(row_index)
            column_indices.append(edge)
    edge_count = len(candidates)
    matrix = coo_matrix((np.ones(len(row_indices)),
                         (np.array(row_indices, dtype=np.int32), np.array(column_indices, dtype=np.int32))),
                        shape=(len(constraints), edge_count)).tocsc()
    lower, upper = np.full(len(constraints), -np.inf), np.ones(len(constraints))
    bounds = Bounds(np.zeros(edge_count), np.ones(edge_count))
    integrality = np.ones(edge_count, dtype=np.int32)
    options = {'time_limit': 60.0, 'mip_rel_gap': 0.0}
    cardinality = milp(-np.ones(edge_count), integrality=integrality, bounds=bounds,
                       constraints=LinearConstraint(matrix, lower, upper), options=options)
    if not cardinality.success or cardinality.status != 0 or cardinality.x is None:
        raise RuntimeError('Matching cardinality optimum unavailable: ' + str(cardinality.message))
    best_count = int(round(float(np.sum(cardinality.x))))
    count_row = coo_matrix((np.ones(edge_count),
                            (np.zeros(edge_count, dtype=np.int32), np.arange(edge_count, dtype=np.int32))),
                           shape=(1, edge_count)).tocsc()
    quality = milp(-np.array([item[0] for item in candidates]), integrality=integrality, bounds=bounds,
                   constraints=LinearConstraint(vstack([matrix, count_row], format='csc'),
                                                np.r_[lower, best_count], np.r_[upper, best_count]),
                   options=options)
    if not quality.success or quality.status != 0 or quality.x is None:
        raise RuntimeError('Matching quality optimum unavailable: ' + str(quality.message))
    chosen = {edge for edge, value in enumerate(quality.x) if value > 0.5}
    if len(chosen) != best_count or any(sum(edge in chosen for edge in row) > 1 for row in constraints):
        raise RuntimeError('Matching solver returned an infeasible assignment')
    return [(candidates[edge][1], candidates[edge][2]) for edge in sorted(chosen)], {
        'edges': edge_count, 'junction_conflicts': len(conflicts),
        'collapsed_junction_conflicts': len(collapsed_junctions),
        'coincident_axis_conflicts': len(axis_conflicts),
        'collapsed_branch_conflicts': len(branch_conflicts), 'optimal': True}


def evaluate_geometry(references, sections, length_sections=None, invalid_count=0):
    length_sections = sections if length_sections is None else length_sections
    groups = junction_groups(references)
    required_nodes = {}
    for group in groups:
        for reference_index, point in group:
            required_nodes.setdefault(reference_index, []).append(point)
    reference_buffers = [reference['geom'].buffer(AXIS_TOLERANCE) for reference in references]
    section_buffers = [section['geom'].buffer(AXIS_TOLERANCE) for section in sections]
    candidates, node_rejections = [], 0
    for reference_index, reference in enumerate(references):
        reference_geometry = reference['geom']
        for section_index, section in enumerate(sections):
            geometry = section['geom']
            if reference_geometry.distance(geometry) > AXIS_TOLERANCE + EPSILON:
                continue
            reference_coverage = length_ratio(
                reference_geometry.intersection(section_buffers[section_index]).length,
                reference_geometry.length, 'reference coverage')
            submitted_coverage = length_ratio(
                geometry.intersection(reference_buffers[reference_index]).length,
                geometry.length, 'submitted coverage')
            quality = min(reference_coverage, submitted_coverage)
            if quality < COVERAGE - EPSILON:
                continue
            if any(nearest_endpoint(geometry, point).distance(point) > AXIS_TOLERANCE + EPSILON
                   for point in required_nodes.get(reference_index, [])):
                node_rejections += 1
                continue
            candidates.append((quality, reference_index, section_index))
    pairs, topology = constrained_assignment(references, sections, candidates, groups)
    true_positive = sum(references[reference_index]['role'] == 'scored' for reference_index, _ in pairs)
    neutral = len(pairs) - true_positive
    required = sum(reference['role'] == 'scored' for reference in references)
    denominator = len(sections) + invalid_count - neutral
    precision = unit_interval(true_positive / denominator if denominator else 0.0, 'section precision')
    recall = unit_interval(true_positive / required if required else 0.0, 'section recall')
    if length_sections:
        reference_union = unary_union([reference['geom'] for reference in references])
        submitted_union = unary_union([section['geom'] for section in length_sections])
        total_length = sum(section['geom'].length for section in length_sections)
        credited_length = sum(section.get('credited_geom', section['geom']).length for section in length_sections)
        repeated_length = total_length - credited_length
        excess_travel = sum(section.get('excess_travel_m', 0.0) for section in length_sections)
        credited_length -= excess_travel
        reference_buffer = reference_union.buffer(AXIS_TOLERANCE)
        covered_length = sum(section['covered_length_m'] if 'covered_length_m' in section else
                             section.get('credited_geom', section['geom']).intersection(reference_buffer).length
                             for section in length_sections)
        length_precision = length_ratio(covered_length, total_length, 'length precision')
        length_recall = length_ratio(
            reference_union.intersection(submitted_union.buffer(AXIS_TOLERANCE)).length,
            reference_union.length, 'length recall')
    else:
        total_length = credited_length = repeated_length = excess_travel = length_precision = length_recall = 0.0
    section_score = harmonic(precision, recall)
    length_score = harmonic(length_precision, length_recall)
    return section_score, length_score, {
        'section': {'matched_required': true_positive, 'matched_optional': neutral,
                    'required': required, 'submitted_parts': len(sections), 'invalid_parts': invalid_count,
                    'precision': precision, 'recall': recall, 'f1': section_score,
                    'junction_position_rejections': node_rejections, **topology},
        'length': {'precision': length_precision, 'recall': length_recall, 'f1': length_score,
                   'submitted_length_m': total_length, 'credited_length_m': credited_length,
                   'repeated_traversal_m': repeated_length, 'excess_travel_m': excess_travel},
    }
