import hashlib
import json
import math


class UnsupportedNative(ValueError):
    def __init__(self, reason, property='record', raw=None):
        super().__init__(reason)
        self.property = property
        self.raw = raw


def anomaly(board, identifier, error, document=None):
    encoded = json.dumps(error.raw, ensure_ascii=False, default=str)
    raw = error.raw if len(encoded) <= 1200 else {
        'prefix': encoded[:1200], 'characters': len(encoded),
        'sha256': hashlib.sha256(encoded.encode()).hexdigest()}
    return {'board': board, 'document': document, 'object': identifier,
            'property': error.property, 'raw_value': raw, 'reason': str(error),
            'status': 'omitted_uninterpreted_object'}


def require(condition, property, raw, reason):
    if not condition:
        raise UnsupportedNative(reason, property, raw)


def number(value, property):
    require(type(value) in (int, float) and abs(value) <= 1e12 and math.isfinite(value),
            property, value, 'Expected a finite native numeric value within the geometry reader range')


def mapping(value, property):
    require(isinstance(value, dict), property, value, 'Expected a native object')


def sequence(value, property):
    require(isinstance(value, list), property, value, 'Expected a native array')


def text(value, property):
    require(isinstance(value, str), property, value, 'Expected native text')


def boolean(value, property):
    require(type(value) is bool, property, value, 'Expected a native boolean')


def field(value, key, check, prefix=''):
    property = f'{prefix}.{key}' if prefix else key
    require(key in value, property, None, 'Required native property is absent; no default established')
    check(value[key], property)


def decode_record(data):
    def integer(token):
        require(len(token) < 100, 'integer_literal', token,
                'Integer literal exceeds the independent reader numeric range')
        return int(token)
    try:
        return json.loads(data, parse_int=integer)
    except (json.JSONDecodeError, UnicodeDecodeError, RecursionError) as error:
        raise UnsupportedNative(f'Uninterpretable JSON record: {error}', 'record_json',
                                data.decode('utf-8', errors='replace') if isinstance(data, bytes) else data) from error


def identifier_parts(identifier, minimum):
    text(identifier, 'id')
    try:
        parts = decode_record(identifier)
    except UnsupportedNative as error:
        raise UnsupportedNative('Uninterpretable structured native identifier', 'id', identifier) from error
    sequence(parts, 'id')
    require(len(parts) >= minimum and all(type(part) in (str, int) for part in parts),
            'id', identifier, 'Incomplete or unsupported structured native identifier')
    return parts


def contour(path, property):
    sequence(path, property)
    if not path:
        return
    if path[0] == 'R':
        require(len(path) >= 6, property, path, 'Incomplete rectangular contour')
        for value in path[1:6]:
            number(value, property)
        return
    if path[0] == 'CIRCLE':
        require(len(path) >= 4, property, path, 'Incomplete circular contour')
        for value in path[1:4]:
            number(value, property)
        return
    require(len(path) >= 2, property, path, 'Incomplete contour coordinate')
    number(path[0], property)
    number(path[1], property)
    index = 2
    while index < len(path):
        operation = path[index]
        if operation == 'L':
            index += 1
            if index == len(path):
                return
        elif operation in ('ARC', 'CARC'):
            require(index + 3 < len(path), property, path, 'Incomplete contour arc')
            for value in path[index + 1:index + 4]:
                number(value, property)
            require(abs(path[index + 1]) <= 360, property, path[index + 1], 'Unsupported multi-turn contour arc')
            index += 4
            continue
        require(index + 1 < len(path), property, path, 'Incomplete contour point')
        number(path[index], property)
        number(path[index + 1], property)
        index += 2


def path_value(path, property):
    sequence(path, property)
    if path and isinstance(path[0], list):
        for index, entry in enumerate(path):
            contour(entry, f'{property}[{index}]')
    else:
        contour(path, property)


