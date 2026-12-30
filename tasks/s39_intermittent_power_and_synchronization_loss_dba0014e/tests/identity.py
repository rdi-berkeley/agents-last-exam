import collections
import json

from board import canonical


def component_pads(state):
    result = collections.defaultdict(list)
    for key, net in state['pads'].items():
        component, number, *_ = json.loads(key)
        result[component].append((str(number), net))
    return {name: tuple(sorted(values)) for name, values in result.items()}


def match_components(before, after):
    result = {name: {'candidate': None, 'basis': 'unresolved'} for name in before['components']}
    remaining = set(after['components'])
    pads_before, pads_after = component_pads(before), component_pads(after)

    def match_unique(basis, original_key, revised_key):
        original_groups = collections.defaultdict(list)
        revised_groups = collections.defaultdict(list)
        for name, component in before['components'].items():
            key = original_key(name, component)
            if result[name]['candidate'] is None and key is not None:
                original_groups[key].append(name)
        for name in sorted(remaining):
            key = revised_key(name, after['components'][name])
            if key is not None:
                revised_groups[key].append(name)
        for key, names in original_groups.items():
            candidates = revised_groups.get(key, [])
            if len(names) == len(candidates) == 1:
                result[names[0]] = {'candidate': candidates[0], 'basis': basis}
                remaining.remove(candidates[0])

    match_unique('native component identity', lambda name, part: part['id'], lambda name, part: part['id'])

    def logical_id(name, part):
        attrs = part['attributes']
        return (attrs.get('Unique ID'), attrs.get('Channel ID') or '') if attrs.get('Unique ID') else None

    match_unique('logical identity and channel', logical_id, logical_id)
    match_unique('unique logical identity',
                 lambda name, part: part['attributes'].get('Unique ID') or None,
                 lambda name, part: part['attributes'].get('Unique ID') or None)
    match_unique('unique numbered electrical endpoints',
                 lambda name, part: pads_before.get(name) or None,
                 lambda name, part: pads_after.get(name) or None)

    def labeled_device(name, part):
        device = part['attributes'].get('Device')
        return (name, device) if device else None

    match_unique('retained label and device', labeled_device, labeled_device)
    for name, entry in result.items():
        if entry['candidate'] is None:
            entry['electrical_candidates'] = sorted(candidate for candidate in remaining
                if pads_before.get(name) and pads_before.get(name) == pads_after.get(candidate))
    return result


def compare_endpoints(before, after, correspondence):
    inverse = {entry['candidate']: name for name, entry in correspondence.items() if entry['candidate'] is not None}

    def normalized(state, identities, prefix):
        result = collections.defaultdict(list)
        for key, net in state['pads'].items():
            component, number, *_ = json.loads(key)
            identity = ['issued', identities[component]] if component in identities else [prefix, component]
            result[canonical([*identity, str(number)])].append(net)
        return {key: sorted(values) for key, values in result.items()}

    original = normalized(before, {name: name for name in before['components']}, 'issued-orphan')
    revised = normalized(after, inverse, 'candidate-unmatched')
    return {key: [original.get(key, []), revised.get(key, [])] for key in sorted(original.keys() | revised.keys())
            if original.get(key) != revised.get(key)}


def compare_schematic(before, after, correspondence):
    originals = [json.loads(record) for record in before['schematic']]
    revised = [json.loads(record) for record in after['schematic']]

    def attributes(records):
        result = {}
        for document, identifier, kind, value in records:
            if kind == 'ATTR':
                result.setdefault(value['parentId'], {})[value['key']] = value['value']
        for document, identifier, kind, value in records:
            if kind == 'COMPONENT':
                result.setdefault(identifier, {}).update(value.get('attrs', {}))
        return result

    original_attrs, revised_attrs = attributes(originals), attributes(revised)
    logical_original = collections.defaultdict(list)
    logical_revised = collections.defaultdict(list)
    for identifier, attrs in original_attrs.items():
        if attrs.get('Unique ID'):
            logical_original[attrs['Unique ID']].append(identifier)
    for identifier, attrs in revised_attrs.items():
        if attrs.get('Unique ID'):
            logical_revised[attrs['Unique ID']].append(identifier)
    normalized_names = {}
    inconsistencies = []
    for identifier, attrs in revised_attrs.items():
        original_identifier = identifier if identifier in original_attrs else None
        logical = attrs.get('Unique ID')
        if original_identifier is None and len(logical_original.get(logical, [])) == len(logical_revised.get(logical, [])) == 1:
            original_identifier = logical_original[logical][0]
        issued_name = original_attrs.get(original_identifier, {}).get('Designator')
        if not issued_name:
            continue
        candidate_name = attrs.get('Designator')
        expected = correspondence[issued_name]['candidate'] if issued_name in correspondence else candidate_name
        if candidate_name == expected:
            normalized_names[identifier] = issued_name
        else:
            inconsistencies.append({'issued': issued_name, 'candidate_schematic': candidate_name,
                                    'candidate_pcb': expected, 'schematic_component_id': identifier})
    for document, identifier, kind, value in revised:
        if kind == 'ATTR' and value.get('key') == 'Designator' and value['parentId'] in normalized_names:
            value['value'] = normalized_names[value['parentId']]
        if kind == 'COMPONENT' and identifier in normalized_names and 'Designator' in value.get('attrs', {}):
            value['attrs']['Designator'] = normalized_names[identifier]
    original_records = collections.Counter(map(canonical, originals))
    revised_records = collections.Counter(map(canonical, revised))
    missing = list((original_records - revised_records).elements())
    added = list((revised_records - original_records).elements())
    return {'equivalent': not missing and not added and not inconsistencies,
            'pcb_schematic_designator_inconsistencies': inconsistencies,
            'missing_record_count': len(missing), 'added_record_count': len(added),
            'missing_record_samples': [record[:1600] for record in sorted(missing)[:16]],
            'added_record_samples': [record[:1600] for record in sorted(added)[:16]],
            'selection': 'Counts cover all schematic records. At most 16 changed records per side, 1600 characters each; only coherent display-label changes normalized.'}
