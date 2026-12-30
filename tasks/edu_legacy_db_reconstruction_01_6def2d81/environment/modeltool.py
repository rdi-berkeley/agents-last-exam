import argparse
from copy import deepcopy
from collections import Counter
import json
from pathlib import Path
import re
from uuid import UUID

from lxml import etree


NS = {'a': 'attribute', 'c': 'collection', 'o': 'object'}


def identity_key(value):
    try:
        return str(UUID(value))
    except ValueError:
        return value.lower()


def read(path):
    parser = etree.XMLParser(resolve_entities=False, no_network=True, remove_blank_text=False)
    return etree.parse(str(path), parser)


def attr(node, name, default=''):
    return node.findtext('a:' + name, default=default, namespaces=NS)


def definitions(tree, kind):
    return tree.xpath('//o:' + kind + '[@Id]', namespaces=NS)


def identifiers(tree):
    return {node.get('Id'): node for node in tree.iter() if node.get('Id')}


def referenced(node, collection, objects):
    return [objects[child.get('Ref')] for child in node.xpath('c:' + collection + '/*[@Ref]', namespaces=NS)
            if child.get('Ref') in objects]


def effective_code(node, objects):
    code = attr(node, 'Code')
    if not code:
        items = referenced(node, 'DataItem', objects)
        if items:
            code = attr(items[0], 'Code')
    return code


def inventory(tree):
    objects = identifiers(tree)
    rows = []
    for local, node in objects.items():
        kind = etree.QName(node).localname
        if kind.endswith('Symbol') or kind in ('RootObject', 'TargetModel'):
            continue
        fields = {etree.QName(child).localname: child.text or '' for child in node
                  if isinstance(child.tag, str) and child.tag.startswith('{attribute}')
                  and etree.QName(child).localname not in ('History', 'PackageOptionsText', 'ExtendedAttributesText')}
        links = {}
        for child in node:
            if isinstance(child.tag, str) and child.tag.startswith('{collection}'):
                targets = [objects[entry.get('Ref')] for entry in child if entry.get('Ref') in objects]
                if targets:
                    links[etree.QName(child).localname] = [
                        {'kind': etree.QName(target).localname, 'code': attr(target, 'Code'),
                         'object_id': attr(target, 'ObjectID')} for target in targets]
        rows.append({'local_id': local, 'kind': kind, 'attributes': fields, 'links': links})
    return rows


def check(tree):
    objects = identifiers(tree)
    errors = []
    if tree.getroot().tag != 'Model' or len(definitions(tree, 'RootObject')) != 1 or len(definitions(tree, 'Model')) != 1:
        errors.append('not a native CDM/PDM model document')
    all_nodes = [node for node in tree.iter() if node.get('Id')]
    if len(objects) != len(all_nodes):
        errors.append('duplicate file-local XML identifier')
    persistent = [identity_key(attr(node, 'ObjectID')) for node in all_nodes if attr(node, 'ObjectID')]
    for identity in persistent:
        try:
            UUID(identity)
        except ValueError:
            errors.append('invalid persistent native GUID: ' + identity)
    for model in definitions(tree, 'Model'):
        if not attr(model, 'ObjectID'):
            errors.append('native model lacks persistent ObjectID')
    if len(persistent) != len(set(persistent)):
        errors.append('duplicate persistent ObjectID')
    for node in tree.iter():
        if node.get('Ref') and node.get('Ref') not in objects:
            errors.append('unresolved local reference: ' + node.get('Ref'))
        if isinstance(node.tag, str) and node.tag.startswith('{collection}'):
            codes = [effective_code(child, objects).lower() for child in node
                     if child.get('Id') and effective_code(child, objects)]
            if len(codes) != len(set(codes)):
                errors.append('duplicate code within ' + etree.QName(node).localname)
    for kind in ('Entity', 'Table', 'Column', 'EntityAttribute', 'Relationship', 'Reference'):
        for node in definitions(tree, kind):
            if not effective_code(node, objects) or not attr(node, 'ObjectID'):
                errors.append(f'{kind} lacks Code or persistent ObjectID: {node.get("Id")}')
    for table in definitions(tree, 'Table'):
        if not table.findall('c:Columns/o:Column', NS):
            errors.append('empty table: ' + attr(table, 'Code'))
        primary = referenced(table, 'PrimaryKey', objects)
        if not primary:
            errors.append('table without primary key: ' + attr(table, 'Code'))
        for key in primary:
            for column in referenced(key, 'Key.Columns', objects):
                if attr(column, 'Column.Mandatory') != '1':
                    errors.append('nullable primary key: ' + attr(table, 'Code') + '.' + attr(column, 'Code'))
    return {'tool': 'open-xml-modeltool', 'errors': errors, 'error_count': len(errors),
            'objects': dict(Counter(etree.QName(node).localname for node in all_nodes)),
            'scope': 'native XML identity, local references, scoped codes, mandatory primary keys; business semantics require separate review'}


