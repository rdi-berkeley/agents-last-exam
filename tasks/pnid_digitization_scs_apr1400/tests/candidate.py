import json
import math
import stat
from pathlib import Path

import score_pnid


PAGE = 'pseudo_SCS_APR1400'
LAYERS = ('symbols', 'classification', 'lines', 'text', 'connections')


class InvalidCandidate(ValueError):
    pass


def require(condition, message):
    if not condition:
        raise InvalidCandidate(message)


def object_value(value):
    require(isinstance(value, dict), 'Expected a JSON object')
    return value


def array_value(value):
    require(isinstance(value, list), 'Expected a JSON array')
    return value


def field(value, key):
    value = object_value(value)
    require(key in value, f'Missing field: {key}')
    return value[key]


def identifier(value):
    require(
        (type(value) is int and value >= 0)
        or (isinstance(value, str) and bool(value)),
        'Expected a nonnegative integer or nonempty string ID',
    )
    return str(value)


def number(value):
    require(type(value) in (int, float), 'Coordinate must be a JSON number')
    try:
        result = float(value)
    except OverflowError as error:
        raise InvalidCandidate('Numeric value exceeds finite coordinate range') from error
    require(math.isfinite(result), 'Nonfinite coordinate')
    return result


def coordinates(value, factor=1.0, box=False):
    array_value(value)
    require(len(value) == 4, 'Expected four coordinates')
    result = [number(number(component) * factor) for component in value]
    if box:
        require(result[2] > result[0] and result[3] > result[1], 'Degenerate bbox')
    return result


def no_duplicates(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result, f'Duplicate JSON key: {key}')
        result[key] = value
    return result


def invalid_constant(value):
    raise InvalidCandidate(f'Nonfinite JSON constant: {value}')


def read_layer(path):
    try:
        info = path.lstat()
    except FileNotFoundError:
        raise InvalidCandidate('Required file is missing') from None
    require(stat.S_ISREG(info.st_mode), 'Deliverable must be a regular file, not a link')
    try:
        with path.open(encoding='utf-8-sig') as handle:
            return json.load(handle, object_pairs_hook=no_duplicates, parse_constant=invalid_constant)
    except (json.JSONDecodeError, UnicodeError) as error:
        raise InvalidCandidate(f'Unreadable JSON: {error}') from error


def symbol_layer(data):
    symbols = []
    seen = set()
    for record in array_value(field(data, 'masks_info')):
        symbol_id = identifier(field(record, 'id'))
        require(symbol_id not in seen, 'Duplicate symbol ID')
        seen.add(symbol_id)
        symbols.append({
            'mask_id': symbol_id,
            'bbox': coordinates(field(record, 'bbox'), box=True),
            'cls': None,
            'act': None,
        })
    return symbols


def class_layer(data, symbols):
    records = array_value(field(data, 'symbols')) + array_value(data.get('discarded_symbols', []))
    assignments = {}
    for record in records:
        object_value(record)
        symbol_id = identifier(record['mask_id'] if 'mask_id' in record else field(record, 'id'))
        require(symbol_id not in assignments, 'Duplicate classification ID')
        category, actuator = record.get('category'), record.get('actuator')
        require(category is None or isinstance(category, str), 'category must be string or null')
        require(actuator is None or isinstance(actuator, str), 'actuator must be string or null')
        assignments[symbol_id] = score_pnid.parse_label(category, actuator)
    for symbol in symbols:
        symbol['cls'], symbol['act'] = assignments.get(symbol['mask_id'], (None, None))


def coordinate_factor(data, width):
    object_value(data)
    if data.get('resized_shape') is not None:
        shape = array_value(data['resized_shape'])
        require(len(shape) == 2 and all(number(item) > 0 for item in shape), 'Invalid resized_shape')
        result = width / number(shape[1])
    elif data.get('target_width') is not None:
        target = number(data['target_width'])
        require(target > 0, 'Invalid target_width')
        result = width / target
    elif data.get('scale') is not None:
        scale = number(data['scale'])
        require(scale > 0, 'Invalid scale')
        result = 1.0 / scale
    else:
        result = 1.0
    return number(result)


