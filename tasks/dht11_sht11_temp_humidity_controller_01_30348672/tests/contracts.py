import collections
import math
import re
from pathlib import Path


PROJECT = "dht11_sht11_temp_humidity_controller_01.eprj2"
DELIVERABLES = (
    PROJECT, "Gerber.zip", "Netlist_Schematic1.tel", "BOM_Board1_Schematic1.xlsx",
    "pin_def.txt", "requirement.md", "Config_DRC_Custom_PCB.json", "ERC.png", "DRC.png",
)
BOM_COLUMNS = (
    "No.", "Quantity", "Comment", "Designator", "Footprint", "Value",
    "Manufacturer Part", "Manufacturer", "Supplier Part", "Supplier",
)
WEIGHTS = {
    "source": 3, "bom": 2, "exports": 3, "documents": 2,
    "sensor": 5, "relays": 5, "lcd": 5, "keys": 5, "buzzer": 5,
    "power": 5, "ground": 5, "sensitive_routing": 5, "widths": 5,
    "vias": 5, "footprints": 5, "placement": 5, "silkscreen": 5,
    "mounting": 5, "net_consistency": 5, "contact_isolation": 5,
    "crystal": 5, "test_access": 5,
}
HARDWARE = tuple(list(WEIGHTS)[4:])
BLOCKS = {
    "sensor": {"S1", "R13", "C6"},
    "relays": {"Q1", "Q3", "Q4", "Q5", "R4", "R7", "R9", "R11",
               "R5", "R8", "R10", "R12", "LED2", "LED3", "LED4", "LED5",
               "D1", "D2", "D3", "D4", "RELAY1", "RELAY2", "RELAY3", "RELAY4"},
    "lcd": {"LCD1", "R3"},
    "keys": {"SW3", "SW4", "SW5", "SW6"},
    "buzzer": {"Q2", "R6", "BUZZER1"},
    "power": {"C4", "C5"},
    "specified_design": {"U1", "X1", "C1", "C2", "C3", "R1", "SW1", "CN1", "CN2", "H1", "H2", "H3", "H4", "H5", "DC1", "SW2", "LED1", "R2"},
}


def pin_owner(pin):
    refdes, number = pin.rsplit('.', 1)
    if refdes == 'S1' and number in {'3', '5', '6', '7', '8'}:
        return 'specified_design'
    if refdes == 'LCD1' and number in {'0', '1', '2', '15', '16'}:
        return 'specified_design'
    if refdes.startswith('RELAY') and number in {'3', '4'}:
        return 'specified_design'
    if (refdes.startswith('RELAY') and number in {'5', '7'}) or refdes in {'H1', 'H3', 'H4', 'H5'}:
        return 'contact_isolation'
    return next(name for name, refs in BLOCKS.items() if refdes in refs)


class InvalidCandidate(ValueError):
    pass


def read_text(path):
    try:
        return Path(path).read_text(encoding="utf-8-sig")
    except UnicodeDecodeError as error:
        raise InvalidCandidate(f"Not UTF-8 text: {Path(path).name}") from error


def pin_table(text):
    pins = {}
    for line in text.splitlines():
        line = line.split("#", 1)[0].strip()
        if not line:
            continue
        fields = [field.strip() for field in line.split("|")]
        if tuple(field.upper() for field in fields) == ('REFDES', 'PART', 'PACKAGE', 'PIN_NO', 'PIN_NAME', 'NET_NAME'):
            continue
        if len(fields) != 6 or not fields[3].isdigit():
            raise InvalidCandidate("Malformed six-field pin table row")
        refdes, part, package, pin, name, net = fields
        key = f"{refdes}.{int(pin)}"
        item = {"part": part, "package": package, "name": name, "net": net}
        if key in pins and pins[key] != item:
            raise InvalidCandidate(f"Conflicting duplicate pin {key}")
        pins[key] = item
    if not pins:
        raise InvalidCandidate("Empty pin table")
    return pins


