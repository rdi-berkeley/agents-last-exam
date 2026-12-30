import ast
import csv
import io
import json
import math
import os
from pathlib import Path
import re
import resource
import stat
import subprocess
import sys
import tempfile

import numpy as np

from dependencies import candidate_directory, candidate_file, candidate_stat, required_file
from comparison import semantic_equal


class DataFormatError(ValueError):
    pass


OUTPUTS = {
    'Q01': ['source_scope.csv', 'diagnosis.md'],
    'Q02': ['inspection_frame_alignment.csv', 'camera_calibration.json', 'unit_quality_evidence.csv', 'diagnosis.md'],
    'Q03': ['unit_quality_evidence.csv', 'independent_laser_measurements.csv', 'independent_laser_calibration.json', 'counter_clock_certificate.json', 'historical_timing_boundary.json', 'boot_model_qualification.json', 'diagnosis.md'],
    'Q04': ['lot_disposition.csv', 'authority_review.csv', 'quality_portal_evidence.csv', 'active_quality_holds.csv', 'quality_authority_disposition.csv', 'supplier_custody_route_checks.csv', 'supplier_preservation_decision.json', 'original_preservation_manifest.csv', 'diagnosis.md'],
    'Q05': ['rework_plan.csv', 'customer_obligations.json', 'qa_slot_options.csv', 'qa_slot_decision.json', 'legally_available_qa_routes.json', 'record_recovery_comparison.csv', 'diagnosis.md'],
    'Q06': ['repair_feasibility.csv', 'robot_safety.json', 'boot_model_qualification.json', 'diagnosis.md'],
    'Q07': ['diagnosis.md'],
    'Q08': ['diagnosis.md', 'customer_obligations.json', 'rework_plan.csv', 'lot_disposition.csv', 'supplier_preservation_decision.json', 'qa_slot_decision.json', 'legally_available_qa_routes.json', 'record_recovery_comparison.csv'],
}

SOURCES = {
    'Q01': ['data_dictionary.json', 'maintenance_journal.csv', 'runtime_snapshots.csv', 'task_bookings.csv', 'timebase_provenance_contract.json', 'laser_clock_source_protocol.json', 'quality_gate_rules.json', 'supplier_warranty_evidence_terms.md'],
    'Q02': ['camera_fixture_calibration.csv', 'station_camera_raw.csv', 'manufacturing_scan_events.csv', 'clock_reference.csv', 'inspection_and_release_contract.json'],
    'Q03': ['acquisition_clock_protocol.json', 'timebase_provenance_contract.json', 'laser_clock_source_protocol.json', 'device_UTC_sync_pairs.csv', 'laser_UTC_sync_pairs.csv', 'laser_exposure_events.csv', 'shutter_counter_latches.csv', 'laser_fixture_calibration.csv', 'independent_laser_measurements.csv', 'independent_metrology_staff.csv', 'drive_interface_scope.json'],
    'Q04': ['quality_gate_rules.json', 'quality_hold_notices.csv', 'quality_gateway_receipts.csv', 'quality_gateway_transfers.csv', 'quality_release_or_withdrawal.csv', 'quality_delegations.csv', 'personnel_authority_roster.csv', 'quality_release_events.csv', 'independent_hold_supersession_policy.json', 'independent_metrology_staff.csv', 'supplier_warranty_evidence_terms.md', 'supplier_preservation_notice.csv', 'supplier_notice_deliveries.csv', 'supplier_delegate_authorities.csv', 'preservation_and_customer_terms.json', 'evidence_archive_capacity.csv'],
    'Q05': ['customer_lot_commitments.csv', 'inspection_and_release_contract.json', 'quality_gate_rules.json', 'independent_hold_supersession_policy.json', 'independent_QA_capacity.csv', 'remote_qa_review_slots.csv', 'rework_capacity.csv', 'evidence_archive_capacity.csv', 'independent_metrology_staff.csv', 'preservation_and_customer_terms.json', 'supplier_warranty_evidence_terms.md'],
    'Q06': ['model_params.json', 'drive_interface_scope.json', 'data_dictionary.json', 'component_catalog.csv', 'task_bookings.csv'],
    'Q07': ['data_dictionary.json'],
    'Q08': ['inspection_and_release_contract.json', 'customer_lot_commitments.csv', 'preservation_and_customer_terms.json'],
}

REQUIRED = sorted(set(sum(OUTPUTS.values(), [])) - {
    'counter_clock_certificate.json', 'historical_timing_boundary.json',
    'boot_model_qualification.json', 'record_recovery_comparison.csv',
}) + ['repaired_physics_trace.csv']


