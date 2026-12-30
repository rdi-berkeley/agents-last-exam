"""Bounded physical-parameter evidence, independent of submitted naming conventions."""
import json
import math
import re

from serialization import serialized_number_equal


ALIASES = {
    'body_mass': 'mass', 'mass': 'mass', 'link_mass': 'mass',
    'body_com': 'com', 'com': 'com', 'center_of_mass': 'com', 'centre_of_mass': 'com',
    'body_inertia': 'inertia', 'inertia': 'inertia', 'inertia_tensor': 'inertia',
    'dof_damping': 'damping', 'damping': 'damping', 'viscous_damping': 'damping',
    'dof_frictionloss': 'frictionloss', 'frictionloss': 'frictionloss',
    'dof_armature': 'armature', 'armature': 'armature', 'rotor_inertia': 'armature',
    'timestep': 'timestep', 'time_step': 'timestep', 'gravity': 'gravity',
}
UNITS = {
    'mass': {'kg': 1, 'g': 0.001},
    'com': {'m': 1, 'mm': 0.001, 'cm': 0.01},
    'inertia': {'kgm^2': 1, 'kg*m^2': 1, 'kgm2': 1, 'kg*mm^2': 1e-6},
    'damping': {'N*m*s/rad': 1, 'Nms/rad': 1, 'N*m*s': 1},
    'frictionloss': {'N*m': 1, 'Nm': 1},
    'armature': {'kgm^2': 1, 'kg*m^2': 1, 'kgm2': 1},
    'timestep': {'s': 1, 'ms': 0.001},
    'gravity': {'m/s^2': 1, 'm/s2': 1, 'ms^-2': 1},
}


def inertia_tensor(principal, quaternion):
    real, axis_x, axis_y, axis_z = map(float, quaternion)
    norm = math.sqrt(sum(float(value) ** 2 for value in quaternion))
    if not norm:
        raise ValueError('Zero inertia quaternion')
    real, axis_x, axis_y, axis_z = (value / norm for value in (real, axis_x, axis_y, axis_z))
    rotation = [
        [1 - 2 * (axis_y ** 2 + axis_z ** 2), 2 * (axis_x * axis_y - axis_z * real), 2 * (axis_x * axis_z + axis_y * real)],
        [2 * (axis_x * axis_y + axis_z * real), 1 - 2 * (axis_x ** 2 + axis_z ** 2), 2 * (axis_y * axis_z - axis_x * real)],
        [2 * (axis_x * axis_z - axis_y * real), 2 * (axis_y * axis_z + axis_x * real), 1 - 2 * (axis_x ** 2 + axis_y ** 2)],
    ]
    return [[sum(rotation[row][axis] * principal[axis] * rotation[column][axis] for axis in range(3))
             for column in range(3)] for row in range(3)]


def compiled_parameters(model, arm):
    import mujoco

    bodies = []
    for body_id in range(1, model.nbody):
        if model.body_mass[body_id] <= 0:
            continue
        bodies.append({
            'element': mujoco.mj_id2name(model, mujoco.mjtObj.mjOBJ_BODY, body_id),
            'mass': float(model.body_mass[body_id]), 'com': model.body_ipos[body_id].tolist(),
            'inertia_principal': model.body_inertia[body_id].tolist(),
            'inertia_quaternion_wxyz': model.body_iquat[body_id].tolist(),
            'inertia': inertia_tensor(model.body_inertia[body_id], model.body_iquat[body_id]),
        })
    bodies.sort(key=lambda item: str(item['element']))
    return {
        'bodies': bodies[:32], 'bodies_omitted': max(0, len(bodies) - 32),
        'joints': [dict(element=name, damping=float(model.dof_damping[address]),
                        frictionloss=float(model.dof_frictionloss[address]),
                        armature=float(model.dof_armature[address]))
                   for name, address in zip(arm.names, arm.vadr)],
        'actuator_gain': model.actuator_gainprm[arm.act, 0].tolist(),
        'physics': {'timestep': float(model.opt.timestep), 'gravity': model.opt.gravity.tolist(),
                    'integrator': mujoco.mjtIntegrator(model.opt.integrator).name},
        'conventions': 'SI: kg, m, kg*m^2, N*m*s/rad, N*m, s, m/s^2. COM and the full symmetric '
                       'inertia tensor are in the body frame, about the COM. Principal moments and '
                       'their wxyz orientation are an equivalent representation. Values come from '
                       'the compiled submitted MJCF, not an Oracle naming template.',
    }


def parameter_name(text):
    return ALIASES.get(re.sub(r'[\s-]+', '_', text.strip().lower()))


