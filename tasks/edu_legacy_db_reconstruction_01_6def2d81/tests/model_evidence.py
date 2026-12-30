from collections import Counter
from hashlib import sha256
from pathlib import Path

from lxml import etree
import modeltool
from evidence import encoded, schema_comparison


INCIDENTAL = {'CreationDate', 'Creator', 'ModificationDate', 'Modifier', 'SessionID'}


CONCEPTUAL_REFERENCE_POLICY = (
    'For C1, reference_comparison contains the complete conceptual graph extracted from the protected, '
    'expert-supplied CDM with exactly the same parser as the candidate, followed by all candidate changes. '
    'Keep that full reference as comparison evidence, not proof of correctness. Independently assess all three '
    'conditions against public business constraints, conceptual instance granularity, cardinality, identifiers '
    'and physical implementation. An inherited reference defect is not exempt from these conditions. '
    'In particular, the public legacy_fixture accepts multiple distinct phones and addresses for one person. '
    'Check whether the actual CDM represents those values consistently with its PDM keys and columns. '
    'A scalar contact value in an entity identified only by personId cannot distinguish multiple contact instances; '
    'consider any explicit alternative collection, composite identifier, surrogate identity or other valid model semantics. '
    'Inspect unchanged structures as well as additions/removals/changes. Structural check success or matching '
    'entity counts does not establish business consistency. Legacy regression supplies contact behavior only for C1; '
    'its audit retention, permissions and statistics belong to I1, not C1. '
    'Differences are not automatically errors: equivalent identifiers, names, relationship orientation, '
    'inheritance representations and alternative valid designs remain acceptable. '
    'Judge semantics, not exact reference equality; no condition is waived or added.'
)


def conceptual_graph(tree):
    objects = modeltool.identifiers(tree)
    entities = []
    for entity in modeltool.definitions(tree, 'Entity'):
        attributes = []
        for column in entity.findall('c:Attributes/o:EntityAttribute', modeltool.NS):
            items = modeltool.referenced(column, 'DataItem', objects)
            definition = items[0] if items else column
            attributes.append({'code': modeltool.effective_code(column, objects),
                'mandatory': modeltool.attr(column, 'BaseAttribute.Mandatory'),
                'datatype': modeltool.attr(definition, 'DataType'),
                'native_attribute_properties': native_properties(column),
                'native_dataitem_properties': native_properties(definition)})
        identifiers = [{'code': modeltool.attr(identifier, 'Code'),
                        'members': [modeltool.effective_code(member, objects) for member in
                                    modeltool.referenced(identifier, 'Identifier.Attributes', objects)]}
                       for identifier in entity.findall('c:Identifiers/o:Identifier', modeltool.NS)]
        entities.append({'code': modeltool.attr(entity, 'Code'), 'attributes': attributes, 'identifiers': identifiers,
                         'primary_identifiers': [modeltool.attr(row, 'Code') for row in
                                                 modeltool.referenced(entity, 'PrimaryIdentifier', objects)]})
    relationships = [{'kind': row['kind'], 'attributes': {name: value for name, value in row['attributes'].items()
                      if name not in {'ObjectID', 'CreationDate', 'Creator', 'ModificationDate', 'Modifier'}},
                      'links': {name: [{'code': link['code'], 'kind': link['kind']} for link in links]
                                for name, links in row['links'].items()}}
                     for row in modeltool.inventory(tree) if row['kind'] in {'Relationship', 'Inheritance', 'InheritanceLink'}]
    return {'entities': {entity['code']: entity for entity in entities},
            'relationships': {str(number) + ':' + row['attributes'].get('Code', row['kind']): row
                              for number, row in enumerate(relationships)}}


def conceptual_rows(graph):
    def unordered(value):
        if isinstance(value, dict):
            return {name: unordered(member) for name, member in value.items()}
        if isinstance(value, list):
            return sorted((unordered(member) for member in value), key=encoded)
        return value
    return {kind: [unordered(row) for row in graph.get(kind, {}).values()]
            for kind in ('entities', 'relationships')}


def native_properties(node):
    return {etree.QName(child).localname: child.text or '' for child in node
            if isinstance(child.tag, str) and child.tag.startswith('{attribute}')
            and etree.QName(child).localname not in INCIDENTAL | {'ObjectID', 'History'}}


