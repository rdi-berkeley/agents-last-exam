import argparse
import csv
import errno
import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import sqlite3
import struct
import time
import traceback
from unittest.mock import patch

import numpy as np
import rasterio
import shapely
from shapely import LineString

import audit
from verify import record_result


STALE_IDS = ('MON-506', 'MON-507', 'MON-511', 'MON-512')
UNDISTURBED_IDS = tuple(f'MON-{number:03}' for number in (501, 502, 503, 504, 505, 508, 509, 510, 513, 514, 515, 516))


def write_json(path, value):
    path.write_text(json.dumps(value, indent=2, allow_nan=False) + '\n')


def identities(directory):
    return {path.name: {'bytes': path.stat().st_size, 'sha256': hashlib.sha256(path.read_bytes()).hexdigest()}
            for path in sorted(directory.iterdir()) if path.is_file()}


def decode_point(blob):
    assert blob[:3] == b'GP\x00'
    flags = blob[3]
    envelope_size = {0: 0, 1: 32, 2: 48, 3: 48, 4: 64}[(flags >> 1) & 7]
    assert struct.unpack(('<' if flags & 1 else '>') + 'i', blob[4:8])[0] == 32613
    geometry = shapely.from_wkb(blob[8 + envelope_size:])
    assert geometry.geom_type == 'Point' and not geometry.is_empty
    return geometry


def controls_from(path):
    with sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True) as database:
        database.row_factory = sqlite3.Row
        column = database.execute("SELECT column_name FROM gpkg_geometry_columns WHERE table_name='rail_survey_monuments'").fetchone()[0]
        rows = database.execute('SELECT * FROM rail_survey_monuments ORDER BY monument_id').fetchall()
    return {row['monument_id']: decode_point(row[column]) for row in rows}


def support_distance(point, line):
    first, second = list(line.coords)
    delta_east, delta_north = second[0] - first[0], second[1] - first[1]
    return abs(delta_east * (point.y - first[1]) - delta_north * (point.x - first[0])) / math.hypot(delta_east, delta_north)


def copy_reference(assets, directory):
    output = directory / 'output'
    output.mkdir(parents=True)
    for name in (audit.GPKG_NAME, audit.CSV_NAME):
        shutil.copyfile(assets / name, output / name)
    return output


def geometry_blob(geometry):
    return b'GP\x00\x01' + struct.pack('<i', 32613) + shapely.to_wkb(geometry)


def rewrite_shapes(output, transform):
    rows, metadata = audit.load_tables(output / audit.GPKG_NAME, audit.TABLES)
    with sqlite3.connect(output / audit.GPKG_NAME) as database:
        for table in audit.TABLES:
            column = metadata[table]['column']
            primary = next(row[1] for row in database.execute(f'PRAGMA table_info({audit.quoted(table)})') if row[5])
            for row in rows[table]:
                shape = transform(table, row['segment_id'], audit.decode_geometry(row[column]))
                database.execute(f'UPDATE {audit.quoted(table)} SET {audit.quoted(column)}=? WHERE {audit.quoted(primary)}=?',
                                 (geometry_blob(shape), row[primary]))


def change_boundary(output, original_line, replacement):
    endpoints = list(original_line.coords)

    def replace_coordinates(coordinates):
        result = coordinates.copy()
        for endpoint in endpoints:
            matched = np.all(np.isclose(coordinates, endpoint, atol=1e-8, rtol=0), axis=1)
            result[matched] = replacement(endpoint)
        return result

    rewrite_shapes(output, lambda table, segment, shape: shapely.transform(shape, replace_coordinates)
                   if table == 'reconciled_segments' else shape)
    rows, metadata = audit.load_tables(output / audit.GPKG_NAME, ('reconciled_segments',))
    areas = {row['segment_id']: audit.decode_geometry(row[metadata['reconciled_segments']['column']]).area
             for row in rows['reconciled_segments']}
    with (output / audit.CSV_NAME).open(newline='') as handle:
        values = list(csv.reader(handle))
    for row in values[1:]:
        row[1] = f'{areas[row[0]]:.2f}'
    with (output / audit.CSV_NAME).open('w', newline='') as handle:
        csv.writer(handle).writerows(values)


