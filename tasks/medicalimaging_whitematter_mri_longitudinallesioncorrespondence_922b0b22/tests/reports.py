from collections import Counter, defaultdict
import csv
from decimal import Decimal, InvalidOperation
import json
import math
import re

import nibabel as nib
import numpy as np

from contract import (CASE, CORRESPONDENCE_COLUMNS, GROUP_TYPES, MEASUREMENT_COLUMNS,
                      TASK, VERSION, VISITS, VOLUME_FILES, volume_matches)
from geometry import f1, sha


def strict_json(path):
    def unique(pairs):
        result = dict(pairs)
        if len(result) != len(pairs):
            raise ValueError('Duplicate JSON key')
        return result

    def invalid(token):
        raise ValueError(f'Nonfinite JSON token: {token}')

    return json.loads(path.read_text(encoding='utf-8-sig'), object_pairs_hook=unique,
                      parse_float=Decimal, parse_constant=invalid)


def measurement_rows(quantification, inputs):
    rows = []
    for visit_index, visit in enumerate(VISITS):
        numbering = quantification['numbered'][visit_index]
        components = quantification['components'][visit_index]
        selected = numbering > 0
        sums = []
        for filename in VOLUME_FILES[visit_index * 3:visit_index * 3 + 3]:
            samples = np.asanyarray(nib.load(inputs / filename).dataobj)
            sums.append(np.bincount(numbering[selected], weights=samples[selected], minlength=len(components) + 1))
        for component in components:
            means = [values[component['code']] / component['count'] for values in sums]
            rows.append([visit, component['id'], component['count'], component['volume_mm3'] / 1000,
                         *means, *component['centroid_ras_mm']])
    return rows


def correspondence_rows(quantification, identifiers=None):
    identifiers = identifiers or {}
    edges_by_baseline = defaultdict(list)
    for edge in quantification['edges']:
        edges_by_baseline[edge['baseline']].append(edge)
    rows = []
    ordered_groups = sorted(quantification['groups'], key=lambda group: min(
        identifiers.get(member, member) for member in group['baseline'] + group['followup']))
    for ordinal, group in enumerate(ordered_groups, 1):
        group_id = f'G{ordinal:03d}'
        baseline, followup = group['baseline'], group['followup']
        if not baseline or not followup:
            rows.append([group_id, group['type'], baseline[0] if baseline else '',
                         followup[0] if followup else '', 0, '', ''])
        else:
            edges = sorted(((first, edge['followup'], edge) for first in baseline for edge in edges_by_baseline[first]),
                           key=lambda item: (identifiers.get(item[0], item[0]), identifiers.get(item[1], item[1])))
            rows.extend([group_id, group['type'], first, second, edge['intersection_voxels'],
                         edge['overlap_fraction_smaller'], edge['dice']] for first, second, edge in edges)
    return rows


def qc_report(quantification, labels):
    baseline, followup = quantification['components']
    groups = Counter(group['type'] for group in quantification['groups'])
    baseline_mm3 = sum(row['volume_mm3'] for row in baseline)
    followup_mm3 = sum(row['volume_mm3'] for row in followup)
    return {'task_id': TASK, 'case_id': CASE, 'baseline_visit': 'T1', 'followup_visit': 'T2',
            'baseline_components': len(baseline), 'followup_components': len(followup),
            'linked_edges': len(quantification['edges']), 'group_counts': {kind: groups[kind] for kind in GROUP_TYPES},
            'baseline_volume_ml': baseline_mm3 / 1000, 'followup_volume_ml': followup_mm3 / 1000,
            'delta_volume_ml': (followup_mm3 - baseline_mm3) / 1000,
            'shared_volume_ml': float(np.count_nonzero(labels == 2) * quantification['voxel_mm3'] / 1000)}


def provenance(inputs, method):
    return {'task_id': TASK, 'case_id': CASE, 'dataset_release': 'MSLesSeg v1', 'software': '3D Slicer',
            'software_version': VERSION, 'input_sha256': {filename: sha(inputs / filename) for filename in VOLUME_FILES},
            'spatial_transform': 'identity_in_published_mni_grid', 'method': method}


def same_identifier(given, expected, identifiers):
    if not expected:
        return given == ''
    match = re.fullmatch(r'([ABG])(\d{3,})', given)
    if not match or match[1] != expected[0] or int(match[2]) != int(expected[1:]):
        return False
    if expected in identifiers:
        return identifiers[expected] == given
    identifiers[expected] = given
    return True


def row_matches(columns, given, expected, identifiers):
    if len(given) != len(columns):
        return False
    for key, value, target in zip(columns, given, expected):
        if key in ('component_id', 'group_id', 'baseline_component_id', 'followup_component_id'):
            if not same_identifier(value, target, identifiers):
                return False
        elif key in ('visit', 'group_type') or target == '':
            if value != target:
                return False
        elif key in ('voxel_count', 'overlap_voxel_count'):
            if not re.fullmatch(r'\d+', value) or int(value) != target:
                return False
        elif key == 'volume_ml':
            if not volume_matches(value, target):
                return False
        else:
            tolerance = 0.03 if key.startswith('centroid_') else 1e-6
            if key.startswith('mean_'):
                tolerance = max(0.001, abs(target) * 1e-6)
            number = float(value)
            if not math.isfinite(number) or abs(number - target) > tolerance:
                return False
    return True