def pad_description(value, property):
    mapping(value, property)
    field(value, 'padType', text, property)
    require(value['padType'] in ('POLYGON', 'ELLIPSE', 'RECT', 'ROUNDRECT', 'OVAL'),
            property + '.padType', value['padType'], 'Unknown pad shape; no official default established')
    if value['padType'] == 'POLYGON':
        field(value, 'path', path_value, property)
    else:
        field(value, 'width', number, property)
        field(value, 'height', number, property)
    if 'radius' in value:
        number(value['radius'], property + '.radius')


KNOWN_RECORDS = frozenset('''ACTIVE_LAYER ARC ATTR BLOB BOARD CANVAS CIRCLE COMPONENT
CONFIG D3_ATTRIBUTE DIMENSION DOCHEAD ELE_PLACEHOLDER ELLIPSE FILL FOOTPRINT HEAD
LAYER LAYER_PHYS LINE META META_MODIFY NET OBJ PAD PAD_NET PANELIZE PART PIN POLY
POUR POURED PREFERENCE PRIMITIVE RECT REGION RULE RULE_SELECTOR RULE_TEMPLATE SCH
SCH_PAGE SILK_OPTS STRING SYMBOL TABLE TEARDROP TEXT UNIVERSAL VIA WIRE'''.split())


