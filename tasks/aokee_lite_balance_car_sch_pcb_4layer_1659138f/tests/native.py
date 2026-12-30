import base64
import binascii
from collections import Counter, defaultdict
import gzip
import json
import math
from pathlib import Path
import re
import sqlite3
import zipfile

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from PIL import Image, ImageDraw
from geometry import width_check
from paste import native_paste
from oscillators import parameter_evidence


class NativeFormatError(ValueError):
    pass


def records(document, kind):
    return [(header, value) for header, value in document['records'].values()
            if header['type'] == kind and isinstance(value, dict)]


def layer_number(header, value):
    """Layer number of a LAYER record: its ``layerId`` or, when the body omits it, the record identity ``["LAYER", n]``."""
    if 'layerId' in value:
        return value['layerId']
    try:
        identity = json.loads(header.get('id'))
    except (TypeError, ValueError):
        return None
    if isinstance(identity, list) and len(identity) == 2 and identity[0] == 'LAYER' and type(identity[1]) is int:
        return identity[1]
    return None


def attributes(document):
    result = defaultdict(dict)
    for header, value in records(document, 'ATTR'):
        result[str(value.get('parentId', ''))][value['key']] = value.get('value')
    return result


def pin_attribute(values, name):
    aliases = {'Pin Number': ('Pin Number', 'NUMBER'), 'Pin Name': ('Pin Name', 'NAME')}
    return next((values[key] for key in aliases.get(name, (name,))
                 if values.get(key) not in (None, '')), None)


def merge_log(text, documents):
    current = None
    decoder = json.JSONDecoder()
    count = 0
    for line_number, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            continue
        if '||' not in line:
            raise NativeFormatError(f'Invalid native record at line {line_number}')
        outer, inner = line.split('||', 1)
        header = json.loads(outer)
        if not isinstance(header, dict) or not isinstance(header.get('type'), str):
            raise NativeFormatError('Invalid native record header')
        inner = inner.strip()
        if inner in ('', '|', '""', '""|'):
            value = None
        else:
            value, end = decoder.raw_decode(inner)
            if inner[end:].strip() not in ('', '|'):
                raise NativeFormatError('Invalid native record suffix')
        kind = header['type']
        if kind in ('DOCHEAD', 'DOCTYPE'):
            if not isinstance(value, dict) or not value.get('uuid') or not value.get('docType'):
                raise NativeFormatError('Invalid design document header')
            current = str(value['uuid'])
            document = documents.setdefault(current, {'head': value, 'records': {}})
            document['head'] = value
        elif kind == 'EDIT_HEAD':
            current = None
        elif current is not None:
            identity = (kind, str(header.get('id', kind)))
            client = str(header.get('client', documents[current]['head'].get('client', '')))
            rank = (header.get('ticket', 0), client)
            previous = documents[current]['records'].get(identity)
            if previous is None or rank[0] > previous[0].get('ticket', 0) or (
                    rank[0] == previous[0].get('ticket', 0) and client <= previous[0].get('client', '')):
                documents[current]['records'][identity] = [{**header, 'client': client}, value]
            count += 1
        else:
            raise NativeFormatError('Design record without a document header')
    return count