def partition(pin_to_net):
    nets = collections.defaultdict(set)
    for pin, net in pin_to_net.items():
        if net and net.upper() not in {"NC", "NO_CONNECT"}:
            nets[net].add(pin)
    return frozenset(frozenset(pins) for pins in nets.values())


def endpoint_map(pin_to_net):
    return {pin: group for group in partition(pin_to_net) for pin in group}


def tel_netlist(text):
    if text.lstrip().startswith('PROTEL NETLIST 2.0'):
        return protel_netlist(text)
    if "$PACKAGES" not in text or "$NETS" not in text or "$END" not in text:
        raise InvalidCandidate("TEL is missing PACKAGES, NETS or END section")
    packages_text = text.split("$PACKAGES", 1)[1].split("$A_PROPERTIES", 1)[0]
    packages_text = packages_text.split("$NETS", 1)[0]
    net_text = re.split(r"(?m)^\$[A-Z_]+", text.split("$NETS", 1)[1], maxsplit=1)[0]
    joined = re.sub(r",\s*\r?\n\s*", " ", net_text)
    pins = {}
    for line in joined.splitlines():
        if not line.strip():
            continue
        if ";" not in line:
            raise InvalidCandidate("TEL net row has no separator")
        net, endpoints = line.split(";", 1)
        net = net.strip().strip("'\"")
        for endpoint in endpoints.replace(",", " ").split():
            if not re.fullmatch(r"[^\s.]+\.\d+", endpoint):
                raise InvalidCandidate(f"Invalid TEL endpoint: {endpoint}")
            if endpoint in pins and pins[endpoint] != net:
                raise InvalidCandidate(f"Pin in multiple TEL nets: {endpoint}")
            pins[endpoint] = net
    packages = {}
    joined = re.sub(r",\s*\r?\n\s*", " ", packages_text)
    for line in joined.splitlines():
        if not line.strip():
            continue
        fields, separator, refs = line.partition(";")
        attributes = [field.strip().strip("'\"") for field in fields.split("!")]
        if not separator or len(attributes) != 3:
            raise InvalidCandidate("Malformed TEL package row")
        for refdes in refs.replace(",", " ").split():
            if refdes in packages:
                raise InvalidCandidate(f"Duplicate TEL component: {refdes}")
            packages[refdes] = {"footprint": attributes[1], "value": attributes[2]}
    if not pins or not packages:
        raise InvalidCandidate("Empty TEL netlist")
    return {"pins": pins, "components": packages}


def protel_netlist(text):
    lines = iter(text.splitlines()[1:])
    components, pins = {}, {}
    for line in lines:
        marker = line.strip()
        if not marker:
            continue
        if marker not in {'[', '('}:
            raise InvalidCandidate(f'Unknown Protel2 record {marker!r}')
        end = ']' if marker == '[' else ')'
        record = []
        for line in lines:
            if line.strip() == end:
                break
            record.append(line.strip())
        else:
            raise InvalidCandidate('Unterminated Protel2 record')
        if marker == '[':
            properties = {}
            position = 0
            while position < len(record) and record[position] != '*':
                if not record[position]:
                    position += 1
                    continue
                if position + 1 >= len(record):
                    raise InvalidCandidate('Incomplete Protel2 component property')
                properties[record[position]] = record[position + 1]
                position += 2
            refdes = properties.get('DESIGNATOR')
            if not refdes or refdes in components or 'FOOTPRINT' not in properties or 'PARTTYPE' not in properties:
                raise InvalidCandidate('Missing or duplicate Protel2 component')
            components[refdes] = {'footprint': properties['FOOTPRINT'], 'value': properties.get('Value', properties['PARTTYPE'])}
        else:
            if not record or not record[0]:
                raise InvalidCandidate('Empty Protel2 net name')
            net = record[0]
            for endpoint_line in record[1:]:
                if not endpoint_line:
                    continue
                endpoint = endpoint_line.split()[0]
                match = re.fullmatch(r'(.+)-(\d+)', endpoint)
                if not match:
                    raise InvalidCandidate(f'Invalid Protel2 endpoint: {endpoint}')
                pin = f'{match[1]}.{match[2]}'
                if pin in pins and pins[pin] != net:
                    raise InvalidCandidate(f'Pin in multiple Protel2 nets: {pin}')
                pins[pin] = net
    if not pins or not components:
        raise InvalidCandidate('Empty Protel2 netlist')
    if any(pin.rsplit('.', 1)[0] not in components for pin in pins):
        raise InvalidCandidate('Protel2 endpoint references an absent component')
    return {'pins': pins, 'components': components}


