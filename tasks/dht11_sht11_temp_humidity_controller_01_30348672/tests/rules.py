import json
import math

from contracts import InvalidCandidate


SECTIONS = {
    ('Spacing', 'Safe Spacing'): 'SAFE',
    ('Spacing', 'Other Spacing'): 'OTHER',
    ('Physics', 'Track'): 'TRACK',
    ('Physics', 'Net Length Range'): 'NET_LENGTH',
    ('Physics', 'Net Length Tolerance'): 'NET_LENGTH_TOLERANCE',
    ('Physics', 'Differential Pair'): 'DIFFER_ENTAIL',
    ('Physics', 'Blind/Buried Via'): 'BLIND',
    ('Physics', 'Via Size'): 'RADIUS',
    ('Physics', 'Height'): 'HEIGHT',
    ('Plane', 'Plane Zone'): 'PLANE',
    ('Plane', 'Copper Zone'): 'COPPER',
    ('Expansion', 'Paste Mask Expansion'): 'PASTE',
    ('Expansion', 'Solder Mask Expansion'): 'SOLDER',
}
OPTIONAL_SECTIONS = {
    ('Spacing', 'Creepage Distance'): 'CREEPAGE',
    ('Copper Analysis', 'Acute Angle'): 'DFM_ACUTE_ANGLE',
    ('Copper Analysis', 'Hole Falls on Pad'): 'DFM_HOLE_FALLS_ON_PAD',
    ('Copper Analysis', 'Bare Track Ends'): 'DFM_BARE_TRACK_ENDS',
    ('Copper Analysis', 'Pad Hole Ring'): 'DFM_PAD_RING_DEFECT',
    ('Copper Analysis', 'Track Neckdown'): 'DFM_TRACK_NECKDOWN',
    ('Copper Analysis', 'Short Circuit Prompt'): 'DFM_SHORT_CIRCUIT_DETECT',
    ('Copper Analysis', 'Minimum Copper Width'): 'DFM_MIN_COPPER_WIDTH',
    ('Drill Hole Analysis', 'No Connected Vias'): 'DFM_DISCONNECTED_VIAS',
    ('Drill Hole Analysis', 'Hole Size'): 'DFM_MIN_HOLE_SIZE',
    ('Drill Hole Analysis', 'NPTH to Copper'): 'DFM_NPTH_2_COPPER',
    ('Silkscreen Analysis', 'Silkscreen to Pad'): 'DFM_SILKSCREEN_2_PAD',
    ('Silkscreen Analysis', 'Silkscreen to Hole'): 'DFM_SILKSCREEN_2_HOLE',
    ('Silkscreen Analysis', 'Silkscreen Line Width'): 'DFM_SILKSCREEN_LINE_WIDTH',
    ('Solder Mask Analysis', 'Solder Mask Bridge'): 'DFM_SOLDER_MASK_BRIDGE',
    ('Solder Mask Analysis', 'SMask Opening Copper'): 'DFM_SMASK_OPENING_COPPER',
    ('Solder Mask Analysis', 'Pad Negative Opening'): 'DFM_PAD_NEGATIVE_OPENING',
}
SPACING_COLUMNS = ('Track', 'SMD Pad', 'TH Pad', 'SMD Test Point', 'TH Test Point', 'Via',
                   'Fill Region/Teardrop', 'Copper/Plane Zone', 'Slot Region', 'Line',
                   'Text/Image', 'Board Outline')


class UnsupportedRuleFormat(RuntimeError):
    pass


def mapping(value):
    if not isinstance(value, dict):
        raise InvalidCandidate('expected a native rule object')
    return value


def number(value):
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        raise InvalidCandidate('rule value is not numeric')
    try:
        result = float(value)
    except ValueError as error:
        raise InvalidCandidate('rule value is not numeric') from error
    if not math.isfinite(result):
        raise InvalidCandidate('rule value is not finite')
    return result


def flag(value):
    if type(value) is not bool:
        raise InvalidCandidate('invalid native default/enforcement flag')
    return value


def mode(value):
    result = number(value)
    if result not in (0, 1):
        raise InvalidCandidate('invalid native layer mode')
    return bool(result)


def ordered_range(values):
    if not 0 < values[0] <= values[1] <= values[2]:
        raise InvalidCandidate('invalid minimum/default/maximum rule range')