def sqlite_documents(path):
    documents = {}
    connection = sqlite3.connect(f'{path.resolve().as_uri()}?mode=ro', uri=True)
    try:
        if connection.execute('PRAGMA quick_check').fetchone()[0] != 'ok':
            raise NativeFormatError('Native database failed integrity check')
        tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if not {'projects', 'branches', 'history_data'} <= tables:
            raise NativeFormatError('Missing native design history tables')
        required_columns = {
            'projects': {'name', 'branch_uuid'},
            'branches': {'uuid', 'history_uuid'},
            'history_data': {'id', 'uuid', 'history_uuid', 'datastr'},
        }
        required_columns.update({table: {'uuid', 'parent', 'snapshot', 'key'} for table in tables
                                 if re.fullmatch(r'project_history_[a-zA-Z0-9_]+', table)})
        for table, required in sorted(required_columns.items()):
            columns = {row[1].casefold() for row in connection.execute(f'PRAGMA table_xinfo("{table}")')}
            if not required <= columns:
                raise NativeFormatError(f'Missing native database columns in {table}: {sorted(required - columns)}')
        projects = connection.execute('SELECT name,branch_uuid FROM projects').fetchall()
        if not projects:
            raise NativeFormatError('No native project')
        for name, branch in projects:
            if not isinstance(branch, str) or not re.fullmatch(r'[a-zA-Z0-9_]+', branch):
                raise NativeFormatError('Invalid active branch')
            table = f'project_history_{branch}'
            if table not in tables:
                raise NativeFormatError('Missing active branch history')
            head = connection.execute('SELECT history_uuid FROM branches WHERE uuid=?', (branch,)).fetchone()
            if not head or not head[0]:
                raise NativeFormatError('Missing active design head')
            history = {}
            for history_table in sorted(tables):
                if re.fullmatch(r'project_history_[a-zA-Z0-9_]+', history_table):
                    history.update({row[0]: row for row in connection.execute(f'SELECT uuid,parent,snapshot,key FROM "{history_table}"')})
            chain = []
            visited = set()
            identifier = head[0]
            while identifier:
                if identifier in visited or identifier not in history:
                    raise NativeFormatError('Broken or cyclic native design history')
                visited.add(identifier)
                row = history[identifier]
                chain.append(row)
                if row[2]:
                    break
                identifier = row[1]
            for identifier, parent, snapshot, key in reversed(chain):
                payload_id = snapshot or identifier
                parts = connection.execute('SELECT uuid,dataStr FROM history_data WHERE history_uuid=? ORDER BY id', (payload_id,)).fetchall()
                if not parts:
                    parts = connection.execute('SELECT uuid,dataStr FROM history_data WHERE uuid=?', (payload_id,)).fetchall()
                if not parts:
                    raise NativeFormatError('Missing active design payload')
                for part_id, payload in parts:
                    nonce = payload_id.split('-')[0]
                    if not isinstance(key, str) or not re.fullmatch(r'[0-9a-fA-F]{32}', key) or not re.fullmatch(r'[0-9a-fA-F]{32}', nonce):
                        raise NativeFormatError('Invalid native history encoding key or nonce')
                    plaintext = AESGCM(bytes.fromhex(key)).decrypt(bytes.fromhex(nonce), base64.b64decode(payload, validate=True), None)
                    merge_log(gzip.decompress(plaintext).decode('utf-8-sig'), documents)
    except sqlite3.DatabaseError as error:
        code = getattr(error, 'sqlite_errorcode', None)
        if (type(error) is not sqlite3.DatabaseError or not isinstance(code, int)
                or code & 0xff not in (sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_NOTADB)):
            raise
        raise NativeFormatError(f'Unreadable native database: {error}') from error
    finally:
        connection.close()
    return documents


def text_documents(path):
    documents = {}
    suffixes = ('.epru', '.esch', '.esch2', '.esch3', '.epcb', '.epcb2', '.epcb3', '.esym', '.esym2', '.efoo', '.efoo2', '.edev', '.edev2', '.ecfg', '.epan2', '.eschlib', '.epcblib')
    indexes = ('.eprj3', 'project.json', 'project2.json')
    if path.is_dir():
        entries = [(str(item.relative_to(path)), item) for item in sorted(path.rglob('*')) if item.is_file()]
        archive = None
    else:
        archive = zipfile.ZipFile(path)
        entries = [(item.filename, item) for item in sorted(archive.infolist(), key=lambda item: item.filename) if not item.is_dir()]
    try:
        if not any(name.lower().endswith(indexes) for name, entry in entries):
            raise NativeFormatError('Missing native project index')
        for name, entry in entries:
            if not name.lower().endswith((*suffixes, *indexes)):
                continue
            data = archive.read(entry) if archive else entry.read_bytes()
            text = data.decode('utf-8-sig')
            if name.lower().endswith(indexes):
                if not isinstance(json.loads(text), dict):
                    raise NativeFormatError('Invalid native project index')
                continue
            if not text.strip():
                raise NativeFormatError(f'Empty native document: {name}')
            merge_log(text, documents)
    finally:
        if archive:
            archive.close()
    return documents


def load_documents(path):
    path = Path(path)
    documents = sqlite_documents(path) if path.suffix.lower() == '.eprj2' else text_documents(path.parent if path.is_file() and path.suffix.lower() == '.eprj3' else path)
    return {identifier: document for identifier, document in documents.items()
            if not any(value.get('isDelete') for header, value in records(document, 'DELETE_DOC'))}


def placed_components(document, documents):
    attrs = attributes(document)
    result = []
    for header, value in records(document, 'COMPONENT'):
        identifier = str(header['id'])
        combined = {**value.get('attrs', {}), **attrs[identifier]}
        device = documents.get(str(combined.get('Device', '')), {})
        device_meta = records(device, 'META') if device else []
        inherited = device_meta[0][1].get('attributes', {}) if device_meta else {}
        result.append({'id': identifier, **value, 'attributes': {**inherited, **combined}})
    return result


