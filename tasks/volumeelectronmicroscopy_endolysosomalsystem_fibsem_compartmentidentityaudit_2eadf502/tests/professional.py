import numpy as np
from scipy.optimize import linear_sum_assignment


WEIGHTS = {'instance_geometry': 18, 'class_identity': 25, 'split_merge_separation': 12,
           'complete_censored_census': 10, 'heterotypic_neighborhood': 10,
           'native_scene': 7, 'seg_nrrd': 4, 'nifti': 3, 'measurements_csv': 2,
           'instance_census_csv': 2, 'native_tables': 4, 'qc_json': 2, 'provenance': 1}


def score_professional(reference, candidate, ref_data, cand_data):
    ref_ids, cand_ids = ref_data['ids'], cand_data['ids']
    ref_sizes, cand_sizes = ref_data['counts'][ref_ids], cand_data['counts'][cand_ids]
    intersections = np.zeros((len(ref_ids), len(cand_ids)), dtype=np.int64)
    ref_lookup = np.zeros(4000, dtype=np.int32)
    cand_lookup = np.zeros(4000, dtype=np.int32)
    ref_lookup[ref_ids] = np.arange(len(ref_ids))
    cand_lookup[cand_ids] = np.arange(len(cand_ids))
    for start in range(0, len(reference), 16):
        ref_chunk, cand_chunk = reference[start:start + 16], candidate[start:start + 16]
        joint = (ref_chunk > 0) & (cand_chunk > 0)
        keys = ref_lookup[ref_chunk[joint]] * len(cand_ids) + cand_lookup[cand_chunk[joint]]
        intersections += np.bincount(keys, minlength=intersections.size).reshape(intersections.shape)
    iou = intersections / (ref_sizes[:, None] + cand_sizes[None, :] - intersections)
    eligible = iou >= 0.20
    ref_indices, cand_indices = linear_sum_assignment(np.where(eligible, 1 + len(ref_ids) + len(cand_ids) + iou, 0), maximize=True)
    matches = {int(ref_index): int(cand_index) for ref_index, cand_index in zip(ref_indices, cand_indices) if eligible[ref_index, cand_index]}
    correctly_typed = {ref_index: cand_index for ref_index, cand_index in matches.items() if ref_ids[ref_index] // 1000 == cand_ids[cand_index] // 1000}
    links = (intersections >= 8) & (intersections >= 0.15 * np.minimum(ref_sizes[:, None], cand_sizes[None, :]))
    geometry, identity, separation, census = [], [], [], []
    for class_id in (1, 2, 3):
        ref_rows = np.flatnonzero(ref_ids // 1000 == class_id)
        ref_count = len(ref_rows)
        cand_count = int(np.count_nonzero(cand_ids // 1000 == class_id))
        denominator = max(ref_count, cand_count, 1)
        geometry.append(sum(float(np.clip((iou[ref_index, matches[ref_index]] - 0.25) / 0.60, 0, 1))
                            for ref_index in ref_rows if ref_index in matches) / denominator)
        identity.append(2 * sum(ref_index in correctly_typed for ref_index in ref_rows) / max(1, ref_count + cand_count))
        accepted = 0
        for ref_index in ref_rows:
            if ref_index not in correctly_typed:
                continue
            cand_index = correctly_typed[ref_index]
            accepted += int(links[ref_index, cand_index] and links[ref_index].sum() == 1 and links[:, cand_index].sum() == 1
                            and intersections[ref_index, cand_index] >= 0.65 * ref_sizes[ref_index]
                            and intersections[ref_index, cand_index] >= 0.65 * cand_sizes[cand_index])
        separation.append(accepted / denominator)
        for category in ('complete', 'censored'):
            ref_number = ref_data['qc']['class_counts'][class_id - 1][category]
            cand_number = cand_data['qc']['class_counts'][class_id - 1][category]
            census.append(1 - abs(ref_number - cand_number) / max(1, ref_number, cand_number))
    reverse = {int(cand_ids[cand_index]): int(ref_ids[ref_index]) for ref_index, cand_index in correctly_typed.items()}
    paired = {}
    for (first, second), distance in cand_data['pairs'].items():
        if first in reverse and second in reverse:
            paired[tuple(sorted((reverse[first], reverse[second])))] = distance
    pair_credit = sum(1 - float(np.clip((abs(distance - paired[pair]) - 2) / 14, 0, 1))
                      for pair, distance in ref_data['pairs'].items() if pair in paired)
    scores = {'instance_geometry': float(np.mean(geometry)), 'class_identity': float(np.mean(identity)),
              'split_merge_separation': float(np.mean(separation)), 'complete_censored_census': float(np.mean(census)),
              'heterotypic_neighborhood': pair_credit / max(len(ref_data['pairs']), len(cand_data['pairs']), 1)}
    detail = {'reference_count': len(ref_ids), 'candidate_count': len(cand_ids),
              'reference_pair_count': len(ref_data['pairs']), 'candidate_pair_count': len(cand_data['pairs']),
              'matches': [{'reference': int(ref_ids[ref_index]), 'candidate': int(cand_ids[cand_index]),
                           'iou': float(iou[ref_index, cand_index]), 'typed': ref_index in correctly_typed}
                          for ref_index, cand_index in matches.items()]}
    return scores, detail