def export_context(kind, rule):
    unit = rule.get('unit', 'mil')
    if unit not in ('mil', 'mm', 'inch', 'in'):
        raise UnsupportedRuleFormat(f'Unsupported native rule unit: {unit!r}')
    scale = {'mil': 1, 'mm': 1 / 0.0254, 'inch': 1000, 'in': 1000}[unit]
    form = mapping(rule.get('form', {}))

    def length(value):
        return number(value) * scale

    def fields(source, names):
        return {target: length(mapping(source).get(name)) for name, target in names.items()}

    def layered(source, convert):
        source = mapping(source)
        data = mapping(source.get('data'))
        if not data:
            raise InvalidCandidate('empty layer rule table')
        content = []
        for layer, item in data.items():
            layer_id = number(layer)
            if layer_id <= 0 or not layer_id.is_integer():
                raise InvalidCandidate('invalid rule layer identifier')
            content.append({'layerId': int(layer_id), **convert(mapping(item))})
        return {'isOpen': mode(source.get('status')), 'content': sorted(content, key=lambda item: item['layerId'])}

    def track(item):
        result = fields(item, {'minValue': 'stroMin', 'defaultValue': 'stroDef', 'maxValue': 'stroMax'})
        ordered_range([result[key] for key in ('stroMin', 'stroDef', 'stroMax')])
        return result

    def thermal(item):
        connection = number(item.get('connectMode'))
        if connection not in (0, 1, 2):
            raise InvalidCandidate('invalid plane connection mode')
        dimensions = fields(item, {'lineClearance': 'spoSpac', 'lineWidth': 'spoWidth'})
        if any(value < 0 for value in dimensions.values()):
            raise InvalidCandidate('negative thermal connection dimension')
        return {'connType': {0: 'DIVERGENCE', 1: 'DIRECT', 2: 'NON_CONNECT'}[connection], **dimensions,
                'spoAng': number(item.get('lineAngle'))}

    if kind == 'SAFE':
        rows, columns = rule.get('row'), rule.get('column')
        if (not isinstance(rows, list) or not isinstance(columns, list)
                or not all(isinstance(label, str) for label in [*rows, *columns])
                or len(set(rows)) != len(rows) or len(set(columns)) != len(columns)):
            raise InvalidCandidate('invalid spacing matrix labels')
        if set(rows) != {*SPACING_COLUMNS, 'Hole'} or set(columns) != set(SPACING_COLUMNS):
            raise UnsupportedRuleFormat('Unsupported native spacing matrix dimensions/labels')
        tables = mapping(rule.get('tables'))
        if not tables:
            raise InvalidCandidate('empty spacing rule table')
        content = []
        for layer, table in tables.items():
            table = mapping(table)
            matrix = table.get('content')
            if not isinstance(matrix, list) or len(matrix) != len(rows):
                raise InvalidCandidate('incomplete spacing matrix')
            pairs = {}
            for index, values in enumerate(matrix):
                count = index if rows[index] == 'Board Outline' else min(index + 1, len(columns))
                if not isinstance(values, list) or len(values) != count:
                    raise InvalidCandidate('incomplete spacing matrix row')
                for column, value in enumerate(values):
                    distance = length(value)
                    if distance < 0:
                        raise InvalidCandidate('negative spacing rule')
                    pairs[tuple(sorted((rows[index], columns[column])))] = distance
            normalized = []
            for index, row in enumerate((*SPACING_COLUMNS, 'Hole')):
                count = index if row == 'Board Outline' else index + 1
                normalized.append([pairs[tuple(sorted((row, column)))] for column in SPACING_COLUMNS[:count]])
            layer_id = number(layer)
            if layer_id <= 0 or not layer_id.is_integer():
                raise InvalidCandidate('invalid spacing layer identifier')
            content.append({'layerId': int(layer_id), 'isOpen': mode(table.get('status')), 'content': normalized})
        return {'isForAll': 'LAYERED' if mode(rule.get('status')) else 'ALL',
                'safeSpacing': sorted(content, key=lambda item: item['layerId'])}
    if kind == 'TRACK':
        return {'track': layered(form, track)}
    if kind == 'RADIUS':
        result = {}
        for prefix, names in [('viaOuterdiameter', ('minRadius', 'defRadius', 'maxRadius')),
                              ('viaInnerdiameter', ('minInner', 'defInner', 'maxInner'))]:
            values = [length(form.get(prefix + suffix)) / 2 for suffix in ('Min', 'Default', 'Max')]
            ordered_range(values)
            result.update(zip(names, values))
        if result['defInner'] >= result['defRadius']:
            raise InvalidCandidate('via default drill is not smaller than its copper diameter')
        return result
    simple = {
        'OTHER': {'device2device': 'deviceClearance', 'thru2Smd': 'thru2SmdClearance', 'hole2Hole': 'holeClearance'},
        'NET_LENGTH': {'netLengthMin': 'netLenMin', 'netLengthMax': 'netLenMax'},
        'NET_LENGTH_TOLERANCE': {'netLengthTolerance': 'netLengthTolerance'},
        'HEIGHT': {'maxHeight': 'maxHeight'},
    }
    if kind in simple:
        result = fields(form, simple[kind])
        if any(value < 0 for value in result.values()):
            raise InvalidCandidate('negative physical rule bound')
        if kind == 'NET_LENGTH' and result['netLenMax'] and result['netLenMin'] > result['netLenMax']:
            raise InvalidCandidate('reversed net length range')
        return result
    if kind == 'DIFFER_ENTAIL':
        spacing = layered(form.get('diffPairSpacingTables'), lambda item: fields(item, {'minValue': 'spacMin', 'defaultValue': 'spacDef'}))
        if any(not 0 <= item['spacMin'] <= item['spacDef'] for item in spacing['content']):
            raise InvalidCandidate('invalid differential spacing range')
        tolerance_unit = form.get('toleranceUnit', unit)
        if tolerance_unit not in ('mil', 'mm', 'inch', 'in'):
            raise UnsupportedRuleFormat('Unsupported differential tolerance unit')
        tolerance_scale = {'mil': 1, 'mm': 1 / 0.0254, 'inch': 1000, 'in': 1000}[tolerance_unit]
        tolerance = number(form.get('differentailPairLenTolerMax')) * tolerance_scale
        if tolerance < 0:
            raise InvalidCandidate('negative differential length tolerance')
        return {'stroWidth': layered(form.get('strokeWidthTables'), track), 'spacing': spacing,
                'differPairLenTolerMax': tolerance}
    if kind == 'BLIND':
        if not isinstance(rule.get('table'), list):
            raise InvalidCandidate('invalid blind-via table')
        return {'blinds': {'content': rule['table']}}
    if kind == 'PLANE':
        return {'mulPad': layered(form, thermal)}
    if kind == 'COPPER':
        def connection(item):
            value = number(item.get('trackConnectMode'))
            if value not in (0, 1):
                raise InvalidCandidate('invalid copper-track connection mode')
            return {'connType': 'DIRECT' if value == 0 else 'NON_CONNECT'}
        return {'sglPad': layered(form.get('singleLayerPadModel'), thermal),
                'mulPad': layered(form.get('multiLayerPadModel'), thermal),
                'track': layered(form.get('trackConnectModel'), connection)}
    if kind in ('PASTE', 'SOLDER'):
        names = {'padToplayerExpansion': 'padTopExpan', 'padBottomlayerExpansion': 'padBotExpan',
                 'testPointToplayerExpansion': 'testPointTopExpan', 'testPointBottomlayerExpansion': 'testPointBotExpan'}
        if kind == 'SOLDER':
            names.update({'viaToplayerExpansion': 'viaTopExpan', 'viaBottomlayerExpansion': 'viaBotExpan'})
        return fields(form, names)
    if kind == 'CREEPAGE':
        distance = length(form.get('creepageDistance'))
        if distance < 0:
            raise InvalidCandidate('negative creepage distance')
        return {'creepageDistance': distance, 'ignoreLayer': flag(form.get('ignoreLayer'))}
    if kind.startswith('DFM_'):
        result = {key: math.radians(number(value)) if key == 'minAngle' else length(value)
                  for key, value in form.items()}
        if any(value < 0 for value in result.values()):
            raise InvalidCandidate('negative DFM bound')
        return result
    raise UnsupportedRuleFormat(f'Unsupported native design-rule category {kind}')