def merge(baseline, design, continuation=None):
    old = {identity_key(attr(node, 'ObjectID')): node for node in baseline.iter() if attr(node, 'ObjectID')}
    continuation = {identity_key(target): identity_key(source) for target, source in (continuation or {}).items()}
    used = set()
    changes = []

    def update(node):
        if not isinstance(node.tag, str):
            return deepcopy(node)
        identity = attr(node, 'ObjectID')
        key = identity_key(identity) if identity else ''
        previous_identity = key if key in old else continuation.get(key)
        previous = old.get(previous_identity)
        if previous is not None:
            if previous.tag != node.tag:
                raise ValueError('Continuation changes native object kind: ' + identity)
            used.add(previous_identity)
        result = deepcopy(previous) if previous is not None else etree.Element(node.tag, nsmap=node.nsmap)
        for child in list(result):
            result.remove(child)
        result.attrib.clear()
        result.attrib.update(node.attrib)
        result.text, result.tail = node.text, node.tail
        for child in node:
            result.append(update(child))
        if identity:
            changes.append({'object_id': identity, 'code': attr(node, 'Code'),
                'kind': etree.QName(node).localname, 'action': 'updated_or_preserved' if previous is not None else 'added',
                'source_object_id': previous_identity,
                'before_local_id': previous.get('Id') if previous is not None else None, 'after_local_id': node.get('Id')})
        return result

    merged = deepcopy(design)
    merged._setroot(update(design.getroot()))
    preceding = []
    sibling = design.getroot().getprevious()
    while sibling is not None:
        preceding.append(sibling)
        sibling = sibling.getprevious()
    for sibling in reversed(preceding):
        merged.getroot().addprevious(deepcopy(sibling))
    removed = [{'object_id': identity, 'code': attr(node, 'Code'), 'kind': etree.QName(node).localname}
               for identity, node in old.items() if identity not in used]
    return merged, {'mechanism': 'persistent-ObjectID or explicit continuation matched XML object update; design controls relationships and local IDs',
                    'objects': changes, 'not_carried_by_identity': removed,
                    'continuation_note': 'Use semantic lineage mappings for objects deliberately replaced or split.'}


def additive_delta(baseline, current):
    old_tables = {attr(table, 'Code'): table for table in definitions(baseline, 'Table')}
    statements = []
    changes = []
    for table in definitions(current, 'Table'):
        code = attr(table, 'Code')
        if code not in old_tables:
            raise ValueError('Column-only maintenance cannot add a table')
        previous = {attr(column, 'Code'): column for column in old_tables[code].findall('c:Columns/o:Column', NS)}
        for column in table.findall('c:Columns/o:Column', NS):
            name = attr(column, 'Code')
            if name not in previous:
                if attr(column, 'Column.Mandatory') == '1':
                    raise ValueError('Column-only maintenance requires nullable additions')
                statements.append('ALTER TABLE ' + quote(code) + ' ADD COLUMN ' + quote(name) + ' ' + attr(column, 'DataType') + ' NULL;')
                changes.append({'table': code, 'column': name, 'type': attr(column, 'DataType'), 'nullable': True,
                                'object_id': attr(column, 'ObjectID')})
    return '\n'.join(statements) + '\n', changes


def quote(identifier):
    return '`' + identifier.replace('`', '``') + '`'