def dependencies(documents):
    missing = []
    for identifier, document in documents.items():
        if document['head']['docType'] not in ('PCB', 'SCH_PAGE', 'DEVICE'):
            continue
        attrs = [component['attributes'] for component in placed_components(document, documents)]
        attrs += [value.get('attributes', {}) for header, value in records(document, 'META')]
        for values in attrs:
            for key, expected in (('Symbol', 'SYMBOL'), ('Footprint', 'FOOTPRINT'), ('Device', 'DEVICE')):
                dependency = values.get(key)
                if not dependency:
                    continue
                target = documents.get(str(dependency))
                if target is None or target['head']['docType'] != expected:
                    missing.append(f'{identifier}: {key} {dependency} absent or wrong type')
                elif expected != 'DEVICE' and not any(header['type'] not in ('META', 'ATTR', 'CANVAS') and value
                                                     for header, value in target['records'].values()):
                    missing.append(f'{identifier}: {key} {dependency} has no primitives')
    return sorted(set(missing))


def transform(horizontal, vertical, component, pcb=False):
    angle = math.radians(component.get('angle' if pcb else 'rotation', 0) or 0) * (1 if pcb else -1)
    rotated_x = horizontal * math.cos(angle) - vertical * math.sin(angle)
    rotated_y = horizontal * math.sin(angle) + vertical * math.cos(angle)
    if not pcb and component.get('isMirror'):
        rotated_x = -rotated_x
    return round(component['x'] + rotated_x, 5), round(component['y'] + rotated_y, 5)


def pcb_facts(document, documents):
    components = placed_components(document, documents)
    by_id = {component['id']: component for component in components}
    pads = {}
    nets = defaultdict(set)
    for header, value in records(document, 'PAD_NET'):
        identity = json.loads(header['id'])
        if not isinstance(identity, list) or len(identity) < 4:
            raise NativeFormatError('Invalid native pad identity')
        component = by_id.get(str(identity[1]))
        if component is None:
            raise NativeFormatError('Native pad refers to missing component')
        designator = component['attributes'].get('Designator')
        if not designator:
            continue
        pin = f'{designator}.{identity[2]}'
        net = value.get('padNet')
        footprint = documents.get(str(component['attributes'].get('Footprint')))
        if footprint:
            source = next((pad for pad_header, pad in records(footprint, 'PAD') if str(pad_header['id']) == str(identity[3])), None)
            if source:
                pin = f"{designator}.{source.get('num') or '999'}"
                position = transform(source['centerX'], source['centerY'], component, pcb=True)
                pads.setdefault(pin, []).append({'net': net, 'x_mm': position[0] * 0.0254, 'y_mm': position[1] * 0.0254})
                if net and source.get('num'):
                    nets[str(net)].add(pin)
    for header, value in records(document, 'PAD'):
        if value.get('netName') and value.get('num'):
            nets[value['netName']].add(f"{value.get('parentId', 'PAD')}.{value['num']}")
    copper_layers = {layer_number(header, value) for header, value in records(document, 'LAYER')
                     if value.get('use') and value.get('layerType') in ('TOP', 'BOTTOM', 'SIGNAL', 'PLANE')} - {None}
    conductors = [(header, value) for kind in ('LINE', 'ARC') for header, value in records(document, kind)
                  if value.get('netName') and value.get('layerId') in copper_layers]
    routing = [value for header, value in conductors]
    widths = {}
    for header, value in conductors:
        if type(value.get('width')) not in (int, float) or not math.isfinite(value['width']):
            raise NativeFormatError(f"Invalid native conductor width: {header['id']}")
        width = value['width'] * 0.0254
        summary = widths.setdefault(value['netName'], {'count': 0, 'minimum_mm': width, 'maximum_mm': width,
                                                      'minimum_id': header['id'], 'maximum_id': header['id']})
        summary['count'] += 1
        if width < summary['minimum_mm'] or not math.isfinite(width):
            summary.update(minimum_mm=width, minimum_id=header['id'])
        if width > summary['maximum_mm'] or not math.isfinite(width):
            summary.update(maximum_mm=width, maximum_id=header['id'])
    pours = [value for header, value in records(document, 'POUR')]
    return {'nets': {name: sorted(pins) for name, pins in nets.items()}, 'pads': pads,
            'top_paste_definitions': native_paste(document, documents, components),
            'routing': {'track_count': len(routing), 'via_count': len(records(document, 'VIA')),
                        'copper_layers': sorted(copper_layers), 'widths_by_net': widths,
                        'tracks_per_layer': dict(Counter(value['layerId'] for value in routing)),
                        'track_length_mm': sum(math.hypot(value['endX'] - value['startX'], value['endY'] - value['startY']) * 0.0254 for value in routing),
                        'pours': [{'net': value.get('netName'), 'layer': value.get('layerId')} for value in pours],
                        'filled_pour_records': len(records(document, 'POURED'))},
            'components': [{'designator': component['attributes'].get('Designator'), 'x_mm': component['x'] * 0.0254,
                            'y_mm': component['y'] * 0.0254, 'layer': component.get('layerId'),
                            'footprint': component['attributes'].get('Footprint')} for component in components]}