def physical_graph(tree):
    objects = modeltool.identifiers(tree)
    tables = []
    for table in modeltool.definitions(tree, 'Table'):
        primary = {key.get('Id') for key in modeltool.referenced(table, 'PrimaryKey', objects)}
        tables.append({'code': modeltool.attr(table, 'Code'),
            'columns': [native_properties(column) for column in table.findall('c:Columns/o:Column', modeltool.NS)],
            'keys': [{'code': modeltool.attr(key, 'Code'), 'primary': key.get('Id') in primary,
                      'columns': [modeltool.attr(column, 'Code') for column in modeltool.referenced(key, 'Key.Columns', objects)]}
                     for key in table.findall('c:Keys/o:Key', modeltool.NS)]})
    return tables


def conceptual_reference_evidence(native, expert):
    result = {}
    for version in ('2_0', '2_1'):
        source = Path(expert) / f'03_reference_solution_private/release_{version}/academic.cdm'
        reference = conceptual_graph(modeltool.read(source))
        candidate = native[version]['cdm']
        graph = candidate.get('semantic_graph', {})
        result[version] = {
            'cdm': graph,
            'physical_tables': native[version]['pdm'].get('semantic_tables', []),
            'physical_state': {name: native[version]['pdm'][name] for name in ('missing', 'invalid_xml')
                               if name in native[version]['pdm']},
            'check': candidate.get('check'),
            'candidate_state': {name: candidate[name] for name in ('missing', 'invalid_xml') if name in candidate},
            'expert_reference': {'path': str(source.relative_to(expert)),
                                 'sha256': sha256(source.read_bytes()).hexdigest(),
                                 'role': 'protected expert-supplied comparison, not independent correctness evidence'},
            'reference_comparison': schema_comparison(conceptual_rows(reference), conceptual_rows(graph)),
        }
    return result


def object_key(row):
    identity = row['attributes'].get('ObjectID')
    return modeltool.identity_key(identity) if identity else (row['kind'], row['attributes'].get('Code', row['local_id']))


def material_object(row):
    attributes = {name: value for name, value in row['attributes'].items() if name not in INCIDENTAL}
    if attributes.get('ObjectID'):
        attributes['ObjectID'] = modeltool.identity_key(attributes['ObjectID'])
    links = {name: [dict(link, object_id=modeltool.identity_key(link['object_id']))
                   if link.get('object_id') else link for link in values]
             for name, values in row['links'].items()}
    return {'kind': row['kind'], 'attributes': attributes, 'links': links}


def model_delta(before, after):
    previous = {object_key(row): material_object(row) for row in before}
    current = {object_key(row): material_object(row) for row in after}
    shared = previous.keys() & current.keys()
    return {'previous_count': len(previous), 'current_count': len(current),
            'retained_count': len(shared),
            'unchanged_by_kind': dict(Counter(current[key]['kind'] for key in shared if previous[key] == current[key])),
            'added_objects': [current[key] for key in sorted(current.keys() - previous.keys(), key=str)],
            'removed_objects': [previous[key] for key in sorted(previous.keys() - current.keys(), key=str)],
            'modified_objects': [{'before': previous[key], 'after': current[key]}
                                 for key in sorted(shared, key=str) if previous[key] != current[key]]}


def member_scopes(tree):
    objects = modeltool.identifiers(tree)
    result = []
    for owner_kind, collection in [('Entity', 'Attributes'), ('Table', 'Columns')]:
        for owner in modeltool.definitions(tree, owner_kind):
            for child in owner.xpath('c:' + collection + '/*', namespaces=modeltool.NS):
                member = objects.get(child.get('Ref')) if child.get('Ref') else child
                if member is None:
                    continue
                data_items = modeltool.referenced(member, 'DataItem', objects)
                definition = data_items[0] if data_items else member
                identity = modeltool.attr(member, 'ObjectID')
                owner_identity = modeltool.attr(owner, 'ObjectID')
                result.append({'owner': modeltool.attr(owner, 'Code'),
                               'owner_kind': owner_kind,
                               'owner_object_id': modeltool.identity_key(owner_identity) if owner_identity else None,
                               'member': modeltool.effective_code(member, objects),
                               'object_id': modeltool.identity_key(identity) if identity else None,
                               'datatype': modeltool.attr(definition, 'DataType'),
                               'mandatory': modeltool.attr(member, 'Column.Mandatory') or modeltool.attr(member, 'BaseAttribute.Mandatory')})
    return result