def frequency_value(value):
    if re.fullmatch(r'\s*[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?\s*[kKmMG]?\s*', str(value)):
        return numeric_value(value)
    matches = re.findall(r'(?<![\w.])([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?\s*[kKmMG]?\s*[hH][zZ])\b', str(value))
    if len(matches) != 1:
        return None
    return numeric_value(re.sub(r'(?i)hz$', 'Hz', matches[0]))


def buzzer_drive(value):
    text = str(value).casefold()
    if re.search(r'\b(?:active|self[- ]driven|internally[- ]driven)\b', text):
        return 'active'
    if re.search(r'\b(?:passive|externally[- ]driven)\b', text):
        return 'passive'
    return None


def numeric_value(value):
    text = str(value).strip().replace("Ω", "Ohm").replace("µ", "u").replace("μ", "u")
    text = re.sub(r"\s+", "", text)
    match = re.fullmatch(r"([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)([pnuUmMkKMG]?)(?:Ohm|ohm|F|Hz|V)?", text)
    if not match:
        return None
    magnitude = float(match[1])
    multiplier = {"": 1, "p": 1e-12, "n": 1e-9, "u": 1e-6, "U": 1e-6,
                  "m": 1e-3, "k": 1e3, "K": 1e3, "M": 1e6, "G": 1e9}[match[2]]
    result = magnitude * multiplier
    return result if math.isfinite(result) else None


def same_value(actual, expected):
    actual_number, expected_number = numeric_value(actual), numeric_value(expected)
    if actual_number is not None and expected_number is not None:
        return math.isclose(actual_number, expected_number, rel_tol=1e-8, abs_tol=1e-15)
    actual_frequency, expected_frequency = frequency_value(actual), frequency_value(expected)
    if actual_frequency is not None and expected_frequency is not None:
        drives = {buzzer_drive(actual), buzzer_drive(expected)} - {None}
        return len(drives) < 2 and math.isclose(actual_frequency, expected_frequency, rel_tol=1e-8, abs_tol=1e-15)
    return re.sub(r"\s+", "", str(actual)).casefold() == re.sub(r"\s+", "", str(expected)).casefold()


def is_capacitor(refdes):
    return re.fullmatch(r'C\d+', refdes, re.IGNORECASE) is not None


def capacitor_quantities(value, bare_unit='F'):
    text = str(value).strip().replace('µ', 'u').replace('μ', 'u')
    text = re.sub(r'([FfVv])(?=[+-]?(?:\d|\.\d))', r'\1 ', text)
    number = r'[+-]?(?:(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?|(?i:nan|inf(?:inity)?))'
    prefix = r'[pnuUmkKMG]?'
    pattern = rf'(?<![\w.+-])({number}\s*{prefix})\s*([Ff]|[Vv](?:[Dd][Cc])?)(?![A-Za-z])'
    matches = re.findall(pattern, text)
    remainder = re.sub(pattern, '', text).strip(' /,;()')
    if not any(suffix[0].upper() == bare_unit for _, suffix in matches) and re.fullmatch(rf'{number}\s*{prefix}', remainder):
        matches.append((remainder, bare_unit))
    result = {'capacitance': None, 'voltage': None, 'problems': []}
    for field, unit in [('capacitance', 'F'), ('voltage', 'V')]:
        values = [numeric_value(magnitude) for magnitude, suffix in matches if suffix[0].upper() == unit]
        if not values:
            continue
        if any(magnitude is None or magnitude <= 0 for magnitude in values):
            result['problems'].append(field)
        elif any(not math.isclose(magnitude, values[0], rel_tol=1e-8, abs_tol=1e-15) for magnitude in values[1:]):
            result['problems'].append(field)
        else:
            result[field] = values[0]
    return result


