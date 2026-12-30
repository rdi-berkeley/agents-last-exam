import xml.etree.ElementTree as ET

from common import CandidateError, output_file, read_candidate_bytes


def read_project(root, specification):
    project = output_file(root, specification.get('native_project'), '.pvsm')
    try:
        tree = ET.ElementTree(ET.fromstring(read_candidate_bytes(project)))
    except (ET.ParseError, LookupError) as error:
        raise CandidateError(f'Unreadable project XML: {error}') from error
    manager = tree.getroot().find('.//ServerManagerState')
    if manager is None:
        raise CandidateError('No ParaView state')
    return project, tree, manager


def property_values(proxy, name, default=()):
    elements = proxy.findall(f"Property[@name='{name}']/Element")
    try:
        elements.sort(key=lambda element: int(element.get('index', '0')))
    except ValueError as error:
        raise CandidateError('Invalid project property index') from error
    return [element.get('value') for element in elements] if elements else list(default)


def property_references(proxy, name):
    return [element.get('value') for element in proxy.findall(f"Property[@name='{name}']/Proxy")]


def displayed_association(root, specification):
    from roles import ClassificationOrigins, dependency_path

    project, tree, manager = read_project(root, specification)
    mesh = output_file(root, specification.get('classified_mesh'))
    origins = ClassificationOrigins(root, specification)
    proxies = {proxy.get('id'): proxy for proxy in manager.findall('Proxy')}
    readers = set()
    file_readers = set()
    for identifier, proxy in proxies.items():
        if proxy.get('group') not in ('sources', 'filters'):
            continue
        for filename in property_values(proxy, 'FileName'):
            if not filename:
                continue
            path = dependency_path(filename, root, project)
            if origins.file_role(path):
                file_readers.add(identifier)
            if path == mesh:
                readers.add(identifier)
    def source_associations(identifier, association):
        pending = [(identifier, association)]
        visited = set()
        result = set()
        while pending:
            current, field = pending.pop()
            if (current, field) in visited or current not in proxies:
                continue
            visited.add((current, field))
            if current in file_readers:
                result.add((field, current in readers))
                continue
            proxy = proxies[current]
            kind = proxy.get('type', '').lower()
            arrays = 'CellDataArraytoprocess' if kind == 'celldatatopointdata' else 'PointDataArraytoprocess'
            processed = property_values(proxy, 'ProcessAllArrays', ['1']) != ['0'] or specification.get('facies_array', 'Facies') in property_values(proxy, arrays)
            if kind == 'celldatatopointdata' and field == 'POINTS' and processed:
                field = 'CELLS'
            elif kind == 'pointdatatocelldata' and field == 'CELLS' and processed:
                field = 'POINTS'
            pending.extend((element.get('value'), field) for element in proxy.findall('Property/Proxy')
                           if proxies.get(element.get('value')) is not None
                           and proxies[element.get('value')].get('group') in ('sources', 'filters'))
        return result
    layout_views = set()
    for item in manager.findall("ProxyCollection[@name='layouts']/Item"):
        if item.get('name') != specification.get('layout_name'):
            continue
        layout = proxies.get(item.get('id'))
        if layout is not None:
            layout_views.update(item.get('view') for item in layout.findall('Layout/Item'))
    selected = []
    associations = {'0': 'POINTS', '1': 'CELLS', 'POINTS': 'POINTS', 'CELLS': 'CELLS'}
    for view_id, view in proxies.items():
        if view.get('group') != 'views' or view.get('type') != 'RenderView':
            continue
        for representation_id in property_references(view, 'Representations'):
            representation = proxies.get(representation_id)
            if representation is None:
                continue
            try:
                visible = float(property_values(representation, 'Visibility', ['0'])[0]) > 0
                opaque = float(property_values(representation, 'Opacity', ['1'])[0]) > 0
            except (ValueError, TypeError) as error:
                raise CandidateError('Invalid representation properties') from error
            if not visible or not opaque or property_values(representation, 'Representation') == ['Outline']:
                continue
            colors = property_values(representation, 'ColorArrayName')
            if len(colors) not in (2, 5) or colors[-1] != specification.get('facies_array', 'Facies'):
                continue
            association = associations.get(colors[-2])
            if association is not None:
                selected.extend((view_id, source, direct) for source, direct in source_associations(representation_id, association))
    in_layout = [item for item in selected if item[0] in layout_views]
    candidates = in_layout or selected
    direct = {association for view_id, association, delivered in candidates if delivered}
    declared = direct or {association for view_id, association, delivered in candidates}
    if len(declared) != 1:
        raise CandidateError('Same-named point/cell facies fields need an unambiguous classified native display')
    return declared.pop()