def generate(tree):
    objects = identifiers(tree)
    output = ['SET NAMES utf8mb4;', "SET time_zone = '+08:00';"]
    for table in definitions(tree, 'Table'):
        code = attr(table, 'Code')
        parts = []
        columns = table.findall('c:Columns/o:Column', NS)
        for column in columns:
            dtype = attr(column, 'DataType')
            if not dtype:
                raise ValueError('Column has no physical data type: ' + attr(column, 'Code'))
            line = quote(attr(column, 'Code')) + ' ' + dtype
            if attr(column, 'Column.Mandatory') == '1':
                line += ' NOT NULL'
            if attr(column, 'Identity') == '1':
                line += ' AUTO_INCREMENT'
            default = attr(column, 'DefaultValue')
            if default:
                line += ' DEFAULT ' + default
            parts.append(line)
            expression = attr(column, 'ServerCheckExpression')
            if expression:
                parts.append('CHECK (' + expression + ')')
        primary = referenced(table, 'PrimaryKey', objects)
        for key in table.findall('c:Keys/o:Key', NS):
            names = ','.join(quote(attr(column, 'Code')) for column in referenced(key, 'Key.Columns', objects))
            if key in primary:
                parts.append('PRIMARY KEY (' + names + ')')
            else:
                parts.append('UNIQUE KEY ' + quote(attr(key, 'ConstraintName') or attr(key, 'Code')) + ' (' + names + ')')
        for index in table.findall('c:Indexes/o:Index', NS):
            names = []
            for index_column in index.findall('c:IndexColumns/o:IndexColumn', NS):
                names.extend(quote(attr(column, 'Code')) for column in referenced(index_column, 'Column', objects))
            if names:
                parts.append(('UNIQUE ' if attr(index, 'Unique') == '1' else '') +
                             'INDEX ' + quote(attr(index, 'Code')) + ' (' + ','.join(names) + ')')
        expression = attr(table, 'ServerCheckExpression')
        if expression:
            parts.append('CHECK (' + expression + ')')
        output.append('CREATE TABLE ' + quote(code) + ' (\n  ' + ',\n  '.join(parts) +
                      '\n) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;')
    for relation in definitions(tree, 'Reference'):
        parents = referenced(relation, 'ParentTable', objects)
        children = referenced(relation, 'ChildTable', objects)
        if not parents or not children:
            raise ValueError('Missing physical reference endpoint: ' + attr(relation, 'Code'))
        source_columns, target_columns = [], []
        for join in relation.findall('c:Joins/o:ReferenceJoin', NS):
            target_columns.extend(quote(attr(column, 'Code')) for column in referenced(join, 'Object1', objects))
            source_columns.extend(quote(attr(column, 'Code')) for column in referenced(join, 'Object2', objects))
        output.append('ALTER TABLE ' + quote(attr(children[0], 'Code')) + ' ADD CONSTRAINT ' +
                      quote(attr(relation, 'Code')) + ' FOREIGN KEY (' + ','.join(source_columns) +
                      ') REFERENCES ' + quote(attr(parents[0], 'Code')) + ' (' + ','.join(target_columns) + ');')
    for view in definitions(tree, 'View'):
        output.append('CREATE OR REPLACE VIEW ' + quote(attr(view, 'Code')) + ' AS ' +
                      attr(view, 'View.SQLQuery').rstrip(';') + ';')
    for kind in ('Procedure', 'StoredProcedure', 'Trigger'):
        for node in definitions(tree, kind):
            body = attr(node, 'Text') or attr(node, 'Definition')
            if body:
                output.extend(['DELIMITER ;;', body.rstrip(';\r\n') + ';;', 'DELIMITER ;'])
    return '\n\n'.join(output) + '\n'


def main():
    parser = argparse.ArgumentParser(description='Open native CDM/PDM XML, inventory/check/save, and generate MySQL PDM DDL.')
    parser.add_argument('command', choices=('check', 'inventory', 'generate', 'save', 'merge', 'delta'))
    parser.add_argument('model', type=Path)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--baseline', type=Path)
    parser.add_argument('--report', type=Path)
    args = parser.parse_args()
    tree = read(args.model)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    if args.command in ('merge', 'delta'):
        if args.baseline is None:
            parser.error('--baseline is required for merge/delta')
        if args.command == 'merge':
            tree, report = merge(read(args.baseline), tree)
            tree.write(str(args.output), encoding='UTF-8', xml_declaration=True, pretty_print=True)
        else:
            sql, report = additive_delta(read(args.baseline), tree)
            args.output.write_text(sql)
        if args.report:
            args.report.write_text(json.dumps(report, indent=2) + '\n')
    elif args.command == 'save':
        tree.write(str(args.output), encoding='UTF-8', xml_declaration=True, pretty_print=True)
    elif args.command == 'generate':
        args.output.write_text(generate(tree), encoding='utf-8')
    else:
        value = check(tree) if args.command == 'check' else inventory(tree)
        args.output.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


if __name__ == '__main__':
    main()