def line_layer(data, factor, width, height):
    lines = {
        kind: [coordinates(segment, factor) for segment in array_value(field(data, kind))]
        for kind in ('solid', 'dashed')
    }
    for kind, segments in lines.items():
        for segment_index, segment in enumerate(segments):
            for axis, limit in enumerate((width, height, width, height)):
                require(-1e-6 <= segment[axis] <= limit + 1e-6,
                        f'{kind} segment {segment_index} extends outside the source page')
                segment[axis] = min(limit, max(0.0, segment[axis]))
    return lines


def text_layer(data, factor):
    records = data if isinstance(data, list) else field(data, 'detections')
    texts = []
    for record in array_value(records):
        text = field(record, 'text')
        require(isinstance(text, str), 'Transcription must be a string')
        direction = record.get('rot')
        require(direction is None or type(direction) in (str, int, float), 'Invalid rotation type')
        if type(direction) in (int, float):
            require(number(direction) in (0, 180), 'Invalid numeric rotation')
            direction = str(int(direction))
        rotation = score_pnid.norm_rot(direction)
        require(rotation in ('0', 'cw', 'ccw', '180'), 'Invalid rotation value')
        texts.append({
            'bbox': coordinates(field(record, 'bbox'), factor, box=True),
            'text': text,
            'rot': rotation,
        })
    return texts


def graph_layer(data, symbols):
    symbol_indices = {symbol['mask_id']: index for index, symbol in enumerate(symbols)}
    node_indices = {}
    unknown_indices = {}

    def unknown(key):
        if key not in unknown_indices:
            unknown_indices[key] = -len(unknown_indices) - 1
        return unknown_indices[key]

    for record in array_value(field(data, 'nodes')):
        node_id = identifier(field(record, 'id'))
        require(node_id not in node_indices, 'Duplicate graph node ID')
        symbol_id = identifier(record['mask_id']) if 'mask_id' in record else None
        index = symbol_indices.get(symbol_id)
        if index is None and 'bbox' in record:
            box = coordinates(record['bbox'], box=True)
            overlaps = [score_pnid.iou(box, symbol['bbox']) for symbol in symbols]
            if overlaps and max(overlaps) > 0.5:
                index = max(range(len(overlaps)), key=overlaps.__getitem__)
        node_indices[node_id] = index if index is not None else unknown(('node', node_id))
    links = set()
    for record in array_value(field(data, 'links')):
        source, target = identifier(field(record, 'source')), identifier(field(record, 'target'))
        source_index = node_indices.get(source)
        target_index = node_indices.get(target)
        if source_index is None:
            source_index = unknown(('node', source))
        if target_index is None:
            target_index = unknown(('node', target))
        if source_index == target_index:
            target_index = unknown(('self-link', source_index))
        links.add(frozenset((source_index, target_index)))
    return links


def load_candidate(directory, width, height):
    prediction = score_pnid.empty_annotation(width, height)
    errors, raw = {}, {}
    for layer in LAYERS:
        path = Path(directory) / f'{PAGE}_{layer}.json'
        try:
            raw[layer] = read_layer(path)
        except InvalidCandidate as error:
            errors[layer] = str(error)

    def attempt(layer, function):
        if layer not in raw:
            return
        try:
            function(raw[layer])
        except InvalidCandidate as error:
            errors[layer] = str(error)

    attempt('symbols', lambda data: prediction.update(symbols=symbol_layer(data)))
    attempt('classification', lambda data: class_layer(data, prediction['symbols']))
    factor = 1.0
    if 'lines' in raw:
        try:
            factor = coordinate_factor(raw['lines'], width)
        except InvalidCandidate as error:
            errors['lines'] = str(error)
            errors['text'] = 'Cannot interpret text coordinates: ' + str(error)
    if 'lines' not in errors:
        attempt('lines', lambda data: prediction.update(lines=line_layer(data, factor, width, height)))
    if 'text' not in errors:
        attempt('text', lambda data: prediction.update(texts=text_layer(data, factor)))
    attempt('connections', lambda data: prediction.update(links=graph_layer(data, prediction['symbols'])))
    prediction['source'] = {layer: str(Path(directory) / f'{PAGE}_{layer}.json') for layer in raw}
    return prediction, errors
