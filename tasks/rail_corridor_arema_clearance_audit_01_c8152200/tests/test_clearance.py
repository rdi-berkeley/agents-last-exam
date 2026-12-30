import argparse
import csv
import errno
import importlib.util
import json
import math
import os
from pathlib import Path
import shutil
import sqlite3
import time
from unittest.mock import patch

import rasterio
import shapely
from shapely.affinity import translate

import audit
from test_registration import change_boundary, copy_reference, identities, rewrite_shapes, write_json
from verify import record_result


def independent_minimum(geometry, segment, input_dir):
    with sqlite3.connect((input_dir / 'rail_corridor_baseline.gpkg').resolve().as_uri() + '?mode=ro', uri=True) as database:
        database.row_factory = sqlite3.Row
        track = database.execute('SELECT * FROM corridor_segments WHERE segment_id=?', (segment,)).fetchone()
    delta_east = track['track_p1_easting_m'] - track['track_p0_easting_m']
    delta_north = track['track_p1_northing_m'] - track['track_p0_northing_m']
    length = math.sqrt(delta_east ** 2 + delta_north ** 2)
    west, south, east, north = geometry.bounds
    best = None
    count = 0
    with rasterio.open(input_dir / 'corridor_terrain_dtm_hae_ft.tif') as raster:
        first_row, first_column = raster.index(west, north)
        last_row, last_column = raster.index(east, south)
        window = rasterio.windows.Window(first_column, first_row, last_column - first_column + 1, last_row - first_row + 1)
        terrain = raster.read(1, window=window)
        for local_row, values in enumerate(terrain):
            for local_column, height_ft in enumerate(values):
                row, column = first_row + local_row, first_column + local_column
                center_east, center_north = raster.xy(row, column)
                if not geometry.contains(shapely.Point(center_east, center_north)):
                    continue
                count += 1
                offset_east = center_east - track['track_p0_easting_m']
                offset_north = center_north - track['track_p0_northing_m']
                station = (offset_east * delta_east + offset_north * delta_north) / length
                lateral = abs(offset_east * delta_north - offset_north * delta_east) / length
                top_rail = track['tor_z0_navd88_m'] + track['track_long_grade'] * station
                influence = top_rail - min(30.0, max(0.0, lateral - 35.0) * .5)
                height = float(height_ft) * 1200 / 3937 + 17.264
                clearance = height - track['nominal_foundation_depth_m'] - influence
                if best is None or clearance < best['minimum_m']:
                    best = dict(minimum_m=clearance, row=row, column=column, east=center_east, north=center_north,
                                height_ft=float(height_ft), orthometric_height_m=height, surcharge_m=influence)
    assert best is not None
    return dict(best, centers=count)


def csv_rows(output):
    with (output / audit.CSV_NAME).open(newline='') as handle:
        return list(csv.reader(handle))


def write_rows(output, rows):
    with (output / audit.CSV_NAME).open('w', newline='') as handle:
        csv.writer(handle).writerows(rows)


def schedule(row):
    footprint, breach, clearance = map(float, row[2:5])
    if footprint == 0:
        return 0.0, 'COMPLIANT'
    deficit = max(0.0, 6.0 - clearance)
    amount = 16 * footprint + 48 * breach
    amount += 6000 * deficit if deficit <= 6 else 36000 + 9000 * (deficit - 6)
    return amount, 'SURCHARGE_ACTION' if deficit > 0 or breach > 0 else 'CLEARANCE_REVIEW'


def edit_csv(output, segment, column, value, refresh_schedule=False):
    rows = csv_rows(output)
    for row in rows[1:]:
        if row[0] == segment:
            row[column] = value if isinstance(value, str) else f'{value:.2f}'
            if refresh_schedule:
                amount, status = schedule(row)
                row[5], row[6] = f'{amount:.2f}', status
    write_rows(output, rows)


