import collections
import hashlib
import json
import math
import zipfile
from pathlib import Path

from PIL import Image, ImageDraw


MIL = 0.0254
COPPER = {'LINE', 'ARC', 'VIA', 'POUR', 'POURED', 'FILL', 'TEARDROP'}
MECHANICAL = {'POLY', 'LINE', 'ARC', 'CIRCLE', 'REGION', 'PAD'}


class CandidateError(ValueError):
    pass


def signature(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def reject_constant(value):
    raise CandidateError(f'Non-finite native number: {value}')


def normalize(value):
    if isinstance(value, dict):
        return {key: normalize(item) for key, item in sorted(value.items())
                if key not in {'locked', 'zIndex', 'groupId', 'groupID', 'partitionId'}}
    if isinstance(value, (list, tuple)):
        return [normalize(item) for item in value]
    if isinstance(value, float):
        if not math.isfinite(value):
            raise CandidateError('Non-finite native geometry')
        return round(value, 4)
    return value


def close_values(first, second):
    if isinstance(first, (int, float)) and isinstance(second, (int, float)):
        return math.isclose(first, second, abs_tol=0.001 / MIL, rel_tol=0)
    if isinstance(first, dict) and isinstance(second, dict):
        return first.keys() == second.keys() and all(close_values(first[key], second[key]) for key in first)
    if isinstance(first, list) and isinstance(second, list):
        return len(first) == len(second) and all(close_values(left, right) for left, right in zip(first, second))
    return first == second


def load_project(path):
    documents = {}
    try:
        with zipfile.ZipFile(path) as archive:
            members = [name for name in archive.namelist() if name.endswith('.epru')]
            if not members or not any(name.endswith('project2.json') for name in archive.namelist()):
                raise CandidateError('Not a complete EasyEDA epro2 project archive')
            for name in members:
                current = None
                client = ''
                with archive.open(name) as stream:
                    for raw in stream:
                        line = raw.decode('utf-8-sig').strip()
                        if not line:
                            continue
                        if '||' not in line:
                            raise CandidateError('Invalid native log record')
                        outer, body = line.split('||', 1)
                        meta = json.loads(outer, parse_constant=reject_constant)
                        body = body[:-1] if body.endswith('|') else body
                        value = json.loads(body, parse_constant=reject_constant) if body else None
                        if not isinstance(meta, dict) or 'type' not in meta:
                            raise CandidateError('Native record has no type')
                        if meta['type'] in ('DOCHEAD', 'DOCTYPE'):
                            if not isinstance(value, dict) or not {'uuid', 'docType'} <= value.keys():
                                raise CandidateError('Invalid native document header')
                            current = documents.setdefault(value['uuid'], {'head': value, 'records': {}, 'versions': {}})
                            client = value.get('client', '')
                            continue
                        if current is None:
                            raise CandidateError('Native record before document header')
                        kind = meta['type']
                        identity = str(meta.get('id', kind))
                        version = (meta.get('ticket', 0), client)
                        key = (kind, identity)
                        previous = current['versions'].get(key)
                        if previous and (previous[0] > version[0] or (previous[0] == version[0] and previous[1] < client)):
                            continue
                        current['versions'][key] = version
                        if kind == 'DELETE_DOC':
                            current['deleted'] = True
                        if value in ('', None):
                            current['records'].pop(key, None)
                        else:
                            current['records'][key] = value
    except (zipfile.BadZipFile, UnicodeDecodeError, json.JSONDecodeError, EOFError) as error:
        raise CandidateError(f'Unreadable native project: {error}') from error
    documents = {key: value for key, value in documents.items() if not value.get('deleted')}
    if not any(doc['head']['docType'] == 'PCB' for doc in documents.values()):
        raise CandidateError('No PCB in editable project')
    return documents


def records(document, kind):
    return {identity: value for (record_type, identity), value in document['records'].items() if record_type == kind}


def components(document, project):
    attrs = collections.defaultdict(dict)
    for value in records(document, 'ATTR').values():
        if {'parentId', 'key', 'value'} <= value.keys():
            attrs[value['parentId']][value['key']] = value['value']
    result = {}
    for identity, value in records(document, 'COMPONENT').items():
        designator = attrs[identity].get('Designator', identity)
        footprint_id = attrs[identity].get('Footprint')
        footprint = project.get(footprint_id)
        result[designator] = {
            'id': identity, 'x_mm': value.get('x', 0) * MIL,
            'y_mm': value.get('y', 0) * MIL, 'angle': value.get('angle', 0),
            'layer': value.get('layerId'), 'footprint_id': footprint_id,
            'footprint_signature': signature(normalize(sorted(footprint['records'].items()))) if footprint else None,
            'name': value.get('attrs', {}).get('Name'), 'value': value.get('attrs', {}).get('Value'),
            'footprint_pads': [value for key, value in sorted(records(footprint, 'PAD').items())] if footprint else [],
        }
    return result


def pad_map(document, component_map):
    names = {value['id']: key for key, value in component_map.items()}
    result = {}
    for identity, value in records(document, 'PAD_NET').items():
        key = json.loads(identity)
        if len(key) < 4:
            raise CandidateError('Invalid pad-net key')
        if key[1] in names:
            result[f'{names[key[1]]}.{key[2]}'] = value.get('padNet', '')
    return result


def simplify(value, limit=2000):
    encoded = json.dumps(value, ensure_ascii=False, sort_keys=True)
    if len(encoded) <= limit:
        return value
    if isinstance(value, dict):
        result = {key: item for key, item in value.items() if key not in {'path', 'pourFill', 'poly', 'polygon', 'pinSwapInfo'}}
        result['geometry_sha256'] = signature(value)
        result['encoded_characters'] = len(encoded)
        return result
    return {'sha256': signature(value), 'encoded_characters': len(encoded)}


def board_label(document):
    title = records(document, 'META').get('META', {}).get('title', '')
    if 'arm' in title.lower():
        return 'Arm'
    if 'hand' in title.lower():
        return 'Hand'
    return title or document['head']['uuid']


def boards(project):
    return {board_label(doc): doc for doc in project.values() if doc['head']['docType'] == 'PCB'}