def generation_metadata(tree):
    objects = modeltool.identifiers(tree)
    fields = ('ObjectID', 'Name', 'Code', 'TargetID', 'TargetClassID',
              'TargetModelID', 'TargetModelClassID', 'TargetModelURL')

    def describe(node):
        reference = node.get('Ref')
        target = objects.get(reference) if reference else node
        result = {'kind': etree.QName(node).localname}
        if reference:
            result['local_reference'] = reference
        if target is None:
            return dict(result, unresolved_reference=True)
        identity = modeltool.attr(target, 'ObjectID')
        result.update(local_id=target.get('Id'),
                      object_id=modeltool.identity_key(identity) if identity else None,
                      attributes={field: modeltool.attr(target, field) for field in fields
                                  if target.find('a:' + field, modeltool.NS) is not None})
        return result

    origins = [{'owner': describe(collection.getparent()), 'origin': describe(origin)}
               for collection in tree.xpath('//c:GenerationOrigins', namespaces=modeltool.NS)
               for origin in collection if isinstance(origin.tag, str)]
    targets = []
    for collection in tree.xpath('//c:TargetModels', namespaces=modeltool.NS):
        for entry in collection:
            if not isinstance(entry.tag, str):
                continue
            target = objects.get(entry.get('Ref')) if entry.get('Ref') else entry
            targets.append({'owner': describe(collection.getparent()), 'target': describe(entry),
                            'session_shortcuts': [describe(shortcut) for shortcut in
                                target.xpath('c:SessionShortcuts/*', namespaces=modeltool.NS)]
                                if target is not None else []})
    return {'models': [describe(model) for model in modeltool.definitions(tree, 'Model')],
            'generation_origins': origins, 'target_models': targets,
            'interpretation': 'Native source/target declarations. Compare identities with submitted models, '
                              'verified endpoint mappings, native merge reproduction and before/after effects. Target URLs are stored '
                              'provenance, not required live paths. Absent declarations do not rule out an '
                              'equivalent documented mechanism.'}


def maintenance_models(directory, kind, release_rows):
    paths = sorted(path for path in Path(directory).rglob('*') if path.is_file() and path.suffix.lower() == '.' + kind)
    candidates = []
    invalid = []
    for path in paths:
        try:
            tree = modeltool.read(path)
        except etree.XMLSyntaxError as error:
            invalid.append({'path': str(path), 'invalid_xml': str(error)})
            continue
        rows = modeltool.inventory(tree)
        delta = model_delta(release_rows, rows)
        candidates.append({'path': path, 'rows': rows, 'delta': delta})
    if not candidates:
        return {'missing_models': not paths, 'invalid_models': invalid, 'candidate_count': len(paths)}
    def distance(candidate):
        delta = candidate['delta']
        return (len(delta['removed_objects']), len(delta['modified_objects']) + len(delta['added_objects']), str(candidate['path']))
    before = min(candidates, key=distance)
    after_candidates = [candidate for candidate in candidates if candidate is not before] or candidates
    def after_rank(candidate):
        delta = candidate['delta']
        attributes = [row for row in delta['added_objects'] if row['kind'] in {'Column', 'EntityAttribute', 'DataItem'}]
        return (not attributes, *distance(candidate))
    after = min(after_candidates, key=after_rank)
    difference = model_delta(before['rows'], after['rows'])
    before_tree, after_tree = modeltool.read(before['path']), modeltool.read(after['path'])
    previous_members = {row['object_id'] for row in member_scopes(before_tree)}
    return {'discovery': {'candidate_count': len(paths), 'valid_count': len(candidates),
                         'policy': 'recursive native-file discovery; content/identity relation to release; closest additive candidate, no basename requirement',
                         'checked_models': 2, 'invalid_models': invalid},
            'before': {'path': str(before['path']), 'check': modeltool.check(before_tree),
                       'generation_metadata': generation_metadata(before_tree),
                       'release_comparison': before['delta']},
            'after': {'path': str(after['path']), 'check': modeltool.check(after_tree),
                      'generation_metadata': generation_metadata(after_tree)},
            'added_members': [row for row in member_scopes(after_tree) if row['object_id'] not in previous_members],
            'identity_comparison': {key: difference[key] for key in ('previous_count', 'current_count', 'retained_count')},
            'changes': difference}