def from_record(path):
    record = json.loads(path.read_text())
    return {item['name']: item['score'] for item in [*record['criteria'], *record['aggregates']]}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--evidence-dir', type=Path, required=True)
    parser.add_argument('--beta-dir', type=Path, required=True)
    parser.add_argument('--input-dir', type=Path)
    args = parser.parse_args()
    verify_dir = Path(__file__).resolve().parent
    assets = verify_dir / 'assets'
    input_dir = (args.input_dir or verify_dir.parent / 'image/assets/input').resolve()
    root = args.evidence_dir.resolve()
    assert not root.is_relative_to(verify_dir.parent)
    root.mkdir(parents=True, exist_ok=False)
    references = audit.load_references(assets)
    controls = controls_from(input_dir / 'rail_corridor_baseline.gpkg')
    assert set(controls) == set(STALE_IDS) | set(UNDISTURBED_IDS)
    reference_line = references['segments']['SEG-01'].boundary.intersection(references['segments']['SEG-05'].boundary)
    assert reference_line.geom_type == 'LineString' and len(reference_line.coords) == 2
    stale_line = LineString([controls['MON-506'], controls['MON-507']])
    frontage_line = LineString([controls['MON-510'], controls['MON-509']])
    measured = {
        'MON-504_to_reference_York_support_m': support_distance(controls['MON-504'], reference_line),
        'MON-504_to_stale_York_support_m': support_distance(controls['MON-504'], stale_line),
        'MON-511_to_undisturbed_frontage_support_m': support_distance(controls['MON-511'], frontage_line),
        'MON-512_to_undisturbed_frontage_support_m': support_distance(controls['MON-512'], frontage_line),
    }
    expected_measurements = dict(zip(measured, (1.22, 14.12, 14.02, 13.93)))
    measurement_checks = {key: abs(value - expected_measurements[key]) <= .02 for key, value in measured.items()}
    write_json(root / 'control-measurements.json', {'actual_m': measured, 'operator_rounded_m': expected_measurements,
               'checks': measurement_checks, 'tolerance_basis': '0.02 m author check of rounded operator measurements, not a grading threshold',
               'coordinates': {name: list(point.coords[0]) for name, point in controls.items()},
               'reference_line': list(reference_line.coords), 'public_input_identities': identities(input_dir)})
    assert all(measurement_checks.values())
    cases = []
    all_one = dict.fromkeys([*audit.WEIGHTS, 'delivery_contract', 'overall'], 1.0)

    def evaluate_case(name, output, expected, expected_passed, provenance, inputs=input_dir):
        directory = root / name
        directory.mkdir(exist_ok=True)
        started = time.monotonic()
        result = audit.evaluate(output, inputs, assets, references=references)
        with patch.dict(os.environ, {'ALE_VERIFICATION_PATH': str(directory / 'local-verification.json'),
                                    'ALE_VERDICT_PATH': str(directory / 'local-verdict.json')}):
            record_result(result)
        actual = json.loads((directory / 'local-verdict.json').read_text())['rewards']
        differences = {key: {'expected': value, 'actual': actual.get(key)} for key, value in expected.items()
                       if key not in actual or not math.isclose(value, actual[key], abs_tol=1e-12, rel_tol=0)}
        if expected_passed != result['passed']:
            differences['passed'] = {'expected': expected_passed, 'actual': result['passed']}
        evidence = {'case': name, 'provenance': provenance, 'expected_rewards': expected, 'actual_rewards': actual,
                    'expected_passed': expected_passed, 'result': result, 'fixture_identities': identities(output),
                    'input_identities': identities(inputs), 'seconds': time.monotonic() - started,
                    'differences': differences, 'assertions_pass': not differences}
        write_json(directory / 'case-result.json', evidence)
        cases.append(evidence)
        return result

    reference_output = copy_reference(assets, root / 'A_supplied_reference')
    evaluate_case('A_supplied_reference', reference_output, all_one, True, 'Byte-identical supplied protected deliverables')
    stale_output = copy_reference(assets, root / 'B_stale_York_boundary')
    first, second = list(stale_line.coords)

    def stale_endpoint(endpoint):
        east = first[0] + (endpoint[1] - first[1]) * (second[0] - first[0]) / (second[1] - first[1])
        return east, endpoint[1]

    change_boundary(stale_output, reference_line, stale_endpoint)
    stale_expected = dict(all_one, T02=0.0, T03=0.0, overall=93 / 101)
    stale_result = evaluate_case('B_stale_York_boundary', stale_output, stale_expected, False,
                                'Reference-derived negative fixture; only shared endpoint occurrences moved to stale supporting line; CSV segment areas refreshed')
    assert not stale_result['details']['T02']['shared_boundaries']['SEG-01/SEG-05']['aligned']
    alternative = copy_reference(assets, root / 'C_twelve_control_frame')
    change_boundary(alternative, reference_line, lambda endpoint: (endpoint[0] + .10, endpoint[1]))
    rewrite_shapes(alternative, lambda table, segment, shape: shapely.reverse(shape))
    with sqlite3.connect(alternative / audit.GPKG_NAME) as database:
        database.execute('CREATE TABLE registration_selection (monument_id TEXT PRIMARY KEY, fixture_basis TEXT)')
        database.executemany('INSERT INTO registration_selection VALUES (?, ?)',
                             [(name, 'Operator-identified twelve-control frame; reference-derived artifact fixture, not independently rerun registration')
                              for name in UNDISTURBED_IDS])
    with (alternative / audit.CSV_NAME).open(newline='') as handle:
        values = list(csv.reader(handle))
    with (alternative / audit.CSV_NAME).open('w', newline='') as handle:
        writer = csv.writer(handle, quoting=csv.QUOTE_ALL, lineterminator='\r\n')
        writer.writerows([values[0], *reversed(values[1:])])
    evaluate_case('C_twelve_control_frame', alternative, all_one, True,
                  {'basis': 'Operator identifies reference frame with twelve undisturbed stations; no independent image registration is asserted',
                   'selected_controls': UNDISTURBED_IDS, 'ignored_controls': STALE_IDS,
                   'permitted_variations': 'York boundary +0.10 m east, refreshed areas, reversed rings, quoted reversed CSV rows, optional metadata table',
                   'input_preservation': 'All original points remain byte-identical; analytic rejection is not data deletion'})
    dense = copy_reference(assets, root / 'dense_real_reference')
    rewrite_shapes(dense, lambda table, segment, shape: shapely.segmentize(shape, .10))
    evaluate_case('dense_real_reference', dense, all_one, True, 'Densified real reference, identical geometry')
    dense_rows, dense_metadata = audit.load_tables(dense / audit.GPKG_NAME, audit.TABLES)
    dense_vertices = sum(shapely.get_num_coordinates(audit.decode_geometry(row[dense_metadata[table]['column']]))
                         for table, rows in dense_rows.items() for row in rows)
    assert cases[-1]['seconds'] < 300
    extra = copy_reference(assets, root / 'extra_output_file')
    (extra / 'intermediate.txt').write_text('Not a permitted deliverable\n')
    evaluate_case('extra_output_file', extra, dict(all_one, delivery_contract=0.0, overall=100 / 101), False,
                  'Explicit public delivery failure, not an inspection exception')
    missing = copy_reference(assets, root / 'missing_GeoPackage')
    (missing / audit.GPKG_NAME).unlink()
    evaluate_case('missing_GeoPackage', missing, dict.fromkeys(all_one, 0.0), False, 'Confirmed absent candidate deliverable')
    beta = args.beta_dir.resolve()
    beta_expected = from_record(beta / 'verification.json')
    beta_result = evaluate_case('current_beta', beta / 'artifacts/output', beta_expected, False,
                               {'run': beta.name, 'source_record': str(beta / 'verification.json'),
                                'authorization': 'Explicit operator intervention requests rescore; no trajectory accessed'},
                               inputs=beta / 'artifacts/input')
    assert not beta_result['details']['T02']['shared_boundaries']['SEG-01/SEG-05']['aligned']
    faults = []
    for name, target, injected, use_references in (
        ('input_permission', 'audit.digest', PermissionError('injected input inspection denial'), True),
        ('database_io', 'audit.load_tables', OSError(errno.EIO, 'injected database inspection failure'), True),
        ('raster_io', 'audit.rasterio.open', rasterio.errors.RasterioIOError('injected protected raster read failure'), False),
    ):
        record = {'case': name, 'mock_target': target, 'expected_exception': type(injected).__name__,
                  'actual_exception': None, 'assertions_pass': False, 'fault_injection_not_live_infrastructure_failure': True}
        try:
            with patch(target, side_effect=injected):
                audit.evaluate(reference_output, input_dir, assets, references=references if use_references else None)
        except Exception as error:
            record.update(actual_exception=type(error).__name__, message=str(error), traceback=traceback.format_exc(),
                          cause=type(error.__cause__).__name__ if error.__cause__ else None,
                          assertions_pass=isinstance(error, type(injected)))
        write_json(root / f'{name}.exception.json', record)
        faults.append(record)
    summary = {'scoring_cases': cases, 'exception_cases': faults, 'dense_vertices': int(dense_vertices),
               'all_assertions_pass': all(item['assertions_pass'] for item in [*cases, *faults]),
               'scope': 'Bounded Host regression using production helpers and ALE aggregation; not a managed validation episode',
               'source_code_sha256': {name: hashlib.sha256((verify_dir / name).read_bytes()).hexdigest()
                                      for name in ('audit.py', 'verify.py', 'test_registration.py', 'REFERENCE_NOTES.md')}}
    write_json(root / 'regression-results.json', summary)
    print(json.dumps({'scoring_cases': len(cases), 'exception_cases': len(faults), 'dense_vertices': int(dense_vertices),
                      'all_assertions_pass': summary['all_assertions_pass'],
                      'failed': [item['case'] for item in [*cases, *faults] if not item['assertions_pass']]}))
    assert summary['all_assertions_pass']


if __name__ == '__main__':
    main()
