import json
from collections import Counter
from hashlib import sha256
from pathlib import Path


B4_SCOPE_POLICY = (
    'B4 owns the two R16 multi-source diagnosis conditions, including the three-way reconciliation. '
    'Review the diagnostic reports and selected public-source conflict dispositions/envelopes. '
    'These source facts support the diagnosis but do not replace the required explanation. '
    'E2 owns R18 runtime bitemporal behavior and the AUDIT-SAME-TIME revision test. '
    'Do not use that runtime conflict, unrelated temporal failures or a whole-probe status to deny B4. '
    'Conversely, do not excuse a wrong source priority or a guessed unresolved source conflict. '
    'Keep each item independent; no verdict or score is transferred between B4 and E2.'
)


def encoded(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), default=str)


def packed_table(rows, fields):
    constants = {name: pack(rows[0][name]) for name in fields
                 if all(encoded(row[name]) == encoded(rows[0][name]) for row in rows)}
    varying = [name for name in fields if name not in constants]
    return {'$fields': varying, '$constants': constants,
            '$rows': [[pack(row[name]) for name in varying] for row in rows]}


def pack(value):
    if isinstance(value, dict):
        return {name: pack(item) for name, item in value.items()}
    if isinstance(value, list):
        if len(value) >= 3 and all(isinstance(row, dict) for row in value):
            groups = {}
            for position, row in enumerate(value):
                groups.setdefault(tuple(sorted(row)), []).append((position, row))
            if len(groups) == 1:
                table = packed_table(value, sorted(value[0]))
            else:
                table = {'$groups': [dict(packed_table([row for position, row in entries], fields),
                                          positions=[position for position, row in entries])
                                     for fields, entries in groups.items()], '$length': len(value)}
            if len(encoded(table)) < len(encoded(value)):
                return table
        return [pack(item) for item in value]
    return value


def shared_evidence(value):
    value = json.loads(encoded(pack(value)))
    counts = Counter()

    def identify(node):
        text = encoded(node)
        return sha256(text.encode('utf-8')).hexdigest() if len(text) >= 256 else None

    def count(node):
        identity = identify(node)
        if identity is not None:
            counts[identity] += 1
        if isinstance(node, dict):
            for child in node.values():
                count(child)
        elif isinstance(node, list):
            for child in node:
                count(child)

    count(value)
    definitions = {}
    identities = {}

    def render(node, defining=False):
        identity = identify(node)
        if not defining and identity is not None and counts[identity] > 1:
            if identity not in identities:
                name = f'value_{len(identities) + 1}'
                identities[identity] = name
                definitions[name] = render(node, True)
            return {'$evidence_ref': identities[identity]}
        if isinstance(node, dict):
            if '$evidence_ref' in node or '$evidence_object' in node:
                return {'$evidence_object': [[key, render(child)] for key, child in sorted(node.items())]}
            return {key: render(child) for key, child in sorted(node.items())}
        if isinstance(node, list):
            return [render(child) for child in node]
        return node

    result = render(value)
    return {'encoding': 'Lossless shared evidence. Replace each {"$evidence_ref":"name"} with definitions[name], recursively. '
                        '{"$evidence_object":[[key,value],...]} preserves literal original object keys. '
                        'Existing $fields/$constants/$rows tables retain every row. Each evidence location remains independent; '
                        'sharing identical data never shares a criterion verdict.',
            'definitions': definitions, 'evidence': result}


def schema_comparison(before, after):
    changes = {}
    for kind in sorted(before.keys() | after.keys()):
        previous = {encoded(row): row for row in before.get(kind, [])}
        current = {encoded(row): row for row in after.get(kind, [])}
        previous_counts = Counter(encoded(row) for row in before.get(kind, []))
        current_counts = Counter(encoded(row) for row in after.get(kind, []))
        changes[kind] = {'unchanged': sum((previous_counts & current_counts).values()),
                         'removed': [previous[key] for key, count in sorted((previous_counts - current_counts).items())
                                     for unused in range(count)],
                         'added': [current[key] for key, count in sorted((current_counts - previous_counts).items())
                                   for unused in range(count)]}
    return {'base_schema': before, 'changes': changes,
            'meaning': 'Complete second schema is base_schema minus removed rows plus added rows. No object is sampled out; row order is immaterial.'}


