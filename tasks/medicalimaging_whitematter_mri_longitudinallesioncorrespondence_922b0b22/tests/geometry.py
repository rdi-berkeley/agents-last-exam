import gzip
import hashlib
import math
import re
import zlib
from fractions import Fraction

import nibabel as nib
import numpy as np
from scipy import ndimage
from scipy.spatial import cKDTree

from contract import VISITS
from scoring import quality_score


class InvalidCandidate(ValueError):
    pass


def sha(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def load_labels(path, basis):
    try:
        image = nib.load(path)
        if image.shape != basis.shape or image.header.get_xyzt_units()[0] != 'mm':
            raise InvalidCandidate('Label dimensions or spatial units differ from the input')
        spatial, code = image.get_sform(coded=True)
        if not code or not np.allclose(spatial, basis.affine, atol=0.0001, rtol=0):
            raise InvalidCandidate('Missing or mismatched coded sform')
        spatial, code = image.get_qform(coded=True)
        if code and not np.allclose(spatial, basis.affine, atol=0.0001, rtol=0):
            raise InvalidCandidate('Mismatched coded qform')
        labels = np.asanyarray(image.dataobj)
        if image.header.get_data_dtype().kind not in 'ui' or labels.dtype.kind not in 'ui':
            raise InvalidCandidate('Labels must be unscaled integers')
        if not np.isin(labels, [0, 1, 2, 3]).all():
            raise InvalidCandidate('Label outside 0..3')
        return labels
    except (nib.filebasedimages.ImageFileError, gzip.BadGzipFile, EOFError, ValueError, zlib.error) as error:
        raise InvalidCandidate(str(error)) from error
    except OSError as error:
        if error.errno is None and re.match(r'Expected \d+ bytes, got \d+ bytes from', str(error)):
            raise InvalidCandidate(str(error)) from error
        raise


def visit_masks(labels):
    return ((labels == 1) | (labels == 2), (labels == 2) | (labels == 3))


def components(mask, affine, prefix):
    raw, total = ndimage.label(mask, structure=np.ones((3, 3, 3), dtype=bool))
    positions = np.flatnonzero(raw)
    codes = raw.ravel()[positions]
    sizes = np.bincount(codes, minlength=total + 1)
    first = np.full(total + 1, raw.size, dtype=np.int64)
    np.minimum.at(first, codes, positions)
    ordered = sorted(range(1, total + 1), key=lambda code: (-sizes[code], first[code]))
    relabel = np.zeros(total + 1, dtype=np.int32)
    relabel[ordered] = np.arange(1, total + 1)
    coordinates = np.unravel_index(positions, raw.shape)
    centroids = np.column_stack([
        np.bincount(codes, weights=axis, minlength=total + 1)[ordered] / sizes[ordered]
        for axis in coordinates
    ])
    voxel_mm3 = abs(float(np.linalg.det(affine[:3, :3])))
    rows = []
    for ordinal, (code, centroid) in enumerate(zip(ordered, centroids), 1):
        rows.append({'id': f'{prefix}{ordinal:03d}', 'code': ordinal, 'count': int(sizes[code]),
                     'volume_mm3': float(sizes[code] * voxel_mm3),
                     'first_ijk': [int(value) for value in np.unravel_index(first[code], raw.shape)],
                     'centroid_ras_mm': (affine[:3, :3] @ centroid + affine[:3, 3]).tolist()})
    return relabel[raw], rows


def graph(baseline_map, followup_map, baseline_rows, followup_rows, voxel_mm3):
    overlap = (baseline_map > 0) & (followup_map > 0)
    pairs, counts = np.unique(np.column_stack((baseline_map[overlap], followup_map[overlap])),
                              axis=0, return_counts=True)
    edges = []
    neighbors = {row['id']: set() for row in baseline_rows + followup_rows}
    for (baseline_code, followup_code), count in zip(pairs, counts):
        baseline = baseline_rows[int(baseline_code) - 1]
        followup = followup_rows[int(followup_code) - 1]
        ratio = int(count) / min(baseline['count'], followup['count'])
        if count * voxel_mm3 < 5.0 or ratio < 0.25:
            continue
        neighbors[baseline['id']].add(followup['id'])
        neighbors[followup['id']].add(baseline['id'])
        edges.append({'baseline': baseline['id'], 'followup': followup['id'],
                      'intersection_voxels': int(count), 'overlap_fraction_smaller': ratio,
                      'dice': 2 * int(count) / (baseline['count'] + followup['count'])})
    visited = set()
    groups = []
    for anchor in sorted(neighbors):
        if anchor in visited:
            continue
        members = {anchor}
        pending = [anchor]
        while pending:
            fresh = neighbors[pending.pop()] - members
            members.update(fresh)
            pending.extend(sorted(fresh))
        visited.update(members)
        baseline = sorted(member for member in members if member.startswith('A'))
        followup = sorted(member for member in members if member.startswith('B'))
        if not baseline:
            kind = 'FollowupUnmatched'
        elif not followup:
            kind = 'BaselineUnmatched'
        elif len(baseline) == len(followup) == 1:
            kind = 'OneToOne'
        elif len(baseline) == 1:
            kind = 'Split'
        elif len(followup) == 1:
            kind = 'Merge'
        else:
            kind = 'Complex'
        groups.append({'id': f'G{len(groups) + 1:03d}', 'type': kind,
                       'baseline': baseline, 'followup': followup})
    return edges, groups


def quantify(labels, affine):
    baseline_map, baseline = components(visit_masks(labels)[0], affine, 'A')
    followup_map, followup = components(visit_masks(labels)[1], affine, 'B')
    voxel_mm3 = abs(float(np.linalg.det(affine[:3, :3])))
    edges, groups = graph(baseline_map, followup_map, baseline, followup, voxel_mm3)
    return {'numbered': (baseline_map, followup_map), 'components': (baseline, followup),
            'edges': edges, 'groups': groups, 'voxel_mm3': voxel_mm3}


def shape_scores(candidate, reference, affine):
    candidate_size, reference_size = int(candidate.sum()), int(reference.sum())
    if not candidate_size or not reference_size:
        agreement = float(candidate_size == reference_size)
        return {'dice': agreement, 'boundary': agreement}

    def boundary_points(mask):
        outline = mask & ~ndimage.binary_erosion(mask, structure=ndimage.generate_binary_structure(3, 1))
        return np.argwhere(outline) @ affine[:3, :3].T + affine[:3, 3]

    candidate_points, reference_points = boundary_points(candidate), boundary_points(reference)
    hits = np.count_nonzero(cKDTree(reference_points).query(candidate_points)[0] <= 2.0)
    hits += np.count_nonzero(cKDTree(candidate_points).query(reference_points)[0] <= 2.0)
    return {'dice': float(2 * np.count_nonzero(candidate & reference) / (candidate_size + reference_size)),
            'boundary': float(hits / (len(candidate_points) + len(reference_points)))}


def integer_assignment(costs):
    height, width = len(costs), len(costs[0])
    row_potential, column_potential = [0] * (height + 1), [0] * (width + 1)
    owner, predecessor = [0] * (width + 1), [0] * (width + 1)
    infinity = (height + width + 1) * (1 + max(abs(value) for row in costs for value in row))
    for row in range(1, height + 1):
        owner[0] = row
        current = 0
        used = [False] * (width + 1)
        distances = [infinity] * (width + 1)
        while True:
            used[current] = True
            active_row = owner[current]
            delta, following = infinity, 0
            for column in range(1, width + 1):
                if used[column]:
                    continue
                value = costs[active_row - 1][column - 1] - row_potential[active_row] - column_potential[column]
                if value < distances[column]:
                    distances[column], predecessor[column] = value, current
                if distances[column] < delta:
                    delta, following = distances[column], column
            for column in range(width + 1):
                if used[column]:
                    row_potential[owner[column]] += delta
                    column_potential[column] -= delta
                else:
                    distances[column] -= delta
            current = following
            if owner[current] == 0:
                break
        while current:
            previous = predecessor[current]
            owner[current], current = owner[previous], previous
    return [(row - 1, column - 1) for column, row in enumerate(owner[1:], 1) if row]


def match_visit(candidate_map, reference_map, candidate_rows, reference_rows):
    overlap = (candidate_map > 0) & (reference_map > 0)
    pairs, counts = np.unique(np.column_stack((reference_map[overlap], candidate_map[overlap])),
                              axis=0, return_counts=True)
    eligible = {}
    for (reference_code, candidate_code), count in zip(pairs, counts):
        reference = reference_rows[int(reference_code) - 1]
        candidate = candidate_rows[int(candidate_code) - 1]
        dice = Fraction(2 * int(count), reference['count'] + candidate['count'])
        if dice >= Fraction(3, 10):
            eligible[reference['id'], candidate['id']] = dice
    if not eligible:
        return {}
    references = sorted({pair[0] for pair in eligible})
    candidates = sorted({pair[1] for pair in eligible})
    denominator = math.lcm(*(fraction.denominator for fraction in eligible.values()))
    base = len(candidates) + 1
    lexical_range = base ** len(references)
    cardinality_weight = (len(references) + 1) * denominator
    costs = []
    for reference_index, reference_id in enumerate(references):
        place = base ** (len(references) - 1 - reference_index)
        row = [1] * len(candidates) + [0] * len(references)
        for candidate_index, candidate_id in enumerate(candidates):
            fraction = eligible.get((reference_id, candidate_id))
            if fraction is not None:
                exact_dice = denominator * fraction.numerator // fraction.denominator
                row[candidate_index] = -(cardinality_weight + exact_dice) * lexical_range
                row[candidate_index] -= (len(candidates) - candidate_index) * place
        costs.append(row)
    return {candidates[column]: references[row] for row, column in integer_assignment(costs)
            if column < len(candidates) and costs[row][column] < 0}


def f1(hits, predicted, expected):
    return 2 * hits / (predicted + expected) if predicted + expected else 1.0


def temporal_scores(candidate, reference):
    matches = [match_visit(candidate_map, reference_map, candidate_rows, reference_rows)
               for candidate_map, reference_map, candidate_rows, reference_rows in
               zip(candidate['numbered'], reference['numbered'], candidate['components'], reference['components'])]
    result = {visit.lower() + '_detection': f1(len(match), len(candidate_rows), len(reference_rows))
              for visit, match, candidate_rows, reference_rows in
              zip(VISITS, matches, candidate['components'], reference['components'])}
    truth_edges = {(edge['baseline'], edge['followup']) for edge in reference['edges']}
    edge_hits = sum((matches[0].get(edge['baseline']), matches[1].get(edge['followup'])) in truth_edges
                    for edge in candidate['edges'])
    truth_isolates = {(group['type'], (group['baseline'] or group['followup'])[0])
                      for group in reference['groups'] if group['type'].endswith('Unmatched')}
    isolates = [group for group in candidate['groups'] if group['type'].endswith('Unmatched')]
    isolate_hits = sum((group['type'], matches[0 if group['baseline'] else 1].get(
        (group['baseline'] or group['followup'])[0])) in truth_isolates for group in isolates)
    result['temporal_links'] = f1(edge_hits, len(candidate['edges']), len(truth_edges))
    result['temporal_isolates'] = f1(isolate_hits, len(isolates), len(truth_isolates))
    return result


def professional_scores(labels, reference, affine):
    candidate_quantification, reference_quantification = quantify(labels, affine), quantify(reference, affine)
    metrics = temporal_scores(candidate_quantification, reference_quantification)
    for visit, candidate_mask, reference_mask in zip(VISITS, visit_masks(labels), visit_masks(reference)):
        for name, value in shape_scores(candidate_mask, reference_mask, affine).items():
            metrics[visit.lower() + '_' + name] = value
    scores = {}
    for name, value in metrics.items():
        scores[name] = quality_score(name, value)
    return scores, metrics, candidate_quantification
