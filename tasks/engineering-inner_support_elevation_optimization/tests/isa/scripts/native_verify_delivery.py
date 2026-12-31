"""Read submitted native output against evaluator-created baseline and monitoring."""

import argparse
import hashlib
import json
from pathlib import Path

import numpy as np

from native_input_adapter import read_json
from native_result_adapter import extract_monitors, read_native_result, read_stage1_baseline


MODEL, FIELDS, BASELINE = 'native_model.mdpa', 'native_nodal_fields.tsv', 'stage_1_k0_equilibrium_hold.npz'


def load_native(directory, hashes):
    return read_native_result(
        directory / MODEL, expected_sha256=hashes[MODEL],
        coordinates_path=directory / FIELDS, coordinates_sha256=hashes[FIELDS],
        precise_translations=True,
    )


def compare_case(actual, expected):
    for name in ('elements', 'active', 'soil_nodes', 'properties', 'active_constraints',
                 'constraint_variables'):
        if getattr(actual, name) != getattr(expected, name):
            raise ValueError(f'Native {name} differ from this position')
    for name in ('constraints', 'rotation_constraints'):
        reported = getattr(actual, name)
        for key, (identifier, offset, weights, masters) in getattr(expected, name).items():
            saved_id, saved_offset, saved_weights, saved_masters = reported[key]
            # Interpolation weights are rounded differently by different CPUs' BLAS kernels (an
            # endpoint on a node gets 8e-15 or 0), and the solver's machine need not be this one.
            # The tolerance is native_result_adapter's for the same weights.
            if ((saved_id, saved_masters) != (identifier, masters)
                    or len(saved_weights) != len(weights)
                    or not np.allclose(saved_weights, weights, rtol=6e-6, atol=2e-9)
                    or abs(saved_offset - offset) > 5e-6):
                raise ValueError(f'Native {name} differ at {key}')
    if actual.nodes.keys() != expected.nodes.keys():
        raise ValueError('Native node set differs from this position')
    metrics = {}
    for label, saved, reference in (
        ('installed_coordinate', actual.nodes, expected.nodes),
        *((key, actual.fields[key], values) for key, values in expected.fields.items()),
    ):
        error = np.abs(np.asarray([saved[key] for key in reference]) - list(reference.values()))
        peak = float(error.max()) * 1000
        metrics[label] = peak
        if peak > 0.005:
            raise ValueError(f'Native {label} differs by {peak:.6g} mm from this position')
    return metrics


def check_handoff(directory, receipt, baseline, crowns):
    issues = {}
    try:
        log = read_json(directory / 'receipt.json')
        facts = ('label', 'active_elements', 'excavated_soil_elements', 'water_elevation_m')
        if (log['case'] != receipt['case'] or log['input_hashes'] != receipt['input_hashes']
                or not log.get('stage_9_native_solve_completed')
                or not log.get('requested_scope_completed')
                or len(log['stages']) != len(receipt['stages'])
                or any(actual[key] != expected[key]
                       for actual, expected in zip(log['stages'], receipt['stages']) for key in facts)
                or log['excavation_events'] != receipt['excavation_events']):
            raise ValueError('Incomplete or inconsistent native stage log')
    except (OSError, ValueError, TypeError, KeyError) as error:
        issues['log'] = str(error)
    try:
        path = directory / BASELINE
        saved = read_stage1_baseline(path, expected_sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
                                     soil_nodes=baseline.keys())
        if not np.allclose([saved[key] for key in baseline], list(baseline.values()), rtol=0, atol=5e-6):
            raise ValueError('Inconsistent native Stage 1 baseline')
    except Exception as error:
        issues['baseline'] = str(error)
    try:
        geometry = read_json(directory / 'crown_geometry.json')
        owners = {row['element']: row for row in geometry}
        if len(owners) != len(geometry) or len(owners) != len(crowns):
            raise ValueError('Incomplete crown inspection geometry')
        for expected in crowns:
            actual = owners[expected['element']]
            if actual['system'] != expected['system']:
                raise ValueError('Wrong crown system')
            for key in ('reference_axis_m', 'profile_range_z_m', 'reference_frame',
                        'native_initial_frame', 'stage1_axis_displacement_m'):
                if (np.shape(actual[key]) != np.shape(expected[key])
                        or not np.allclose(actual[key], expected[key], rtol=0, atol=5e-6)):
                    raise ValueError(f'Wrong crown {key}')
    except (OSError, ValueError, TypeError, KeyError) as error:
        issues['crown_geometry'] = str(error)
    return issues


def read_delivery(submission, replay_path, review_path, output):
    replay = read_json(replay_path)
    review = read_json(review_path)
    if not replay.get("completed") or replay["input_hashes"] != review["input_hashes"]:
        raise ValueError("Delivery reading requires complete independently reviewed replay")
    record = {"cases": {}, "input_hashes": replay["input_hashes"]}
    for case, verified in replay["cases"].items():
        trusted = Path(verified["directory"])
        terminal_path = trusted / "terminal.json"
        if hashlib.sha256(terminal_path.read_bytes()).hexdigest() != verified["terminal_sha256"]:
            raise ValueError("Evaluator replay terminal changed")
        receipt = read_json(trusted / "receipt.json")
        delivered = Path(submission) / "results" / case
        alternate = Path(submission) / case
        if not delivered.is_dir() or (not (delivered / MODEL).is_file() and (alternate / MODEL).is_file()):
            delivered = alternate
        native_hashes = read_json(terminal_path)['extraction']['native_hashes']
        expected = load_native(trusted, native_hashes)
        baseline = read_stage1_baseline(trusted / BASELINE, expected_sha256=native_hashes[BASELINE],
                                        soil_nodes=expected.soil_nodes)
        crowns = read_json(trusted / 'crown_geometry.json')
        item = {"native_result_read": False, "handoff": check_handoff(delivered, receipt, baseline, crowns)}
        try:
            hashes = {
                name: hashlib.sha256((delivered / name).read_bytes()).hexdigest() for name in (MODEL, FIELDS)
            }
            native = (expected if all(native_hashes[name] == digest for name, digest in hashes.items())
                      else load_native(delivered, hashes))
            item['peak_errors_mm'] = compare_case(native, expected)
            observations = extract_monitors(
                native,
                baseline,
                review["monitors"],
                outer_wall_property_ids={receipt["wall_properties"]["stage_2_outer_wall"]},
                wall_range=review["wall_range_z_m"],
                crown_geometry=[row for row in crowns if row['system'] == 'outer'],
            )
            item.update(native_result_read=True, observations=observations, input_hashes=hashes)
        except Exception as error:  # a malformed delivered file is unreadable, not a crash
            item["error"] = f"{type(error).__name__}: {error}"
        record["cases"][case] = item
        del expected
        native = None
    Path(output).write_text(json.dumps(record, indent=2))
    return record


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("submission")
    parser.add_argument("replay")
    parser.add_argument("review")
    parser.add_argument("output")
    arguments = parser.parse_args()
    read_delivery(arguments.submission, arguments.replay, arguments.review, arguments.output)