def check_csv(path, columns, expected_rows, identifiers):
    with path.open(encoding='utf-8-sig', newline='') as stream:
        reader = csv.reader(stream, strict=True)
        if tuple(next(reader, [])) != columns:
            return False
        for expected in expected_rows:
            given = next(reader, [])
            if not row_matches(columns, given, expected, identifiers):
                return False
        return next(reader, None) is None


def correspondence_agreement(path, quantification):
    # Match by endpoint so an omitted row does not shift all subsequent records.
    # The reports criterion checks ordering and cross-file ID spelling separately.
    kinds = ('temporal_links', 'temporal_isolates')
    invalid = dict.fromkeys(kinds, 0.0)
    submitted, required, correct = Counter(), Counter(), Counter()
    links = {(edge['baseline'], edge['followup']) for edge in quantification['edges']}
    known = {row['id'] for visit in quantification['components'] for row in visit}
    identifiers, records = {}, {}
    try:
        with path.open(encoding='utf-8-sig', newline='') as stream:
            reader = csv.reader(stream, strict=True)
            if tuple(next(reader, [])) != CORRESPONDENCE_COLUMNS:
                return invalid
            for row in reader:
                if len(row) < 4 or not any(row[2:4]):
                    return invalid
                kind = 'temporal_links' if all(row[2:4]) else 'temporal_isolates'
                submitted[kind] += 1
                if len(row) != len(CORRESPONDENCE_COLUMNS):
                    continue
                pair = []
                for value, prefix in zip(row[2:4], 'AB'):
                    if not value:
                        pair.append('')
                        continue
                    if not re.fullmatch(prefix + r'\d{3,}', value):
                        break
                    key = f'{prefix}{int(value[1:]):03d}'
                    if key not in known:
                        break
                    identifiers.setdefault(key, value)
                    pair.append(key)
                else:
                    # A duplicate counts as another prediction but can never add a hit.
                    if kind == 'temporal_isolates' or tuple(pair) in links:
                        records.setdefault(tuple(pair), row)
    except (UnicodeError, csv.Error, ValueError):
        return invalid
    for expected in correspondence_rows(quantification, identifiers):
        pair = tuple(expected[2:4])
        kind = 'temporal_links' if all(pair) else 'temporal_isolates'
        required[kind] += 1
        given = records.get(pair)
        try:
            if given and row_matches(CORRESPONDENCE_COLUMNS, given, expected, identifiers):
                correct[kind] += 1
        except (ValueError, OverflowError):
            continue
    return {kind: f1(correct[kind], submitted[kind], required[kind]) for kind in kinds}


def validate_reports(folder, labels, quantification, inputs):
    expected_qc = qc_report(quantification, labels)
    expected_measurements = measurement_rows(quantification, inputs)
    hashes = provenance(inputs, '')
    try:
        given_qc = strict_json(folder / 'qc_report.json')
        if not isinstance(given_qc, dict) or tuple(given_qc) != tuple(expected_qc):
            return False
        for key, target in expected_qc.items():
            value = given_qc[key]
            if key.endswith('_ml'):
                if type(value) not in (int, Decimal) or not volume_matches(value, target):
                    return False
            elif isinstance(target, dict):
                if not isinstance(value, dict) or tuple(value) != tuple(target):
                    return False
                if any(type(value[name]) is not int or value[name] != count for name, count in target.items()):
                    return False
            elif type(value) is not type(target) or value != target:
                return False
        given_provenance = strict_json(folder / 'provenance.json')
        if not isinstance(given_provenance, dict) or tuple(given_provenance) != tuple(hashes):
            return False
        method = given_provenance['method']
        if not isinstance(method, str) or len(method.strip()) < 8:
            return False
        hashes['method'] = method
        given_hashes = given_provenance['input_sha256']
        if not isinstance(given_hashes, dict) or tuple(given_hashes) != VOLUME_FILES:
            return False
        if not all(isinstance(value, str) for value in given_hashes.values()):
            return False
        normalized = dict(given_provenance, input_sha256={key: value.lower() for key, value in given_hashes.items()})
        if normalized != hashes:
            return False
        identifiers = {}
        if not check_csv(folder / 'measurements.csv', MEASUREMENT_COLUMNS, expected_measurements, identifiers):
            return False
        return check_csv(folder / 'lesion_correspondence.csv', CORRESPONDENCE_COLUMNS,
                         correspondence_rows(quantification, identifiers), identifiers)
    except (UnicodeError, ValueError, TypeError, KeyError, csv.Error, OverflowError, InvalidOperation):
        return False