def capacitor_properties(properties):
    result = capacitor_quantities(properties.get('Value'))
    rating = capacitor_quantities(properties.get('Voltage Rating'), bare_unit='V')
    if rating['problems'] or rating['capacitance'] is not None:
        result['problems'].append('voltage')
    elif rating['voltage'] is not None:
        if result['voltage'] is not None and not math.isclose(result['voltage'], rating['voltage'], rel_tol=1e-8):
            result['problems'].append('voltage')
        else:
            result['voltage'] = rating['voltage']
    result['problems'] = sorted(set(result['problems']))
    return result


def capacitor_conflicts(actual, expected):
    observed, target = capacitor_properties(actual), capacitor_properties(expected)
    conflicts = set(observed['problems']) | set(target['problems'])
    for field in ('capacitance', 'voltage'):
        if observed[field] is not None and target[field] is not None:
            if not math.isclose(observed[field], target[field], rel_tol=1e-8, abs_tol=1e-15):
                conflicts.add(field)
    return sorted(conflicts)


def same_component_value(actual, expected, refdes):
    if not is_capacitor(refdes):
        return same_value(actual, expected)
    observed, target = capacitor_quantities(actual), capacitor_quantities(expected)
    return (observed['capacitance'] is not None and target['capacitance'] is not None
            and math.isclose(observed['capacitance'], target['capacitance'], rel_tol=1e-8, abs_tol=1e-15))


def graph_errors(actual, expected, refs):
    actual_groups, expected_groups = endpoint_map(actual), endpoint_map(expected)
    overlaps = collections.Counter((net, expected[pin]) for pin, net in actual.items()
                                   if pin in actual_groups and pin in expected_groups)
    anchor_overlaps = collections.Counter((net, expected[pin]) for pin, net in actual.items()
                                          if pin in actual_groups and pin in expected_groups and pin.startswith('U1.'))
    mapping, used_expected = {}, set()
    for (actual_net, expected_net), count in sorted(overlaps.items(), key=lambda item: (-item[1], -anchor_overlaps[item[0]], item[0])):
        if actual_net not in mapping and expected_net not in used_expected:
            mapping[actual_net] = expected_net
            used_expected.add(expected_net)
    errors = []
    for pin, net in expected.items():
        if pin.rsplit(".", 1)[0] not in refs:
            continue
        if pin not in expected_groups:
            if pin in actual_groups:
                problem = "intentional NC connected" if net else "unconnected pin connected"
                errors.append({"pin": pin, "problem": problem})
        elif pin not in actual:
            errors.append({"pin": pin, "problem": "missing pin"})
        elif pin not in actual_groups or mapping.get(actual[pin]) != net:
            errors.append({"pin": pin, "expected_members": sorted(expected_groups[pin]),
                           "actual_members": sorted(actual_groups.get(pin, []))})
    return errors


def band_score(failed, total=5):
    if not isinstance(failed, int) or not 0 <= failed <= total:
        raise ValueError("Invalid failed-condition count")
    return (total - failed) / total


def expert_total(scores, critical=False):
    if set(scores) != set(WEIGHTS):
        raise ValueError("Every expert criterion must have its independent score")
    if any(not math.isfinite(value) or not 0 <= value <= 1 for value in scores.values()):
        raise ValueError("Invalid criterion score")
    effective = {name: 0.0 if critical and name in HARDWARE else value for name, value in scores.items()}
    return effective, sum(WEIGHTS[name] * value for name, value in effective.items()) / 100