def validate_record(kind, identifier, value, document_type):
    text(kind, 'type')
    require(kind in KNOWN_RECORDS, 'type', kind, 'Unknown native record type; no official default established')
    require(identifier is None or isinstance(identifier, str), 'id', identifier, 'Unsupported native object identifier')
    if kind in ('COMPONENT', 'PAD', 'VIA', 'POUR', 'POURED', 'PART', 'PIN', 'WIRE', 'LINE', 'ARC', 'POLY', 'FILL', 'REGION', 'TEARDROP'):
        text(identifier, 'id')
    mapping(value, 'record')
    for key in ('layerId', 'layerIdReplacements', 'netName', 'lineGroup', 'ruleName'):
        if key in value and value[key] is not None:
            if key == 'layerId':
                require(type(value[key]) is int, key, value[key], 'Expected integer layer identifier')
            elif key == 'layerIdReplacements':
                mapping(value[key], key)
                for replacement in value[key].values():
                    require(type(replacement) is int, key, value[key], 'Expected integer replacement layer')
            else:
                text(value[key], key)
    if kind == 'DOCHEAD':
        field(value, 'uuid', text)
        field(value, 'docType', text)
    elif kind == 'META':
        for key in ('title', 'board', 'schematic'):
            if key in value:
                text(value[key], key)
        if 'attributes' in value:
            mapping(value['attributes'], 'attributes')
            for key, item in value['attributes'].items():
                require(item is None or type(item) in (str, int, float, bool),
                        'attributes.' + key, item, 'Unsupported device attribute value')
    elif kind == 'ATTR':
        field(value, 'key', text)
        if value.get('parentId') is not None:
            text(value['parentId'], 'parentId')
        item = value.get('value')
        require(item is None or type(item) in (str, int, float, bool),
                'value', item, 'Unsupported attribute value')
    elif kind == 'LAYER':
        field(value, 'layerType', text)
        if 'use' in value:
            boolean(value['use'], 'use')
        if document_type == 'PCB':
            field(value, 'layerId', number)
    elif kind == 'LAYER_PHYS':
        identifier_parts(identifier, 2)
        if 'zIndex' in value:
            number(value['zIndex'], 'zIndex')
    elif kind == 'PAD_NET':
        identifier_parts(identifier, 4)
        if value.get('padNet') is not None:
            text(value['padNet'], 'padNet')
    elif kind == 'PART':
        if 'title' in value:
            text(value['title'], 'title')
    elif kind == 'COMPONENT':
        for key in ('x', 'y'):
            field(value, key, number)
        for key in ('angle', 'rotation'):
            if key in value:
                number(value[key], key)
        if value.get('partId') is not None:
            text(value['partId'], 'partId')
    elif kind == 'PIN':
        for key in ('x', 'y'):
            field(value, key, number)
        if value.get('partId') is not None:
            text(value['partId'], 'partId')
    elif kind == 'PAD':
        for key in ('centerX', 'centerY', 'layerId'):
            field(value, key, number)
        if document_type == 'FOOTPRINT':
            require('num' in value and type(value['num']) in (str, int), 'num', value.get('num'),
                    'Unsupported footprint pad number')
        field(value, 'defaultPad', pad_description)
        for key in ('padAngle',):
            if key in value:
                number(value[key], key)
        if value.get('hole') and value['layerId'] == 12:
            if 'plated' in value:
                boolean(value['plated'], 'plated')
            for key in ('padOffsetX', 'padOffsetY', 'relativeAngle'):
                if key in value:
                    number(value[key], key)
            hole = value['hole']
            mapping(hole, 'hole')
            field(hole, 'holeType', text, 'hole')
            require(hole['holeType'] in ('ROUND', 'SLOT', 'RECT'), 'hole.holeType', hole['holeType'],
                    'Unknown hole shape; no official default established')
            for key in ('width', 'height'):
                field(hole, key, number, 'hole')
        specials = value.get('specialPad') or []
        sequence(specials, 'specialPad')
        for special in specials:
            mapping(special, 'specialPad')
            for key in ('startLayer', 'endLayer'):
                field(special, key, number, 'specialPad')
            field(special, 'pad', pad_description, 'specialPad')
    elif kind in ('LINE', 'ARC') and document_type in ('PCB', 'FOOTPRINT', 'SCH_PAGE'):
        for key in ('startX', 'startY', 'endX', 'endY'):
            field(value, key, number)
        if kind == 'ARC':
            field(value, 'angle', number)
            require(abs(value['angle']) <= 360, 'angle', value['angle'], 'Unsupported multi-turn arc')
        if document_type in ('PCB', 'FOOTPRINT'):
            field(value, 'width', number)
    elif kind in ('POLY', 'FILL', 'TEARDROP', 'REGION') and document_type in ('PCB', 'FOOTPRINT'):
        field(value, 'path', path_value)
        if 'width' in value:
            number(value['width'], 'width')
        if kind == 'REGION':
            sequence(value.get('prohibitType', []), 'prohibitType')
            for restriction in value.get('prohibitType', []):
                text(restriction, 'prohibitType')
        if kind == 'POLY' and document_type in ('PCB', 'FOOTPRINT') and value.get('layerId') not in (11, 48):
            field(value, 'width', number)
    elif kind == 'VIA':
        for key in ('centerX', 'centerY', 'viaDiameter', 'holeDiameter'):
            field(value, key, number)
        sequence(value.get('unusedInnerLayers') or [], 'unusedInnerLayers')
        for layer in value.get('unusedInnerLayers') or []:
            number(layer, 'unusedInnerLayers')
    elif kind == 'POURED':
        identifier_parts(identifier, 2)
        field(value, 'pourFill', sequence)
        for fill in value['pourFill']:
            mapping(fill, 'pourFill')
            if 'fill' in fill:
                boolean(fill['fill'], 'pourFill.fill')
            field(fill, 'path', path_value, 'pourFill')
            if 'strokeWidth' in fill:
                number(fill['strokeWidth'], 'pourFill.strokeWidth')
    elif kind == 'POUR':
        field(value, 'layerId', number)
    elif kind == 'RULE':
        parts = identifier_parts(identifier, 2)
        if parts[1] == 'BLIND':
            context = value.get('ruleContext', {})
            mapping(context, 'ruleContext')
            blinds = context.get('blinds', {})
            mapping(blinds, 'ruleContext.blinds')
            entries = blinds.get('content', [])
            sequence(entries, 'ruleContext.blinds.content')
            for entry in entries:
                mapping(entry, 'ruleContext.blinds.content')
                field(entry, 'name', text)
                for key in ('staLayerId', 'endLayerId'):
                    field(entry, key, number)


def validated_rows(rows, board, anomalies, document_type, document=None):
    clean = []
    for kind, identifier, value in rows:
        try:
            validate_record(kind, identifier, value, document_type)
        except UnsupportedNative as error:
            anomalies.append(anomaly(board, identifier, error, document))
        else:
            clean.append((kind, identifier, value))
    return clean