def schematic_facts(documents):
    parents = {}
    pins = defaultdict(list)
    labels = defaultdict(list)
    component_summary = []
    pin_functions = {}

    def find(key):
        parents.setdefault(key, key)
        while parents[key] != key:
            parents[key] = parents[parents[key]]
            key = parents[key]
        return key

    def union(first, second):
        parents[find(first)] = find(second)

    for identifier, document in sorted(documents.items()):
        if document['head']['docType'] != 'SCH_PAGE':
            continue
        attrs = attributes(document)
        wires = {str(header['id']) for header, value in records(document, 'WIRE')}
        lines = [value for header, value in records(document, 'LINE') if str(value.get('lineGroup')) in wires]
        points = set()
        for line in lines:
            start = (identifier, round(line['startX'], 5), round(line['startY'], 5))
            end = (identifier, round(line['endX'], 5), round(line['endY'], 5))
            union(start, end)
            points.update((start, end))
            wire_attrs = attrs[str(line['lineGroup'])]
            label = wire_attrs.get('NET') or wire_attrs.get('Net') or wire_attrs.get('Name')
            if label:
                labels[str(label)].append(start)
        for component in placed_components(document, documents):
            values = component['attributes']
            symbol = documents.get(str(values.get('Symbol')))
            if symbol is None:
                continue
            symbol_attrs = attributes(symbol)
            netport = any(metadata.get('docType') == 19 for header, metadata in records(symbol, 'META'))
            designator = values.get('Designator')
            if designator:
                component_summary.append({'sheet': identifier, 'designator': designator, 'name': values.get('Name'),
                                          'value': values.get('Value'), 'device': values.get('Device'),
                                          **parameter_evidence(values, {'sheet': identifier, 'component_id': component['id'],
                                                                         'device_document': values.get('Device'),
                                                                         'precedence': 'device META attributes, then placed attributes'})})
            for header, value in records(symbol, 'PIN'):
                if value.get('partId') and component.get('partId') and value['partId'] != component['partId']:
                    continue
                position = transform(value['x'], value['y'], component)
                point = (identifier, *position)
                find(point)
                points.add(point)
                properties = symbol_attrs[str(header['id'])]
                number = pin_attribute(properties, 'Pin Number')
                if designator and number is not None:
                    pins[point].append(f'{designator}.{number}')
                    pin_functions[f'{designator}.{number}'] = {
                        'name': str(pin_attribute(properties, 'Pin Name') or ''),
                        'type': str(pin_attribute(properties, 'Pin Type') or ''),
                        'part': str(values.get('Manufacturer Part') or values.get('Name') or values.get('Value') or '')}
                label = values.get('Global Net Name') or (values.get('Name') if netport else None)
                if label:
                    label = values.get('Name') or label
                    labels[str(label)].append(point)
        for line in lines:
            start = (identifier, round(line['startX'], 5), round(line['startY'], 5))
            delta_x, delta_y = line['endX'] - line['startX'], line['endY'] - line['startY']
            length_squared = delta_x * delta_x + delta_y * delta_y
            if length_squared == 0:
                continue
            for point in points:
                offset_x, offset_y = point[1] - line['startX'], point[2] - line['startY']
                if abs(offset_x * delta_y - offset_y * delta_x) <= 1e-4 and -1e-4 <= offset_x * delta_x + offset_y * delta_y <= length_squared + 1e-4:
                    union(start, point)
    for locations in labels.values():
        for point in locations[1:]:
            union(locations[0], point)
    groups = defaultdict(set)
    for point, terminals in pins.items():
        groups[find(point)].update(terminals)
    group_labels = {find(locations[0]): label for label, locations in sorted(labels.items())}
    nets = {group_labels.get(key, f'unnamed-{index}'): sorted(terminals) for index, (key, terminals) in enumerate(sorted(groups.items()))}
    return {'nets': nets, 'components': component_summary, 'pin_functions': pin_functions}


