import collections
import csv
from decimal import Decimal, InvalidOperation
import io
import json
import math
import re


def column_key(value):
    return re.sub(r'[^a-z0-9]', '', str(value).lower())


def reference_members(value, known):
    text = str(value).strip()
    if text in known:
        return [text]
    return [token for token in re.split(r'[,;\s]+', text) if token]


def bounded_row(row):
    return {str(key): str(value)[:240] for key, value in list(row.items())[:32]}


def comparison_readback(rows, fields):
    if sum(any(re.fullmatch(r'[+\-\d.eE]+', str(row.get(field, ''))) for row in rows) for field in fields) < 2:
        return None
    candidates = [field for field in fields if column_key(field) in
                  ('case', 'scenario', 'variant', 'design', 'configuration', 'build', 'caseid', 'variantid')]
    if not candidates:
        candidates = [field for field in fields if 1 < len({row.get(field) for row in rows}) <= 24
                      and all(not re.fullmatch(r'[+\-\d.eE]+', str(row.get(field, ''))) for row in rows)]
    if not candidates:
        return None
    field = min(candidates, key=lambda field: (column_key(field) not in ('variant', 'design', 'configuration'), column_key(field)))
    variants = sorted({str(row.get(field, '')) for row in rows})
    if len(variants) < 2:
        return None
    chosen_variants = variants[:24]
    by_variant = {variant: [row for row in rows if str(row.get(field, '')) == variant] for variant in chosen_variants}
    shared = {}
    for column in fields:
        if column == field:
            continue
        values = [{str(row.get(column, '')) for row in group} for group in by_variant.values()]
        intersection = set.intersection(*values)
        if intersection and all(values[0] == value for value in values[1:]):
            shared[column] = sorted(intersection)
    varying = [column for column, values in shared.items() if len(values) > 1]
    constants = {column: values[0] for column, values in shared.items() if len(values) == 1}
    groups = collections.defaultdict(lambda: collections.defaultdict(list))
    for variant, variant_rows in by_variant.items():
        for row in variant_rows:
            key = tuple(str(row.get(column, '')) for column in varying)
            groups[key][variant].append(row)
    def ordered_value(value):
        try:
            number = Decimal(value)
        except InvalidOperation:
            return (1, value)
        return (0, number) if number.is_finite() else (1, value)

    matched = sorted((key for key, group in groups.items() if shared and len(group) == len(chosen_variants)),
                     key=lambda values: tuple(ordered_value(value) for value in values))
    selected_keys = [matched[index] for index in sorted({0, len(matched) // 2, len(matched) - 1})] if matched else []
    selections = []
    for key in selected_keys:
        selected_rows = []
        for variant in chosen_variants:
            group = sorted(groups[key][variant], key=lambda row: json.dumps(row, sort_keys=True))
            selected_rows.extend(group[:2])
        selections.append({'shared_values': dict(zip(varying, key)), 'rows': selected_rows})
    if not selections:
        selections.append({'shared_values': None, 'rows': [min(group, key=lambda row: json.dumps(row, sort_keys=True))
                                                          for group in by_variant.values()]})
    return {'variant_field': field, 'variant_count': len(variants), 'selected_variants': chosen_variants,
            'shared_constants': constants, 'shared_varying_fields': varying,
            'matched_group_count': len(matched), 'selected_groups': selections,
            'scope': 'Actual rows, stratified across variant labels at equal shared field values where available. '
                     'Shared fields are observed equality, not inferred circuit inputs; consult the submitted '
                     'equations and field definitions to establish matched physical assumptions. No variant role '
                     'or correctness is inferred from its name. Unshown groups/variants are not absent.'}


def comparison_snippets(readback, label, fields):
    snippets = []
    for number, group in enumerate(readback['selected_groups'], 1):
        buffer = io.StringIO()
        writer = csv.DictWriter(buffer, fieldnames=fields, extrasaction='ignore')
        writer.writeheader()
        writer.writerows(group['rows'])
        context = {key: value for key, value in readback.items() if key != 'selected_groups'}
        context['selected_shared_values'] = group['shared_values']
        context['sample_rows'] = len(group['rows'])
        text = json.dumps(context, ensure_ascii=False) + '\n' + buffer.getvalue()
        snippets.append((f'{label}:computed-comparison:group{number}', text))
    return snippets


def table_evidence(collected):
    result = {'roles': {}, 'tables': [], 'confirmed_unreadable': collected['table_errors'],
              'scope': 'Only actual table content and independent readback establish correctness. An index or selected filename does not. Unrecognized schemas require semantic review of the rows and report conventions; they are not automatically invalid.'}
    inspected = {summary['file'].split(':', 1)[0] for summary in collected['tables']}
    unreadable = {entry['file'] for entry in collected['table_errors']}
    declarations = collected['role_selection']['declared_tables']['declarations']
    declared_present = {entry['path'] for entry in declarations if entry['exists']}
    declared_missing = [entry for entry in declarations if not entry['exists']]
    uninspected = sorted(declared_present - inspected - unreadable)
    result['declaration_coverage'] = {
        'declared_present_count': len(declared_present), 'inspected_count': len(declared_present & inspected),
        'confirmed_unreadable': sorted(declared_present & unreadable),
        'declared_but_unread_count': len(uninspected), 'declared_but_unread': uninspected[:16],
        'declared_but_absent_count': len(declared_missing), 'declared_but_absent': declared_missing[:16],
        'example_limit': 16,
        'scope': 'Counts start from report declarations, not selected files. Present but unread files are extraction omissions, never candidate defects or established matches. Absent declarations are confirmed against the delivered inventory; interpret their role in the report.'}
    for role in ('components', 'placement', 'connectivity', 'mating_tables', 'declared_tables', 'semantic_tables'):
        selected = collected['role_selection'][role]['selected']
        if set(selected) - inspected - unreadable:
            raise RuntimeError(f'Selected {role} evidence was not inspected: {sorted(set(selected) - inspected - unreadable)}')
        result['roles'][role] = {'selected_data_files': selected,
                                 'status': 'actual data inspected' if set(selected) & inspected else 'no readable data identified',
                                 'omitted_distinct_candidates': collected['role_selection'][role]['omitted']}
    for summary in collected['tables']:
        entry = next(entry for entry in collected['inventory'] if summary['file'] == entry['path'] or summary['file'].startswith(entry['path'] + ':'))
        result['tables'].append({'file': summary['file'], 'rows': summary['rows'], 'columns': summary['columns'],
                                 'first_rows': [bounded_row(row) for row in summary['first_rows'][:3]],
                                 'comparison_coverage': {key: value for key, value in (summary.get('comparison_readback') or {}).items()
                                                         if key != 'selected_groups'},
                                 'sample_scope': 'First rows alone do not cover comparisons. Criterion-specific evidence includes stratified actual variant rows and model text.',
                                 'nonfinite_cells': summary['nonfinite_cells'], 'declared_roles': entry['declared_roles'],
                                 'comparison_declared': entry['comparison_declared'], 'index_locations': entry['index_locations'][:2]})
    return result


def assembly_table_evidence(collected, budget=64000):
    paths = set(collected['role_selection']['mating_tables']['selected'])
    paths.update(collected['role_selection']['semantic_tables']['selected'])
    tables = [(label, rows) for label, rows in collected['raw_tables'] if label.split(':', 1)[0] in paths]
    readbacks = []
    remaining = budget
    for index, (label, rows) in enumerate(sorted(tables)):
        allowance = remaining // (len(tables) - index)
        encoded = json.dumps(rows, ensure_ascii=False)
        if len(encoded) <= allowance:
            selected_rows = list(enumerate(rows, 2))
        else:
            selected_rows = []
            used = 0
            ordered = sorted(enumerate(rows, 2), key=lambda pair: (pair[0] % 2, pair[0]))
            for row_number, row in ordered:
                size = len(json.dumps(row, ensure_ascii=False)) + 40
                if used + size <= allowance:
                    selected_rows.append((row_number, row))
                    used += size
            selected_rows.sort()
        data = {'file': label, 'row_count': len(rows), 'columns': list(rows[0]) if rows else [],
                'rows': [{'row': number, 'values': row} for number, row in selected_rows],
                'omitted_rows': len(rows) - len(selected_rows), 'complete': len(rows) == len(selected_rows)}
        readbacks.append(data)
        remaining -= min(remaining, len(json.dumps(data, ensure_ascii=False)))
    return {'tables': readbacks, 'scope': 'Actual mating rows and semantic fallback for unknown headers. All small tables are complete, including every wiring column; large tables are explicitly sampled. Read column meanings and endpoint roles with the report. Omitted rows are not missing deliverables. This is evidence, not a score.'}


def component_coverage(rows, reference_key, native):
    references = [reference for row in rows for reference in reference_members(row.get(reference_key, ''), native['parts'])]
    counts = collections.Counter(references)
    missing = sorted(native['parts'].keys() - counts.keys())
    unknown = sorted(counts.keys() - native['parts'].keys())
    return {'table_component_count': len(counts), 'native_component_count': len(native['parts']),
            'absent_native_component_count': len(missing), 'absent_native_examples': missing[:16],
            'unresolved_reference_count': len(unknown), 'unresolved_reference_examples': unknown[:16],
            'repeated_reference_count': sum(count > 1 for count in counts.values()),
            'scope': 'Coverage of all native components including DNP/test pads; interpret declared assembly options and grouped schemas rather than imposing one-row-per-part.'}


def assembly_readback(rows, normalized, reference_key, native):
    status_key = next((normalized[key] for key in ('assemblystatus', 'assembly', 'fitted', 'population') if key in normalized), None)
    if status_key is None:
        return None
    aliases = {'fit': 'FIT', 'fitted': 'FIT', 'populated': 'FIT', 'yes': 'FIT', 'true': 'FIT',
               'dnp': 'DNP', 'dnf': 'DNP', 'notfitted': 'DNP', 'notpopulated': 'DNP', 'no': 'DNP', 'false': 'DNP'}
    conflicts = []
    classes = collections.defaultdict(list)
    count = 0
    for row in rows:
        for reference in reference_members(row.get(reference_key, ''), native['parts']):
            if reference not in native['parts']:
                continue
            attributes = native['parts'][reference]['attributes']
            declared = str(row.get(status_key, ''))
            observed = str(attributes.get('Assembly', ''))
            entry = {'reference': reference, 'exported_assembly': declared, 'native_assembly': observed,
                     'native_add_into_BOM': attributes.get('Add into BOM'), 'native_description': str(attributes.get('Description', ''))[:240]}
            count += 1
            group = (declared, observed)
            if len(classes) < 16 and len(classes[group]) < 2:
                classes[group].append(entry)
            left, right = aliases.get(column_key(declared)), aliases.get(column_key(observed))
            if left is not None and right is not None and left != right:
                conflicts.append(entry)
    return {'readback_count': count, 'explicit_fit_dnp_conflict_count': len(conflicts), 'conflict_examples': conflicts[:16],
            'assembly_class_examples': [entry for group in sorted(classes) for entry in classes[group]],
            'scope': 'Compare explicit native Assembly to declared fit/DNP. A no-BOM bare pad is not automatically DNP; other assembly options require the report definition. Missing native assembly metadata is not invented.'}


def placement_readback(rows, normalized, reference_key, native):
    horizontal = next((normalized[key] for key in ('xmm', 'positionxmm', 'centerxmm', 'xin', 'xinch', 'xmils', 'x') if key in normalized), None)
    vertical = next((normalized[key] for key in ('ymm', 'positionymm', 'centerymm', 'yin', 'yinch', 'ymils', 'y') if key in normalized), None)
    rotation = next((normalized[key] for key in ('rotationdeg', 'rotationdegrees', 'rotation', 'angledeg', 'angle') if key in normalized), None)
    side = next((normalized[key] for key in ('side', 'boardside', 'layer') if key in normalized), None)
    if not horizontal or not vertical:
        return None
    scales = {'mm': 1, 'in': 25.4, 'inch': 25.4, 'mils': .0254}
    units = {axis: next((factor for unit, factor in scales.items() if column_key(axis).endswith(unit)), None) for axis in (horizontal, vertical)}
    readback = []
    deltas = []
    invalid = []
    orientation_differences = []
    for number, row in enumerate(rows, 2):
        reference = str(row.get(reference_key, '')).strip()
        if reference not in native['parts']:
            continue
        placement = native['parts'][reference]['placement']
        origin = [placement['x'] * .0254, placement['y'] * .0254]
        entry = {'row': number, 'reference': reference, 'exported': bounded_row(row),
                 'native_origin_mm': origin, 'native_angle_deg': placement.get('angle', 0),
                 'native_side': {1: 'TOP', 2: 'BOTTOM'}.get(placement.get('layerId'), placement.get('layerId'))}
        try:
            numbers = [float(row[column]) for column in (horizontal, vertical)]
            angle = float(row[rotation]) if rotation else None
        except (ValueError, TypeError):
            invalid.append({'row': number, 'reference': reference, 'reason': 'Coordinate/angle is not a finite number under the identified numeric schema'})
        else:
            if not all(math.isfinite(value) for value in numbers + ([] if angle is None else [angle])):
                invalid.append({'row': number, 'reference': reference, 'reason': 'Non-finite coordinate/angle'})
            else:
                if all(units.values()):
                    delta = math.dist(origin, [value * units[column] for column, value in zip((horizontal, vertical), numbers)])
                    entry['distance_from_native_origin_mm'] = round(delta, 6)
                    deltas.append((delta, entry))
                if angle is not None:
                    entry['rotation_difference_modulo_360_deg'] = round(abs((angle - placement.get('angle', 0) + 180) % 360 - 180), 6)
                declared_side = str(row.get(side, '')).strip().upper()
                if declared_side in ('TOP', 'BOTTOM'):
                    entry['side_differs'] = declared_side != entry['native_side']
                if entry.get('side_differs') or entry.get('rotation_difference_modulo_360_deg', 0) > 0:
                    orientation_differences.append(entry)
        readback.append(entry)
    selected = readback[:8] + [entry for delta, entry in sorted(deltas, key=lambda pair: (-pair[0], pair[1]['row']))[:8]]
    return {'identified_columns': {'reference': reference_key, 'x': horizontal, 'y': vertical, 'rotation': rotation, 'side': side},
            'readback_count': len(readback), 'invalid_numeric_count': len(invalid), 'invalid_numeric_examples': invalid[:16],
            'orientation_difference_count': len(orientation_differences), 'orientation_difference_examples': orientation_differences[:8],
            'max_distance_from_native_origin_mm': max((delta for delta, entry in deltas), default=None),
            'readback_examples': list({entry['row']: entry for entry in selected}.values()),
            'scope': 'Numeric deltas compare native footprint origins and angles, not an assumed pick centroid. Apply the report origin, units, axis/mirror and rotation conventions before judging discrepancies; unknown conventions are not a clean match or an automatic failure.'}
