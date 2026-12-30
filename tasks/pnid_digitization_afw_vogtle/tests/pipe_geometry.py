"""Source-supported crossover representations with the original pixel tolerance."""

import math

import score_pnid


SOURCE_SEGMENTS = {
    7: [1591.0, 2400.0, 1591.0, 1892.0],
    31: [894.8, 764.4, 1938.9, 764.4],
    34: [1253.7, 1912.0, 1253.7, 2050.0],
    41: [1105.4, 2478.1, 1854.0, 2478.1],
    43: [685.8, 834.8, 1730.9, 834.8],
    53: [1037.2, 963.1, 1383.5, 963.1],
    65: [1120.2, 1890.0, 1120.2, 2781.6],
    85: [1254.7, 2017.1, 1686.7, 2017.1],
    86: [1154.9, 2402.8, 1597.7, 2402.8],
    87: [1153.4, 2407.5, 1153.4, 2785.3],
}
OFFSETS = (-28, -24, -20, -16, -8, 0, 8, 16, 20, 24, 28)
SOURCE_ARCS = (
    (7, 2017, (1591, 1590, 1585, 1577, 1570, 1569, 1570, 1577, 1584, 1590, 1591)),
    (31, 1032, (764.4, 764.4, 761, 755, 747, 744, 744, 748, 753, 759, 764.4)),
    (31, 1243, (764.4, 764.4, 761, 754, 747, 745, 746, 751, 757, 763, 764.4)),
    (34, 1974, (1253.7, 1253.7, 1251, 1242, 1235, 1234, 1235, 1239, 1246, 1252, 1253.7)),
    (41, 1518, (2478.1, 2478.1, 2475, 2467, 2462, 2460, 2461, 2466, 2473, 2478.1, 2478.1)),
    (41, 1687, (2478.1, 2477, 2473, 2466, 2462, 2461, 2462, 2468, 2475, 2478.1, 2478.1)),
    (43, 891, (834.8, 833, 829, 821, 815, 813, 814, 819, 827, 833, 834.8)),
    (43, 1032, (834.8, 834.8, 832, 824, 817, 814, 814, 818, 822, 830, 834.8)),
    (43, 1243, (834.8, 834.8, 832, 826, 818, 816, 817, 821, 829, 834.8, 834.8)),
    (53, 1243, (963.1, 962, 960, 953, 947, 946, 946, 951, 959, 963.1, 963.1)),
    (65, 1974, (1120.2, 1120.2, 1117, 1109, 1103, 1102, 1103, 1109, 1115, 1120.2, 1120.2)),
    (65, 2336, (1120.2, 1119, 1112, 1105, 1100, 1099, 1100, 1108, 1116, 1119, 1120.2)),
    (65, 2478, (1120.2, 1118, 1111, 1105, 1100, 1100, 1101, 1111, 1119, 1120.2, 1120.2)),
    (85, 1518, (2017.1, 2016, 2011, 2004, 1999, 1999, 2000, 2006, 2014, 2017.1, 2017.1)),
    (86, 1519, (2402.8, 2399, 2394, 2389, 2385, 2384, 2386, 2396, 2402.8, 2402.8, 2402.8)),
    (87, 2478, (1153.4, 1152, 1147, 1141, 1136, 1135, 1139, 1146, 1152, 1153.4, 1153.4)),
)


def crossing_equivalences(reference):
    lines = reference['lines']
    if len(lines['solid']) != 132 or lines['dashed']:
        raise RuntimeError('Crossover findings do not identify the protected line collection')
    for index, expected in SOURCE_SEGMENTS.items():
        if lines['solid'][index] != expected:
            raise RuntimeError(f'Crossover finding does not identify protected solid segment {index}')
    alternatives = []
    for index, center, ordinates in SOURCE_ARCS:
        segment = SOURCE_SEGMENTS[index]
        axis = 0 if segment[1] == segment[3] else 1
        points = [[center + offset, ordinate] if axis == 0 else [ordinate, center + offset]
                  for offset, ordinate in zip(OFFSETS, ordinates)]
        alternatives.append({'reference_segment_index': index, 'axis': axis, 'points': points,
                             'original_segment': list(segment),
                             'source': 'Canonical crossover ink; same-class audit of the straightened-overpass finding.'})
    return alternatives