def render_routes(document, board, destination):
    lines = [value for header, value in records(document, 'LINE') if value.get('netName') and value.get('layerId') is not None]
    points = [(value['startX'] * 0.0254, value['startY'] * 0.0254) for value in lines]
    points += [(value['endX'] * 0.0254, value['endY'] * 0.0254) for value in lines]
    points += [(value['x_mm'], value['y_mm']) for group in board['pads'].values() for value in group]
    if not points:
        return
    bounds = [(min(point[axis] for point in points), max(point[axis] for point in points)) for axis in (0, 1)]
    if not all(math.isfinite(bound) for pair in bounds for bound in pair):
        raise NativeFormatError('Non-finite native geometry')
    scale = min(800 / max(bounds[0][1] - bounds[0][0], 1), 700 / max(bounds[1][1] - bounds[1][0], 1))
    image = Image.new('RGB', (1800, 1600), 'white')
    draw = ImageDraw.Draw(image)
    layers = sorted({value['layerId'] for value in lines} | {1, 2})[:4]
    for index, layer in enumerate(layers):
        origin = (index % 2 * 900 + 40, index // 2 * 800 + 55)

        def point(horizontal, vertical):
            return origin[0] + (horizontal - bounds[0][0]) * scale, origin[1] + (bounds[1][1] - vertical) * scale

        draw.text((origin[0], origin[1] - 40), f'ACTIVE NATIVE STRAIGHT TRACKS layer {layer}; pads are points; arcs/pours omitted', fill='black')
        for value in lines:
            if value['layerId'] == layer:
                draw.line([point(value['startX'] * 0.0254, value['startY'] * 0.0254), point(value['endX'] * 0.0254, value['endY'] * 0.0254)],
                          fill='black', width=max(1, round(value['width'] * 0.0254 * scale)))
        for value in [pad for group in board['pads'].values() for pad in group]:
            horizontal, vertical = point(value['x_mm'], value['y_mm'])
            draw.ellipse((horizontal - 2, vertical - 2, horizontal + 2, vertical + 2), fill='#0000aa')
        for component in board['components']:
            if component.get('designator'):
                draw.text(point(component['x_mm'], component['y_mm']), component['designator'], fill='#aa0000')
    image.save(destination)


def native_summary(path, evidence):
    result = {'file': Path(path).name, 'readable': False, 'previews': [], 'evidence_basis': 'Resolved active design records, not cached previews'}
    try:
        documents = load_documents(path)
        kinds = Counter(document['head']['docType'] for document in documents.values())
        result['document_types'] = dict(kinds)
        result['dependency_errors'] = dependencies(documents)
        boards = [document for identifier, document in sorted(documents.items()) if document['head']['docType'] == 'PCB']
        schematics = [document for document in documents.values() if document['head']['docType'] == 'SCH_PAGE']
        result['readable'] = bool(boards and schematics and not result['dependency_errors']
                                  and all(records(document, 'COMPONENT') for document in boards)
                                  and any(records(document, 'COMPONENT') for document in schematics))
        if not result['readable']:
            result['error'] = 'Missing schematic/PCB payload, placed design or electrical library dependency'
            return result
        result['schematic'] = schematic_facts(documents)
        result['boards'] = [pcb_facts(document, documents) for document in boards]
        for board in result['boards']:
            board['routing']['width_check'] = width_check(board['routing']['widths_by_net'], board['nets'],
                                                        result['schematic']['pin_functions'])
        destination = Path(evidence) / 'native-active-routing.png'
        render_routes(boards[0], result['boards'][0], destination)
        if destination.is_file():
            result['previews'].append({'document': boards[0]['head']['uuid'], 'image': str(destination),
                                       'basis': 'Rendered active native routing, not project_images cache; no filled-pour reconstruction'})
        result['active_primitives'] = dict(Counter(header['type'] for document in [*boards, *schematics]
                                                 for header, value in document['records'].values() if value))
    except (NativeFormatError, json.JSONDecodeError, UnicodeDecodeError, zipfile.BadZipFile, InvalidTag, binascii.Error, gzip.BadGzipFile, EOFError) as error:
        result['readable'] = False
        result['error'] = f'{type(error).__name__}: {error}'
    return result