def components(record):
    name = record.get('parameter', '')
    value = record.get('value')
    unit = record.get('unit', '')
    single = parameter_name(name)
    if single:
        return [(single, value, unit)]
    parts = [parameter_name(part) for part in re.split(r'[/,;+]', name)]
    if len(parts) > 1 and all(parts):
        if isinstance(value, dict):
            values = {parameter_name(key): item for key, item in value.items()}
            if all(part in values for part in parts):
                value = [values[part] for part in parts]
        units = unit.split('/')
        if isinstance(value, list) and len(value) == len(parts) == len(units):
            return list(zip(parts, value, units))
    return []


def flatten(value):
    if isinstance(value, (list, tuple)):
        return [number for item in value for number in flatten(item)]
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError('Not a finite numeric value')
    return [value]


def numeric_observations(record, expected):
    element = record.get('element')
    target = next((item for item in expected['bodies'] + expected['joints'] if item['element'] == element), {})
    results = []
    for name, value, unit in components(record):
        reference = expected['physics'].get(name) if name in ('gravity', 'timestep') else target.get(name)
        unit_key = re.sub(r'\([^)]*\)', '', unit).replace(' ', '').replace('²', '^2').replace('·', '*')
        scale = UNITS[name].get(unit_key)
        if reference is None or scale is None:
            continue
        try:
            if name == 'inertia':
                if isinstance(value, dict) and 'principal' in value and 'iquat_wxyz' in value:
                    value = inertia_tensor(value['principal'], value['iquat_wxyz'])
                elif isinstance(value, list) and len(value) == 6:
                    xx, yy, zz, xy, xz, yz = value
                    value = [[xx, xy, xz], [xy, yy, yz], [xz, yz, zz]]
            actual, wanted = flatten(value), flatten(reference)
            absolute = 1e-9 if name in ('damping', 'frictionloss', 'armature') else 1e-6
            matches = len(actual) == len(wanted) and all(
                serialized_number_equal(number * scale, goal, absolute=absolute)
                for number, goal in zip(actual, wanted))
        except (TypeError, ValueError, KeyError, IndexError, OverflowError):
            continue
        results.append({'quantity': name, 'matches_compiled_SI': matches,
                        'absolute_tolerance': absolute, 'relative_tolerance': 1e-6,
                        'interpretation': 'direct body-frame comparison; inspect raw record for a different stated frame'})
    return results


def bounded(value, depth=0):
    if isinstance(value, str):
        return value if len(value) <= 1200 else value[:1200] + f' [omitted {len(value) - 1200} characters]'
    if depth >= 5 and isinstance(value, (list, dict)):
        return '[nested content omitted]'
    if isinstance(value, list):
        result = [bounded(item, depth + 1) for item in value[:24]]
        return result + ([f'[omitted {len(value) - 24} items]'] if len(value) > 24 else [])
    if isinstance(value, dict):
        keys = sorted(value)[:16]
        result = {key[:120]: bounded(value[key], depth + 1) for key in keys}
        if len(value) > len(keys):
            result['_omitted_keys'] = len(value) - len(keys)
        return result
    return value


def selection_priority(record):
    if components(record):
        return 0
    text = record.get('parameter', '') + ' ' + record.get('source', '')
    return 1 if re.search(r'mass|inertia|\bcom\b|grav|damp|friction|armature|time.?step|physics|'
                          r'rotor|viscous|cent[er]+|moment|integration', text, re.I) else 2


def provenance_evidence(info, expected):
    targets = {item['element'] for item in expected['bodies'] + expected['joints']}
    groups = {}
    for record in info.get('provenance', []):
        element = record.get('element', '')
        group = element if element in targets else '__global_or_other__'
        rendered = json.dumps(bounded(record), sort_keys=True, ensure_ascii=False)
        key = (record.get('parameter', ''), rendered)
        groups.setdefault(group, {})[key] = (record, rendered)
    selected = []
    for group in sorted(groups):
        entries = groups[group]
        by_parameter = {}
        for key in sorted(entries, key=lambda key: (selection_priority(entries[key][0]), key)):
            by_parameter.setdefault(key[0], []).append(entries[key])
        ordered = [records[index] for index in range(2) for records in by_parameter.values() if index < len(records)]
        selected.extend(ordered[:24 if group == '__global_or_other__' else 8])
    rows = []
    used_bytes = 0
    for record, rendered in selected:
        row = {'record': json.loads(rendered), 'numeric_observations': numeric_observations(record, expected)}
        size = len(json.dumps(row, ensure_ascii=False).encode())
        if used_bytes + size > 180000:
            continue
        rows.append(row)
        used_bytes += size
    return {'compiled_model': expected, 'records': rows,
            'selection': {'total_records': len(info.get('provenance', [])), 'selected_records': len(rows),
                          'omitted_records': len(info.get('provenance', [])) - len(rows),
                          'rule': 'Order-independent unique records, physical-quantity mentions prioritized, '
                                  'first two per parameter, at most eight per '
                                  'sampled body/joint and 24 global/other; 180000 record bytes. Long fields excerpted. '
                                  'Omissions are uninspected, not evidence of absent provenance.'}}