def context_matches(actual, expected):
    if isinstance(actual, dict):
        return isinstance(expected, dict) and all(key in expected and context_matches(value, expected[key])
                                                   for key, value in actual.items())
    if isinstance(actual, list):
        if not isinstance(expected, list) or len(actual) != len(expected):
            return False
        if actual and all(isinstance(item, dict) and 'layerId' in item for item in actual):
            expected = sorted(expected, key=lambda item: item['layerId'])
        return all(context_matches(first, second) for first, second in zip(actual, expected))
    if isinstance(actual, bool):
        return type(expected) is bool and actual == expected
    if isinstance(actual, (float, int)):
        return not isinstance(expected, bool) and isinstance(expected, (int, float)) and math.isclose(actual, expected, rel_tol=1e-7, abs_tol=0.0001)
    return actual == expected


def rule_findings(rules, board=None):
    if not isinstance(rules, dict) or not rules:
        return ['missing or invalid native DRC configuration']
    required = [('connect', 'sameNetNotConnect'), ('distanceTrack', 'track'), ('distanceTrack', 'THPad'),
                ('distanceTrack', 'SMDPad'), ('schematicNetlist', 'netList')]
    if any(group in rules for group, _ in required):
        errors = []
        for group, name in required:
            section = rules.get(group)
            value = section.get(name) if isinstance(section, dict) else None
            if not isinstance(value, dict) or value.get('enforce') is not True:
                errors.append(f'{group}.{name} missing or disabled')
        return errors
    if not any(group in rules for group in ('Spacing', 'Physics', 'Plane', 'Expansion')):
        # Neither of the application's two native rule exports (the DRC custom-check table or the
        # PCB design-rule configuration): the rule configuration cannot be verified, so it earns no
        # rule-export credit. This is a finding about the candidate file, not a verifier failure.
        keys = ', '.join(sorted(map(str, rules))[:12])
        return ['unrecognized DRC configuration: not a native EasyEDA Pro DRC custom-check or '
                f'design-rule export (top-level keys: {keys})']
    embedded = {}
    if board is not None:
        for identifier, record in board['rules'].items():
            fields = json.loads(identifier)
            if len(fields) == 3 and fields[0] == 'RULE':
                embedded[(fields[1], fields[2])] = record
    errors = []
    for (group, section), kind in {**SECTIONS, **OPTIONAL_SECTIONS}.items():
        contents = rules.get(group)
        if (group, section) in OPTIONAL_SECTIONS and (not isinstance(contents, dict) or section not in contents):
            continue
        contents = contents.get(section) if isinstance(contents, dict) else None
        if kind.startswith('DFM_') and isinstance(contents, list):
            if any(not isinstance(item, dict) or not isinstance(item.get('editName'), str) for item in contents):
                errors.append(f'{group}.{section}: invalid DFM rule collection')
                continue
            named = {item['editName']: item for item in contents}
            if len(named) != len(contents):
                errors.append(f'{group}.{section}: duplicate DFM rule names')
            contents = named
            if not contents and not any(native_kind == kind for native_kind, _ in embedded):
                continue
        if not isinstance(contents, dict) or not contents:
            errors.append(f'{group}.{section}: missing or empty native rule section')
            continue
        if board is not None:
            missing = {name for native_kind, name in embedded if native_kind == kind} - set(contents)
            errors.extend(f'{group}.{section}.{name}: PCB rule absent from export' for name in sorted(missing))
        defaults = 0
        for name, rule in contents.items():
            location = f'{group}.{section}.{name}'
            try:
                rule = mapping(rule)
                default = flag(rule.get('isSetDefault'))
                defaults += default
                normalized = export_context(kind, rule)
                if board is not None:
                    native = embedded.get((kind, name))
                    if native is None:
                        errors.append(f'{location}: exported rule absent from PCB')
                    elif (default != (native['ruleState'] == 'DEFAULT')
                          or (kind.startswith('DFM_') and set(normalized) != set(native['ruleContext']) - {'unit'})
                          or not context_matches(normalized, native['ruleContext'])):
                        errors.append(f'{location}: exported values or layer scope differ from PCB')
            except InvalidCandidate as error:
                errors.append(f'{location}: {error}')
            except UnsupportedRuleFormat as error:
                # A rule variant this decoder cannot read is not verified, so it is not credited;
                # the remaining rules and the rest of the verification still run.
                errors.append(f'{location}: rule variant not inspectable ({error})')
        if defaults != 1:
            errors.append(f'{group}.{section}: expected one default rule, found {defaults}')
    return errors