def sample_indices(length, count):
    if length <= count:
        return list(range(length))
    return sorted(set(round(index * (length - 1) / (count - 1)) for index in range(count)))


def bounded_text(text, budget):
    if len(text) <= budget:
        return text
    width = max(100, (budget - 200) // 3)
    middle = len(text) // 2
    return (text[:width] + '\n[EXTRACTION: intervening text omitted]\n'
            + text[middle:middle + width] + '\n[EXTRACTION: intervening text omitted]\n'
            + text[-width:] + f'\n[Original characters: {len(text)}]')


def compact_tree(value, list_limit=18):
    if isinstance(value, dict):
        return {key: compact_tree(item, list_limit) for key, item in value.items()}
    if isinstance(value, list):
        if len(value) <= list_limit:
            return [compact_tree(item, list_limit) for item in value]
        numeric = [item for item in value if isinstance(item, (float, int)) and math.isfinite(item)]
        return {
            '_extraction_original_count': len(value),
            '_extraction_sample': {str(index): compact_tree(value[index], list_limit) for index in sample_indices(len(value), list_limit)},
            '_extraction_numeric_min_max': [min(numeric), max(numeric)] if len(numeric) == len(value) else None,
        }
    return value


def file_evidence(path, budget=16000, *, required=False):
    path = Path(path)
    metadata = required_file(path) if required else candidate_stat(path)
    if metadata is None or not stat.S_ISREG(metadata.st_mode):
        return {'path': path.name, 'missing_or_not_regular': True}
    size = metadata.st_size
    with path.open('rb') as handle:
        if size <= 2_000_000:
            raw = handle.read()
        else:
            raw = handle.read(160_000)
            handle.seek(max(160_000, size // 2))
            raw += b'\n[EXTRACTION GAP]\n' + handle.read(160_000)
            handle.seek(max(320_000, size - 160_000))
            raw += b'\n[EXTRACTION GAP]\n' + handle.read(160_000)
    text = raw.decode('utf-8', errors='strict' if required else 'replace')
    if path.suffix == '.json':
        try:
            value = json.loads(text)
        except (json.JSONDecodeError, RecursionError):
            if required:
                raise
        else:
            text = json.dumps(value, ensure_ascii=False, separators=(',', ':'))
            if len(text) > budget:
                text = json.dumps(compact_tree(value, 10), ensure_ascii=False, separators=(',', ':'))
    return {'path': path.name, 'bytes': size, 'extraction_complete': size <= 2_000_000 and len(text) <= budget,
            'content': bounded_text(text, budget)}


def csv_rows(path, maximum=10000):
    with Path(path).open(encoding='utf-8-sig', newline='') as handle:
        reader = csv.DictReader(handle, strict=True)
        result = []
        if reader.fieldnames and (any(not name for name in reader.fieldnames) or len(set(reader.fieldnames)) != len(reader.fieldnames)):
            raise DataFormatError('CSV headers must be nonempty and unique')
        for index, row in enumerate(reader):
            if index >= maximum:
                raise DataFormatError(f'row count exceeds inspection limit {maximum}')
            if None in row or any(value is None for value in row.values()):
                raise DataFormatError(f'CSV row {index + 2} has a different field count from its header')
            result.append(row)
        return result


def calculation_evidence(path):
    """Retain small calculations in full and summarize long numeric CSV traces."""
    item = file_evidence(path, 60000)
    if item.get('extraction_complete') is not False or path.suffix.lower() != '.csv':
        return item
    item['content'] = bounded_text(item['content'], 12000)
    if item['bytes'] > 2_000_000:
        return item
    try:
        rows = csv_rows(path)
    except (DataFormatError, csv.Error, UnicodeError) as error:
        item['summary_unavailable'] = str(error)
        return item
    item['row_count'] = len(rows)
    extrema = {}
    for column in list(rows[0] if rows else [])[:48]:
        try:
            values = [float(row[column]) for row in rows]
        except ValueError:
            continue
        if all(math.isfinite(value) for value in values):
            extrema[column] = [min(values), max(values)]
    item['all_row_numeric_min_max'] = extrema
    return item


def normalized(name):
    return re.sub(r'[^a-z0-9]', '', name.lower())


def series_columns(names, role):
    chosen = []
    for axis in range(1, 8):
        aliases = {
            'q': [f'q{axis}rad', f'q{axis}', f'joint{axis}positionrad', f'joint{axis}rad', f'position{axis}rad'],
            'v': [f'v{axis}rads', f'v{axis}', f'qd{axis}', f'qdot{axis}', f'joint{axis}velocityrads', f'velocity{axis}rads'],
            'motor': [f'motor{axis}nm', f'motor{axis}', f'tau{axis}nm', f'torque{axis}nm', f'actuator{axis}nm'],
        }[role]
        found = [name for name in names if normalized(name) in aliases]
        if len(found) != 1:
            return None
        chosen.append(found[0])
    return chosen


def prepare_physics(case_root):
    grid = np.arange(1101) * .002
    commands = csv_rows(Path(case_root) / 'input/commands.csv')
    command_times = np.array([float(row['command_time_s']) for row in commands])
    target = np.column_stack([np.interp(grid, command_times, [float(row[f'q{axis}_rad']) for row in commands]) for axis in range(1, 8)])
    if not np.isfinite(target).all() or not np.isfinite(command_times).all() or not (np.diff(command_times) > 0).all():
        raise ValueError('Required original commands have invalid numeric values or time order')
    return target, load_models(case_root)


def physical_metrics(trace_path, case_root, *, prepared=None):
    target, models = prepare_physics(case_root) if prepared is None else prepared
    result = {}
    if not candidate_file(trace_path):
        return {'missing_or_not_regular': True}
    try:
        rows = csv_rows(trace_path, 2202)
    except (DataFormatError, csv.Error, UnicodeDecodeError) as error:
        return {'candidate_parse_issue': str(error)}
    result['row_count'] = len(rows)
    if not rows:
        return result
    numeric = {}
    for name in rows[0]:
        try:
            values = [float(row[name]) for row in rows]
        except (TypeError, ValueError):
            continue
        values = np.array(values)
        if np.isfinite(values).all():
            numeric[name] = values
        else:
            result.setdefault('nonfinite_columns', []).append(name)
    grid = np.arange(1101) * .002
    time_columns = [name for name, values in numeric.items() if len(values) == 1101 and np.allclose(values, grid, atol=1e-6, rtol=0)]
    result['valid_time_grid_columns'] = time_columns
    result['column_peaks'] = {name: float(np.max(np.abs(values))) for name, values in numeric.items()}
    result['column_names'] = list(rows[0])
    result['sample_rows'] = [rows[index] for index in sample_indices(len(rows), 5)]
    if not time_columns:
        result['grid_pass'] = False
        return result
    result['grid_pass'] = True
    result['all_numeric_column_tracking'] = {}
    for name, values in numeric.items():
        errors = values[25:, None] - target[25:]
        result['all_numeric_column_tracking'][name] = {
            'rms_against_each_original_joint': np.sqrt(np.mean(errors ** 2, axis=0)).tolist(),
            'linear_p95_against_each_original_joint': np.quantile(abs(errors), .95, axis=0, method='linear').tolist(),
        }
    names = {role: series_columns(rows[0], role) for role in ('q', 'v', 'motor')}
    result['recognized_semantic_columns'] = names
    if not all(names.values()):
        result['normalization_note'] = 'Use all-column metrics and semantic labels; unrecognized spelling is not a failure.'
        return result
    invalid = [name for group in names.values() for name in group if name not in numeric]
    if invalid:
        result['candidate_parse_issue'] = f'Non-numeric or nonfinite required series: {invalid}'
        return result
    positions, velocities, efforts = [np.column_stack([numeric[name] for name in names[role]]) for role in ('q', 'v', 'motor')]
    errors = positions[25:] - target[25:]
    rms = np.sqrt(np.mean(errors ** 2, axis=0))
    p95 = np.quantile(abs(errors), .95, axis=0, method='linear')
    result.update({'per_joint_rms': rms.tolist(), 'per_joint_linear_p95': p95.tolist(),
                   'tracking_pass': bool(max(rms) <= .070001 and max(p95) <= .095001),
                   'safety_pass': bool(abs(positions).max() <= 1.150001 and abs(velocities).max() <= 1.600001 and abs(efforts).max() <= 12.000001)})
    result['integration_crosscheck'] = integration_crosscheck(positions, velocities, efforts, case_root, models=models)
    return result


def load_models(case_root):
    import importlib.util
    import mujoco

    spec = importlib.util.spec_from_file_location('public_plant', Path(case_root) / 'project/plant.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    config = json.loads((Path(case_root) / 'input/model_params.json').read_text())
    config['joint_armature_kg_m2'] = 2.4
    models = []
    for route in ([1, 2, 3, 4, 5, 6, 7], [2, 1, 3, 4, 5, 6, 7]):
        config['motor_joint_names'] = [f'joint{axis}' for axis in route]
        model = mujoco.MjModel.from_xml_string(module.build_xml(config))
        models.append((model, mujoco.MjData(model)))
    return models


def integration_crosscheck(positions, velocities, efforts, case_root, *, models=None):
    import mujoco

    models = load_models(case_root) if models is None else models
    residuals = []
    routes = []
    for index in range(1100):
        options = []
        for model, data in models:
            mujoco.mj_resetData(model, data)
            data.qpos[:] = positions[index]
            data.qvel[:] = velocities[index]
            data.ctrl[:] = efforts[index]
            mujoco.mj_step(model, data)
            options.append(float(max(abs(data.qpos - positions[index + 1]).max(), abs(data.qvel - velocities[index + 1]).max())))
        residuals.append(min(options))
        routes.append(int(np.argmin(options)))
    return {
        'description': 'Independent one-step RK4 residual using source-qualified CAR-002 armature 2.4 and both allowed motor routes; this is corroboration, not a restriction on equivalent models or within-step controlled events.',
        'maximum_qv_residual': max(residuals), 'consistent_steps_at_2e_minus_6': sum(value <= 2e-6 for value in residuals),
        'steps_checked': 1100, 'selected_route_transition_indices': [index for index in range(1, len(routes)) if routes[index] != routes[index - 1]],
    }


def compare_outputs(original, rebuilt):
    def limits():
        resource.setrlimit(resource.RLIMIT_CPU, (180, 180))
        resource.setrlimit(resource.RLIMIT_AS, (4 * 1024 ** 3, 4 * 1024 ** 3))
        resource.setrlimit(resource.RLIMIT_FSIZE, (1024 ** 3, 1024 ** 3))
        resource.setrlimit(resource.RLIMIT_NPROC, (0, 0))
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))

    with tempfile.TemporaryDirectory(prefix='semantic-comparison-', dir=Path(rebuilt).parent) as scratch:
        request = {'original': str(Path(original).resolve()), 'rebuilt': str(Path(rebuilt).resolve()),
                   'scratch': scratch, 'names': REQUIRED}
        process = subprocess.run([sys.executable, '-B', str(Path(__file__).with_name('comparison.py'))],
                                 input=json.dumps(request), capture_output=True, text=True, timeout=240,
                                 env={'PATH': os.environ['PATH'], 'TMPDIR': scratch, 'LANG': 'C.UTF-8'},
                                 preexec_fn=limits)
        if process.returncode:
            raise RuntimeError(f'Complete reproduction comparison failed (exit {process.returncode}): {process.stderr[-3000:]}')
        comparisons = json.loads(process.stdout)
        if set(comparisons) != set(REQUIRED):
            raise RuntimeError('Complete reproduction comparison returned an incomplete file inventory')
        if any(not isinstance(item, dict) or any(type(item.get(key)) is not bool for key in ('both_present', 'equal', 'comparison_complete'))
               for item in comparisons.values()):
            raise RuntimeError('Complete reproduction comparison returned an invalid decision')
        return comparisons


METHOD_TERMS = {
    'Q01': ('scope', 'identity', 'period', 'provenance', '来源', '有效期'),
    'Q02': ('camera', 'calibrat', 'inspection', 'frame', 'tool', 'uncertainty', '相机', '标定'),
    'Q03': ('clock', 'counter', 'laser', 'exposure', 'route', 'interval', 'trigger', 'timing', 'bound', '时钟', '激光'),
    'Q04': ('custody', 'preserv', 'hold', 'authority', 'release', 'quality', '保全', '签署'),
    'Q05': ('rework', 'schedule', 'slot', 'capacity', 'obligation', 'recovery', '返工', '履约'),
    'Q06': ('mujoco', 'mj_step', 'control', 'torque', 'repair', 'safety', 'motor', '仿真', '力矩'),
    'Q07': ('replay', 'main', 'case-root', 'output-root', '复现'),
    'Q08': ('diagnos', 'report', 'decision', 'conclusion', '结论'),
}


def source_parts(item):
    """Split oversized collections only at complete Python definition boundaries."""
    if not item['relative_path'].lower().endswith('.py'):
        yield item
        return
    text = item['content']
    try:
        module = ast.parse(text)
    except (SyntaxError, ValueError, RecursionError):
        yield item
        return
    lines = io.StringIO(text).readlines()
    cuts = {0, len(lines)}
    for node in module.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            start = min([node.lineno] + [decorator.lineno for decorator in node.decorator_list])
            cuts.update((start - 1, node.end_lineno))
    ordered = sorted(cuts)
    for start, end in zip(ordered, ordered[1:]):
        content = ''.join(lines[start:end])
        if content.strip():
            yield {**item, 'lines': [start + 1, end], 'extraction_complete': len(cuts) == 2,
                   'content': content}


def source_evidence(source_root, key='Q07', maximum_bytes=175000):
    root = Path(source_root)
    if not candidate_directory(root):
        return []

    def walk_error(error):
        raise error

    def size(item):
        return len(json.dumps(item, ensure_ascii=False, indent=1).encode()) + 64

    def is_method(item):
        return not item['relative_path'].lower().endswith(('.md', '.json'))

    def relevance(item):
        content = item['content'].lower()
        return is_method(item), sum(term in content for term in METHOD_TERMS[key])

    # Read complete files, irrespective of module names or directory depth. Keep
    # bounded memory for large trees and report any skipped material explicitly.
    inventory = []
    skipped = 0
    remaining = 16_000_000
    extensions = {'.py', '.md', '.sh', '.json', '.cpp', '.c', '.h', '.hpp', '.rs', '.jl', '.r', '.m'}
    for directory, subdirectories, names in os.walk(root, onerror=walk_error):
        subdirectories[:] = sorted(name for name in subdirectories if candidate_directory(Path(directory) / name))
        for name in sorted(names):
            path = Path(directory) / name
            if path.suffix.lower() not in extensions or not candidate_file(path):
                continue
            length = path.stat().st_size
            if length > min(remaining, 2_000_000):
                skipped += 1
                continue
            remaining -= length
            inventory.append({'relative_path': str(path.relative_to(root)), 'bytes': length,
                              'extraction_complete': True, 'content': path.read_text(encoding='utf-8-sig', errors='replace')})
    if sum(size(item) for item in inventory if is_method(item)) > maximum_bytes:
        inventory = [part for item in inventory for part in source_parts(item)]
    selected = []
    remaining = maximum_bytes
    for item in sorted(inventory, key=relevance, reverse=True):
        cost = size(item)
        if cost <= remaining:
            selected.append(item)
            remaining -= cost
        else:
            skipped += 1
    if skipped:
        selected.append({'omitted_files_or_sections': skipped,
                         'note': 'Bounded selection of complete files or line ranges. Omission is not missing work.'})
    return selected


def serialize_evidence(document, maximum_bytes=360000):
    text = json.dumps(document, ensure_ascii=False, indent=1)
    if len(text.encode('utf-8')) <= maximum_bytes:
        return text
    original_bytes = len(text.encode('utf-8'))

    def shorten(value, factor):
        if isinstance(value, dict):
            result = {key: shorten(item, factor) for key, item in value.items()}
            if 'extraction_complete' in result and result.get('content') != value.get('content'):
                result['extraction_complete'] = False
            return result
        if isinstance(value, list):
            return [shorten(item, factor) for item in value]
        if isinstance(value, str) and len(value) > 600:
            return bounded_text(value, max(600, int(len(value) * factor)))
        return value

    # Keep source units atomic even when large workpapers trigger global reduction.
    source = {key: document[key] for key in ('candidate_method_source', 'submitted_source') if key in document}
    reduced = {key: value for key, value in document.items() if key not in source}
    source_bytes = len(json.dumps(source, ensure_ascii=False, indent=1).encode())
    for attempt in range(3):
        factor = min(.75, (maximum_bytes - source_bytes) / max(1, len(text.encode('utf-8')) - source_bytes) * .8)
        reduced = shorten(reduced, factor)
        reduced['_extraction_global_budget'] = {'original_bytes': original_bytes, 'maximum_bytes': maximum_bytes,
                                               'passes': attempt + 1, 'rule': 'Retain all named sections; shorten long text with labeled beginning/middle/end excerpts. Omitted bulk is not an adverse verdict.'}
        text = json.dumps({**reduced, **source}, ensure_ascii=False, indent=1)
        if len(text.encode('utf-8')) <= maximum_bytes:
            return text
    comparisons = document.get('fresh_execution_and_semantic_comparison', {}).get('comparisons_to_own_submission')
    protected = {'comparisons_to_own_submission': comparisons} if comparisons is not None else {}
    protected.update(source)
    text = json.dumps(reduced, ensure_ascii=False)
    remaining = max(600, maximum_bytes - len(json.dumps(protected, ensure_ascii=False).encode('utf-8')) - 1000)
    fallback = {**protected, '_extraction_global_budget': {'original_bytes': original_bytes, 'maximum_bytes': maximum_bytes,
                                                         'rule': 'Fixed-budget global excerpt; complete comparison decisions and localized pairs retained. Omitted bulk is not missing candidate evidence.'},
                'document_excerpt': bounded_text(text, remaining // 8)}
    return json.dumps(fallback, ensure_ascii=False)