def refresh_building(output, segment, inputs, references):
    rows, metadata = audit.load_tables(output / audit.GPKG_NAME, audit.TABLES)
    table = audit.TABLES[1]
    shapes = []
    breach_sum = 0.0
    with sqlite3.connect(output / audit.GPKG_NAME) as database:
        primary = next(row[1] for row in database.execute(f'PRAGMA table_info({audit.quoted(table)})') if row[5])
        for row in rows[table]:
            if row['segment_id'] != segment:
                continue
            geometry = audit.decode_geometry(row[metadata[table]['column']])
            shapes.append(geometry)
            breach = round(geometry.intersection(references['buffers']).area, 2)
            breach_sum += breach
            database.execute(f'UPDATE {audit.quoted(table)} SET fouling_breach_m2=? WHERE {audit.quoted(primary)}=?',
                             (breach, row[primary]))
    geometry = shapely.union_all(shapes)
    minimum = independent_minimum(geometry, segment, inputs)
    dynamic = audit.dynamic_clearance(segment, geometry, True, references)
    assert math.isclose(minimum['minimum_m'], dynamic, abs_tol=1e-9, rel_tol=0)
    edit_csv(output, segment, 2, sum(shape.area for shape in shapes))
    edit_csv(output, segment, 3, breach_sum)
    edit_csv(output, segment, 4, minimum['minimum_m'], refresh_schedule=True)
    write_json(output.parent / 'independent-calculation.json', dict(minimum, dynamic_minimum_m=dynamic,
               delivered_area_m2=geometry.area, breach_m2=breach_sum,
               provenance='Scalar public-raster/public-track calculation on candidate copy; no reference value or production calculator used to derive minimum'))
    return minimum


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--evidence-dir', type=Path, required=True)
    parser.add_argument('--before-verifier', type=Path)
    args = parser.parse_args()
    verify_dir = Path(__file__).resolve().parent
    assets = verify_dir / 'assets'
    inputs = verify_dir.parent / 'image/assets/input'
    root = args.evidence_dir.resolve()
    assert not root.is_relative_to(verify_dir.parent)
    root.mkdir(parents=True, exist_ok=False)
    references = audit.load_references(assets)
    before = None
    if args.before_verifier:
        spec = importlib.util.spec_from_file_location('before_audit', args.before_verifier)
        before = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(before)
    protected_before = identities(assets)
    input_before = identities(inputs)
    cases = []
    full = dict.fromkeys([*audit.WEIGHTS, 'delivery_contract', 'overall'], 1.0)

    def expected_map(**overrides):
        result = dict(full, **overrides)
        result['overall'] = (sum(result[name] * weight for name, weight in audit.WEIGHTS.items()) + result['delivery_contract']) / 101
        return result

    def new_output(name, source=None):
        if source is None:
            return copy_reference(assets, root / name)
        output = root / name / 'output'
        shutil.copytree(source, output)
        return output

    def evaluate_case(output, expected, passed, input_dir=inputs, old_expected=None, fresh_references=False):
        variants = [('after', audit.evaluate, expected)]
        if before and old_expected is not None:
            variants.insert(0, ('before', before.evaluate, old_expected))
        for label, evaluate, target in variants:
            directory = output.parent / label
            directory.mkdir()
            started = time.monotonic()
            result = evaluate(output, input_dir, assets, None if fresh_references else references)
            with patch.dict(os.environ, {'ALE_VERIFICATION_PATH': str(directory / 'local-verification.json'),
                                        'ALE_VERDICT_PATH': str(directory / 'local-verdict.json')}):
                record_result(result)
            actual = json.loads((directory / 'local-verdict.json').read_text())['rewards']
            expected_passed = passed if label == 'after' else all(value == 1 for value in target.values())
            differences = {key: dict(expected=value, actual=actual.get(key)) for key, value in target.items()
                           if key not in actual or not math.isclose(actual[key], value, abs_tol=1e-12, rel_tol=0)}
            if result['passed'] != expected_passed:
                differences['passed'] = dict(expected=expected_passed, actual=result['passed'])
            calculated_overall = (sum(actual[name] * weight for name, weight in audit.WEIGHTS.items()) + actual['delivery_contract']) / 101
            assert len(actual) == 28 and math.isclose(actual['overall'], calculated_overall, abs_tol=1e-12)
            evidence = dict(case=output.parent.name, revision=label, expected_rewards=target, actual_rewards=actual,
                            expected_passed=expected_passed, differences=differences, result=result,
                            seconds=time.monotonic() - started, fixture_identities=identities(output),
                            assertions_pass=not differences)
            write_json(directory / 'case-result.json', evidence)
            cases.append(evidence)
            print(f'{output.parent.name}/{label}: {"PASS" if not differences else differences}; {evidence["seconds"]:.3f}s', flush=True)
        return result

    reference = new_output('reference_artifacts')
    evaluate_case(reference, full, True, old_expected=full)
    alternatives = {}
    for name, shift in (('north_049', .49), ('north_050_boundary', .50), ('north_051', .51),
                        ('north_060', .60), ('north_069', .69), ('south_060', -.60)):
        output = new_output(name)
        rewrite_shapes(output, lambda table, segment, shape: translate(shape, yoff=shift)
                       if table == audit.TABLES[1] and segment == 'SEG-03' else shape)
        minimum = refresh_building(output, 'SEG-03', inputs, references)
        old_expected = expected_map(T05=0, T06=0) if shift > .5 else expected_map(T05=0) if shift < 0 else full
        result = evaluate_case(output, full, True, old_expected=old_expected)
        assert result['metrics']['spatial_accuracy_met'] == 1 and result['delivery_contract'] == 1
        assert result['metrics']['centroid_errors_m']['SEG-03'] <= .70
        if shift > .5:
            assert minimum['row'] == 512 and minimum['column'] == 746 and minimum['minimum_m'] < -.49
        alternatives[name] = output

    east = new_output('SEG05_north_edge_060')

    def extend_north(table, segment, shape):
        if table != audit.TABLES[1] or segment != 'SEG-05':
            return shape
        north = shape.bounds[3]

        def move(coordinates):
            result = coordinates.copy()
            result[coordinates[:, 1] == north, 1] += .60
            return result

        return shapely.transform(shape, move)

    rewrite_shapes(east, extend_north)
    refresh_building(east, 'SEG-05', inputs, references)
    evaluate_case(east, full, True, old_expected=expected_map(T05=0, T07=0))

    alternative = new_output('combined_alternative', alternatives['north_060'])
    rewrite_shapes(alternative, extend_north)
    refresh_building(alternative, 'SEG-05', inputs, references)
    line = references['segments']['SEG-01'].boundary.intersection(references['segments']['SEG-05'].boundary)
    change_boundary(alternative, line, lambda endpoint: (endpoint[0] + .10, endpoint[1]))
    rewrite_shapes(alternative, lambda table, segment, shape: shapely.reverse(shape))
    with sqlite3.connect(alternative / audit.GPKG_NAME) as database:
        database.execute('CREATE TABLE optional_notes (note TEXT)')
        database.execute("INSERT INTO optional_notes VALUES ('Permitted extra table')")
    rows = csv_rows(alternative)
    with (alternative / audit.CSV_NAME).open('w', newline='') as handle:
        csv.writer(handle, quoting=csv.QUOTE_ALL, lineterminator='\r\n').writerows([rows[0], *reversed(rows[1:])])
    evaluate_case(alternative, full, True, old_expected=expected_map(T05=0, T06=0, T07=0))
    dense = new_output('dense_combined_alternative', alternative)
    rewrite_shapes(dense, lambda table, segment, shape: shapely.segmentize(shape, .10))
    evaluate_case(dense, full, True, fresh_references=True)
    dense_rows, dense_meta = audit.load_tables(dense / audit.GPKG_NAME, audit.TABLES)
    vertices = sum(shapely.get_num_coordinates(audit.decode_geometry(row[dense_meta[table]['column']]))
                   for table, rows in dense_rows.items() for row in rows)
    assert vertices > 90000 and cases[-1]['seconds'] < 300

    for name, offset, target in (('clearance_inside_positive', .04, full), ('clearance_inside_negative', -.04, full),
                                 ('clearance_wrong_positive', .06, expected_map(T05=0)),
                                 ('clearance_wrong_negative', -.06, expected_map(T05=0)),
                                 ('clearance_missing_embedment', 4.50, expected_map(T05=0, T06=0)),
                                 ('clearance_missing_geoid', -17.264, expected_map(T05=0, T06=0))):
        output = new_output(name, alternatives['north_060'])
        edit_csv(output, 'SEG-03', 4, -.50 + offset, refresh_schedule=True)
        evaluate_case(output, target, target['T05'] == 1)
    constant = new_output('constant_clearance')
    for segment in audit.IDS:
        edit_csv(constant, segment, 4, 6.00, refresh_schedule=True)
    evaluate_case(constant, expected_map(T05=0, T06=0, T07=0), False)
    stale = new_output('stale_reference_clearance', alternatives['north_060'])
    edit_csv(stale, 'SEG-03', 4, references['csv']['SEG-03']['min_clr'], refresh_schedule=True)
    evaluate_case(stale, expected_map(T05=0), False)
    for segment, source, criterion in (('SEG-03', alternatives['north_060'], 'T06'), ('SEG-05', east, 'T07')):
        output = new_output(f'{segment}_stale_reference_fee', source)
        edit_csv(output, segment, 5, references['csv'][segment]['assess_usd'])
        evaluate_case(output, expected_map(**{criterion: 0}), False)
        correct_fee = float(next(row for row in csv_rows(source) if row[0] == segment)[5])
        for offset in (50, -50, 50.01, -50.01):
            output = new_output(f'{segment}_fee_offset_{offset}', source)
            edit_csv(output, segment, 5, correct_fee + offset)
            accepted = abs(offset) <= 50
            evaluate_case(output, full if accepted else expected_map(**{criterion: 0}), accepted)
    for segment, criterion in (('SEG-01', 'T06'), ('SEG-06', 'T07')):
        for amount in (2.0, 2.01):
            output = new_output(f'{segment}_zero_fee_{amount}')
            edit_csv(output, segment, 5, amount)
            evaluate_case(output, full if amount == 2 else expected_map(**{criterion: 0}), amount == 2)

    for segment in audit.IDS:
        output = new_output(f'{segment}_wrong_status', alternative)
        original = references['csv'][segment]['status']
        edit_csv(output, segment, 6, 'CLEARANCE_REVIEW' if original != 'CLEARANCE_REVIEW' else 'COMPLIANT')
        evaluate_case(output, expected_map(P02=0), False)

    spatial = new_output('wrong_building_positions')
    rewrite_shapes(spatial, lambda table, segment, shape: translate(shape, xoff=60) if table == audit.TABLES[1] else shape)
    evaluate_case(spatial, dict(C01=0, C02=0, C03=0, C04=0, C12=0, P04=0), False)
    wrong_breach = new_output('wrong_breach_attributes')
    with sqlite3.connect(wrong_breach / audit.GPKG_NAME) as database:
        database.execute('UPDATE unauthorized_rail_structures SET fouling_breach_m2=fouling_breach_m2+100')
    evaluate_case(wrong_breach, dict(C05=0, C06=0, C07=0, C08=0, P03=0, delivery_contract=0), False)
    for name, segment, shape, rejected in (
        ('railcar', 'SEG-01', shapely.Polygon(references['expert'].RAILCAR_CONTAINER_RINGS[0]), 'C09'),
        ('apron', 'SEG-06', shapely.Polygon(references['expert'].TRAILER_VEHICLE_APRON_RINGS[0]), 'C10'),
        ('shadow', 'SEG-03', shapely.Polygon(references['expert'].CAST_SHADOW_RINGS[0]), 'C11'),
    ):
        output = new_output(f'excluded_{name}')
        rewrite_shapes(output, lambda table, parent, geometry: shape if table == audit.TABLES[1] and parent == 'SEG-03' else geometry)
        with sqlite3.connect(output / audit.GPKG_NAME) as database:
            database.execute("UPDATE unauthorized_rail_structures SET segment_id=? WHERE segment_id='SEG-03'", (segment,))
        evaluate_case(output, {rejected: 0}, False)
    wrong_boundary = new_output('displaced_York_boundary')
    change_boundary(wrong_boundary, line, lambda endpoint: (endpoint[0] + 13, endpoint[1]))
    evaluate_case(wrong_boundary, dict(T02=0, T03=0), False)
    overlaps = new_output('overlapping_segments')
    rewrite_shapes(overlaps, lambda table, segment, shape: translate(shape, xoff=1)
                   if table == audit.TABLES[0] and segment == 'SEG-03' else shape)
    evaluate_case(overlaps, dict(T01=0, T02=0), False)
    bad_area = new_output('incorrect_csv_areas')
    edit_csv(bad_area, 'SEG-03', 1, references['csv']['SEG-03']['seg_area'] + 500)
    edit_csv(bad_area, 'SEG-03', 2, references['csv']['SEG-03']['enc_area'] + 100)
    evaluate_case(bad_area, dict(T03=0, T04=0, P03=0), False)
    invalid = new_output('invalid_polygon')
    rewrite_shapes(invalid, lambda table, segment, shape:
                   shapely.Polygon([(503370, 4402500), (503380, 4402510), (503380, 4402500), (503370, 4402510)])
                   if table == audit.TABLES[1] and segment == 'SEG-03' else shape)
    evaluate_case(invalid, dict(B03=0, T05=0, T06=0, T07=0), False)
    extra = new_output('extra_file')
    (extra / 'intermediate.txt').write_text('Not a deliverable\n')
    evaluate_case(extra, expected_map(delivery_contract=0), False)
    missing = new_output('missing_primary_file')
    (missing / audit.GPKG_NAME).unlink()
    evaluate_case(missing, dict.fromkeys(full, 0.0), False)
    malformed = new_output('malformed_csv')
    rows = csv_rows(malformed)
    rows[-1][0] = rows[1][0]
    write_rows(malformed, rows)
    evaluate_case(malformed, dict.fromkeys(full, 0.0), False)
    header_only = new_output('header_only')
    write_rows(header_only, csv_rows(header_only)[:1])
    evaluate_case(header_only, dict.fromkeys(full, 0.0), False)
    changed_inputs = root / 'changed_inputs'
    shutil.copytree(inputs, changed_inputs)
    with (changed_inputs / 'README.md').open('a') as handle:
        handle.write('\nChanged input\n')
    altered = new_output('input_integrity')
    evaluate_case(altered, expected_map(P01=0), False, input_dir=changed_inputs)

    faults = []
    for name, target, error, use_references in (
        ('input_permission', 'audit.digest', PermissionError('injected input inspection denial'), True),
        ('database_io', 'audit.load_tables', OSError(errno.EIO, 'injected database inspection failure'), True),
        ('raster_io', 'audit.rasterio.open', rasterio.errors.RasterioIOError('injected protected raster read failure'), False),
    ):
        with patch(target, side_effect=error):
            try:
                audit.evaluate(reference, inputs, assets, references if use_references else None)
            except type(error) as observed:
                assert observed is error
                faults.append(dict(case=name, expected=type(error).__name__, actual=type(observed).__name__, propagated=True))
            else:
                raise AssertionError(f'{name} was swallowed')
    assert protected_before == identities(assets) and input_before == identities(inputs)
    summary = dict(cases=len(cases), failures=[f'{case["case"]}/{case["revision"]}' for case in cases if not case['assertions_pass']],
                   dense_vertices=int(vertices), maximum_verify_seconds=max(case['seconds'] for case in cases),
                   verify_timeout_seconds=600, fault_injections=faults, protected_identities=protected_before,
                   input_identities=input_before, unchanged_assets=True,
                   scope='Trusted bounded Host function checks and real ALE recording; no stage execution, Judge, solver, or archived episode rescore',
                   cases_index=[dict(case=case['case'], revision=case['revision'], assertions_pass=case['assertions_pass']) for case in cases])
    write_json(root / 'summary.json', summary)
    assert not summary['failures'], summary['failures']


if __name__ == '__main__':
    main()