def is_schema_inventory(value):
    categories = {'columns', 'keys', 'indexes', 'triggers', 'views', 'checks', 'routines'}
    return (isinstance(value, dict) and 'columns' in value and value.keys() <= categories
            and all(isinstance(rows, list) and all(isinstance(row, dict) for row in rows)
                    for rows in value.values()))


def probe_evidence(observation):
    if isinstance(observation, list):
        return [probe_evidence(item) for item in observation]
    if not isinstance(observation, dict):
        return observation
    result = {name: probe_evidence(item) for name, item in observation.items()}
    for before, after, name in [('installed', 'generated_schema', 'installed_vs_generated'),
                                ('before_schema', 'after_schema', 'maintenance_schemas')]:
        if name not in result and is_schema_inventory(result.get(before)) and is_schema_inventory(result.get(after)):
            result[name] = schema_comparison(result.pop(before), result.pop(after))
    return result


def select_conditions(observation, names):
    if observation['status'] == 'MISSING_OR_UNUSABLE_ADAPTER':
        return {
            'source_probe_status': observation['status'],
            'reason': observation['reason'],
            'selected_conditions': list(names),
            'unavailable_conditions': list(names),
            'actual': {},
            'assertions': [],
            'calls': [],
            'selection_contract': 'The named conditions were not observed because the candidate adapter is unavailable; '
                                  'no stage result or failed assertion is inferred. Assess independent evidence separately.',
        }
    stages = observation.get('actual') if observation['status'] == 'OBSERVED' else observation.get('completed_stages')
    if not isinstance(stages, dict):
        stages = {}
    selected = {
        'source_probe_status': observation['status'],
        'selected_conditions': list(names),
        'actual': {name: stages[name] for name in names if name in stages},
        'assertions': [record for record in observation.get('assertions', []) if record.get('condition') in names],
        'calls': [record for record in observation.get('calls', []) if record.get('condition') in names],
        'selection_contract': 'Complete observations for the named independent conditions only; '
                              'other conditions and their outcomes are outside this evidence selection.',
    }
    unavailable = [name for name in names if name not in stages]
    if unavailable:
        selected['unavailable_conditions'] = unavailable
        selected['unavailable_reason'] = 'No stage result was captured for these conditions; no failed assertion or success is inferred.'
        selected['source_probe_failure'] = {key: observation[key] for key in
            ('reason', 'exception_type', 'failure_location', 'traceback') if key in observation}
        if 'actual' in observation and not isinstance(observation['actual'], (dict, list)):
            selected['source_probe_failure']['actual'] = observation['actual']
    return selected


def criterion_probe_evidence(identity, probes, names):
    if identity == 'B4':
        selected = select_conditions(probes['public_events'], [
            'disposition_EV-204_204', 'disposition_EV-204_205',
            'persisted_source_context_TX-204', 'persisted_source_context_TX-205'])
        selected.pop('source_probe_status')
        selected['selection_contract'] = B4_SCOPE_POLICY
        return {'public_events': probe_evidence(selected)}
    selected = {name: probe_evidence(select_conditions(probes[name], ['legacy_parity'])
                                if identity == 'E4' and name == 'temporal_boundaries' else probes[name])
            for name in names}
    if identity != 'D5' and 'maintenance' in selected:
        for stage in ('actual', 'completed_stages'):
            value = selected['maintenance'].get(stage)
            if isinstance(value, dict):
                value.pop('regenerated_upgrade', None)
    return selected
