import argparse
import csv
import json
import shutil
import sqlite3
import struct
import time
from pathlib import Path
from unittest.mock import patch

import numpy as np
import shapely
from shapely import Point, Polygon

from inventory import OUTPUT_FILES, output_inventory_errors
from scoring import Reference, decode_geometry, digest, evaluate, file_present


STALE_STATIONS = ('MON-405', 'MON-406', 'MON-411', 'MON-412')
VALID_STATIONS = ('MON-401', 'MON-402', 'MON-403', 'MON-404', 'MON-407', 'MON-408',
                  'MON-409', 'MON-410', 'MON-413', 'MON-414', 'MON-415', 'MON-416')


def rewards(result):
    return dict(result['scores'], delivery_contract=result['delivery_contract'], overall=result['overall'])


def clone_output(source, destination):
    destination.mkdir(parents=True, exist_ok=False)
    for name in OUTPUT_FILES:
        shutil.copyfile(source / name, destination / name)
    return destination


def read_monuments(path):
    with sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True) as database:
        rows = database.execute('SELECT monument_id, geom FROM airport_control_monuments').fetchall()
    points = {}
    for name, blob in rows:
        envelope = (blob[3] >> 1) & 7
        offset = 8 + (0, 32, 48, 48, 64)[envelope]
        points[name] = shapely.from_wkb(blob[offset:])
    assert set(points) == set(STALE_STATIONS + VALID_STATIONS)
    return points


def replace_coordinates(geometry, replacements):
    coordinates = shapely.get_coordinates(geometry)
    updated = np.array([replacements.get(tuple(coordinate), coordinate) for coordinate in coordinates])
    return shapely.set_coordinates(geometry, updated)


def edit_zones(output, transform):
    with sqlite3.connect(output / 'reconciled_airspace_audit.gpkg') as database:
        rows = database.execute('SELECT fid, geom FROM reconciled_zones').fetchall()
        for feature_id, blob in rows:
            geometry = transform(decode_geometry(blob))
            assert geometry.is_valid and not geometry.is_empty
            encoded = b'GP\x00\x01' + struct.pack('<i', 32612) + shapely.to_wkb(geometry, byte_order=1)
            database.execute('UPDATE reconciled_zones SET geom=? WHERE fid=?', (encoded, feature_id))


def update_zone_areas(output):
    with sqlite3.connect(output / 'reconciled_airspace_audit.gpkg') as database:
        areas = {zone: decode_geometry(blob).area for zone, blob in database.execute('SELECT zone_id,geom FROM reconciled_zones')}
    path = output / 'zone_obstruction_audit.csv'
    with path.open(newline='') as stream:
        rows = list(csv.reader(stream))
    for row in rows[1:]:
        row[1] = f'{areas[row[0]]:.2f}'
    with path.open('w', newline='') as stream:
        csv.writer(stream).writerows(rows)


def densify(geometry, factor=256):
    def ring_coordinates(ring):
        original = np.asarray(ring.coords)
        fractions = np.arange(factor) / factor
        dense = original[:-1, None, :] + fractions[None, :, None] * (original[1:] - original[:-1])[:, None, :]
        return np.concatenate((dense.reshape(-1, 2), original[-1:]))

    return Polygon(ring_coordinates(geometry.exterior), [ring_coordinates(ring) for ring in geometry.interiors])