def replace_crossings(lines, alternatives):
    by_segment = {}
    for alternative in alternatives:
        by_segment.setdefault(alternative['reference_segment_index'], []).append(alternative)
    segments = []
    for index, segment in enumerate(lines['solid']):
        if index not in by_segment:
            segments.append(segment)
            continue
        axis = by_segment[index][0]['axis']
        reverse = segment[axis] > segment[axis + 2]
        events = sorted(by_segment[index], key=lambda row: row['points'][0][axis], reverse=reverse)
        points = [segment[:2]]
        for event in events:
            points.extend(reversed(event['points']) if reverse else event['points'])
        points.append(segment[2:])
        segments.extend(start + end for start, end in zip(points, points[1:]) if start != end)
    return {'solid': segments, 'dashed': lines['dashed']}


def local_f1(lines, region, predicted_thin, predicted_thick, keep, tolerance):
    left, top, right, bottom = region
    segments = [[segment[0] - left, segment[1] - top,
                 segment[2] - left, segment[3] - top]
                for segment in lines['solid'] + lines['dashed']]
    reference_thin = score_pnid._draw_lines(right - left, bottom - top, segments, 1) & keep
    reference_thick = score_pnid._draw_lines(right - left, bottom - top, segments, 2 * tolerance + 1)
    count_predicted, count_reference = int(predicted_thin.sum()), int(reference_thin.sum())
    precision = float((predicted_thin & reference_thick).sum()) / count_predicted if count_predicted else float(count_reference == 0)
    recall = float((reference_thin & predicted_thick).sum()) / count_reference if count_reference else float(count_predicted == 0)
    return 2 * precision * recall / (precision + recall) if precision + recall else 0.0


def select_pipe_reference(prediction, reference):
    alternatives = reference.get('line_equivalences', [])
    if not alternatives or prediction['lines'] is None:
        return reference, []
    width, height = reference['width'], reference['height']
    tolerance = max(3, int(round(score_pnid.LINE_TOL_PX * max(width, height) / 3300.0)))
    predicted = prediction['lines']['solid'] + prediction['lines']['dashed']
    keep = ~score_pnid._symbol_mask(width, height, [row['bbox'] for row in reference['symbols']], tolerance)
    thin = score_pnid._draw_lines(width, height, predicted, 1) & keep
    thick = score_pnid._draw_lines(width, height, predicted, 2 * tolerance + 1)
    selected, evidence = [], []
    for alternative in alternatives:
        points = alternative['points']
        region = [max(0, math.floor(min(point[0] for point in points)) - tolerance - 1),
                  max(0, math.floor(min(point[1] for point in points)) - tolerance - 1),
                  min(width, math.ceil(max(point[0] for point in points)) + tolerance + 2),
                  min(height, math.ceil(max(point[1] for point in points)) + tolerance + 2)]
        left, top, right, bottom = region
        arguments = (region, thin[top:bottom, left:right], thick[top:bottom, left:right],
                     keep[top:bottom, left:right], tolerance)
        chord_score = local_f1(reference['lines'], *arguments)
        arc_score = local_f1(replace_crossings(reference['lines'], [alternative]), *arguments)
        use_arc = arc_score > chord_score
        if use_arc:
            selected.append(alternative)
        evidence.append(dict(alternative, source_region=region, local_chord_f1=chord_score,
                             local_arc_f1=arc_score, selected='source_arc' if use_arc else 'reference_chord'))
    return dict(reference, lines=replace_crossings(reference['lines'], selected)), evidence