def run_checks(assets, inputs, work, evidence, beta_output=None, beta_input=None, beta_record=None):
    work.mkdir(parents=True, exist_ok=False)
    evidence.mkdir(parents=True, exist_ok=True)
    protected = sorted(path for path in assets.rglob('*') if path.is_file())
    protected += sorted(path for path in inputs.iterdir() if path.is_file())
    before = {str(path): digest(path) for path in protected}
    reference = Reference(assets)
    records = {}

    def run_case(name, output, input_directory=inputs):
        started = time.monotonic()
        result = evaluate(output, input_directory, reference)
        records[name] = {'seconds': time.monotonic() - started, 'result': result}
        (evidence / 'check-results.json').write_text(json.dumps(records, indent=2) + '\n')
        return result

    accepted = clone_output(assets, work / 'reference')
    full = run_case('protected_reference', accepted)
    assert full['passed'] and all(value == 1.0 for value in rewards(full).values())
    monuments = read_monuments(inputs / 'airport_airspace_baseline.gpkg')
    vertices = {tuple(coordinate) for polygon in reference.zones.values() for coordinate in polygon.exterior.coords}
    replacements, movements = {}, {}
    for name in STALE_STATIONS:
        point = monuments[name]
        vertex = min(vertices, key=lambda coordinate: (Point(coordinate).distance(point), coordinate))
        assert vertex not in replacements
        replacements[vertex] = tuple(point.coords[0])
        movements[name] = {'reference_vertex': vertex, 'stale_station': replacements[vertex],
                           'distance_m': Point(vertex).distance(point),
                           'zones': sorted(zone for zone, polygon in reference.zones.items() if vertex in polygon.exterior.coords)}
    snapped = clone_output(assets, work / 'four_stale_stations')
    edit_zones(snapped, lambda geometry: replace_coordinates(geometry, replacements))
    update_zone_areas(snapped)
    with sqlite3.connect(snapped / 'reconciled_airspace_audit.gpkg') as database:
        boundaries = shapely.union_all([decode_geometry(blob).boundary for blob, in database.execute('SELECT geom FROM reconciled_zones')])
    assert all(boundaries.distance(monuments[name]) < 1e-8 for name in STALE_STATIONS)
    bad = run_case('four_stale_stations', snapped)
    assert bad['scores']['B03'] == 1.0
    assert bad['scores']['T02'] == 0.0 and not bad['completion_checks']['T02'] and not bad['passed']
    alignment = bad['details']['T02']['local_boundary_alignment']
    for movement in movements.values():
        assert all(alignment[zone]['score'] == 0.0 and not alignment[zone]['aligned'] for zone in movement['zones'])
    assert bad['scores']['C12'] == full['scores']['C12'] == 1.0
    (evidence / 'stale-station-fixture.json').write_text(json.dumps(movements, indent=2) + '\n')

    alternative = clone_output(assets, work / 'alternative')
    path = alternative / 'zone_obstruction_audit.csv'
    with path.open(newline='') as stream:
        rows = list(csv.reader(stream))
    for row in rows[1:]:
        row[1:6] = [f'{float(value):.10e}' for value in row[1:6]]
    with path.open('w', newline='') as stream:
        csv.writer(stream, quoting=csv.QUOTE_ALL, lineterminator='\r\n').writerows([rows[0], *reversed(rows[1:])])
    with sqlite3.connect(alternative / 'reconciled_airspace_audit.gpkg') as database:
        database.execute('ALTER TABLE reconciled_zones ADD COLUMN analyst_note TEXT')
    edit_zones(alternative, lambda geometry: Polygon(list(reversed(geometry.exterior.coords)), geometry.interiors))
    result = run_case('alternative_serialization', alternative)
    assert result['passed'] and rewards(result) == rewards(full)

    shifted = clone_output(assets, work / 'small_interior_shift')
    junction = tuple(movements['MON-412']['reference_vertex'])
    edit_zones(shifted, lambda geometry: replace_coordinates(geometry, {junction: (junction[0] + 0.05, junction[1] + 0.05)}))
    update_zone_areas(shifted)
    result = run_case('permitted_small_interior_shift', shifted)
    assert result['passed'] and rewards(result) == rewards(full)

    largest = clone_output(assets, work / 'densified')
    edit_zones(largest, densify)
    result = run_case('largest_valid_densified', largest)
    assert result['passed'] and rewards(result) == rewards(full)
    records['largest_valid_densified']['bytes'] = sum(path.stat().st_size for path in largest.iterdir())
    assert records['largest_valid_densified']['seconds'] < 300

    for index, extra in enumerate(('registered.tif', '.hidden', 'debug.txt', 'audit.gpkg-wal', 'empty/', 'nested/child')):
        output = clone_output(assets, work / f'extra_{index}')
        target = output / extra
        if extra.endswith('/'):
            target.mkdir()
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text('extra artifact\n')
        result = run_case(f'extra_entry_{extra}', output)
        assert result['scores'] == full['scores']
        assert result['delivery_contract'] == 0.0 and not result['passed']
        assert any('beyond the two required deliverables' in error for error in result['delivery_errors'])

    for name in ('missing', 'empty', 'not_directory', 'missing_csv', 'corrupt_package'):
        output = work / name
        if name == 'empty':
            output.mkdir()
        elif name == 'not_directory':
            output.write_text('not a directory')
        elif name in ('missing_csv', 'corrupt_package'):
            clone_output(assets, output)
            if name == 'missing_csv':
                (output / 'zone_obstruction_audit.csv').unlink()
            else:
                (output / 'reconciled_airspace_audit.gpkg').write_bytes(b'invalid sqlite data')
        result = run_case(name, output)
        assert rewards(result) and all(value == 0.0 for value in rewards(result).values())
        assert not result['passed']

    propagated = []
    for error in (PermissionError('injected read denial'), OSError('injected I/O failure')):
        with patch('inventory.os.scandir', side_effect=error):
            try:
                evaluate(accepted, inputs, reference)
            except type(error) as caught:
                assert caught is error
                propagated.append(type(error).__name__)
            else:
                raise AssertionError('Inspection failure became a score')
    with patch('pathlib.Path.stat', side_effect=PermissionError('injected file stat failure')):
        try:
            file_present(accepted / 'reconciled_airspace_audit.gpkg')
        except PermissionError:
            propagated.append('file_present.PermissionError')
        else:
            raise AssertionError('File inspection failure became absence')
    records['error_propagation'] = propagated
    assert output_inventory_errors(accepted) == []

    if beta_output is not None:
        assert beta_input is not None and beta_record is not None
        original_paths = [path for directory in (beta_output, beta_input) for path in directory.rglob('*') if path.is_file()]
        original_paths.append(beta_record)
        original_hashes = {str(path): digest(path) for path in original_paths}
        result = run_case('archived_beta', beta_output, beta_input)
        stored = json.loads(beta_record.read_text())
        assert original_hashes == {str(path): digest(path) for path in original_paths}
        (evidence / 'beta-rescore.json').write_text(json.dumps({
            'original_verification': str(beta_record), 'original_record': stored,
            'current_result': result, 'current_rewards': rewards(result),
            'original_sha256_unchanged': original_hashes,
        }, indent=2) + '\n')

    assert before == {str(path): digest(path) for path in protected}
    records['protected_sha256_unchanged'] = before
    (evidence / 'check-results.json').write_text(json.dumps(records, indent=2) + '\n')
    print(json.dumps({'cases': len([item for item in records.values() if isinstance(item, dict) and 'result' in item]),
                      'reference_rewards': rewards(full), 'stale_snap_T02': bad['scores']['T02'],
                      'largest_valid_seconds': records['largest_valid_densified']['seconds'],
                      'largest_valid_bytes': records['largest_valid_densified']['bytes']}))


def main():
    parser = argparse.ArgumentParser()
    for name in ('assets', 'inputs', 'work', 'evidence'):
        parser.add_argument('--' + name, type=Path, required=True)
    for name in ('beta-output', 'beta-input', 'beta-record'):
        parser.add_argument('--' + name, type=Path)
    arguments = parser.parse_args()
    run_checks(arguments.assets, arguments.inputs, arguments.work, arguments.evidence,
               arguments.beta_output, arguments.beta_input, arguments.beta_record)


if __name__ == '__main__':
    main()
