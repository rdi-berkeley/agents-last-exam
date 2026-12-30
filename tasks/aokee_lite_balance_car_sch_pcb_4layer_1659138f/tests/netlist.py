import json
import re
import shlex


class CandidateNetlistError(ValueError):
    pass


def netlist_format(text):
    if text.lstrip().startswith('PROTEL NETLIST 2.0'):
        return 'protel2'
    if text.lstrip().startswith('{') and '"components"' in text and '"pinInfoMap"' in text:
        return 'easyeda-json'
    if "'Unique ID'" in text and re.search(r"(?m)^\S+\s+\S+\s+.*'Pin Type'", text):
        return 'component-pin-blocks'
    if re.search(r'^\s*\$(?:PACKAGES|NETS)\s*$', text, re.M | re.I):
        return 'pads-tel'
    if re.search(r'^\s*(?:!PADS[^\r\n]*|\*NET\*|\*SIGNAL\*[^\r\n]*)\s*$', text, re.M | re.I):
        return 'pads-asc'
    return None


def pads_nets(text):
    text = text.lstrip('\ufeff')
    dialect = netlist_format(text)
    if dialect is None:
        return None
    if dialect == 'component-pin-blocks':
        nets = {}
        try:
            for block in re.split(r'\n\s*\n', text.strip()):
                lines = block.splitlines()
                header = shlex.split(lines[0])
                if len(header) < 4 or 'Unique ID' not in header:
                    raise CandidateNetlistError('Invalid native component header')
                designator = header[1]
                for line in lines[1:]:
                    fields = shlex.split(line)
                    if len(fields) < 5 or fields[3] != 'Pin Type' or not fields[1]:
                        raise CandidateNetlistError('Invalid native component pin row')
                    if fields[2]:
                        nets.setdefault(fields[2], set()).add(f'{designator}.{fields[1]}')
        except ValueError as error:
            raise CandidateNetlistError('Invalid quoted native netlist: ' + str(error)) from error
        return checked_nets(nets)
    if dialect == 'protel2':
        nets = {}
        designators = re.findall(r'(?m)^\[\s*\nDESIGNATOR\s*\n([^\r\n]+)', text)
        blocks = re.findall(r'(?ms)^\([ \t]*\r?\n(.*?)^\)[ \t]*\r?$', text)
        if len(blocks) != len(re.findall(r'(?m)^\([ \t]*\r?$', text)) or len(blocks) != len(re.findall(r'(?m)^\)[ \t]*\r?$', text)):
            raise CandidateNetlistError('Incomplete Protel network block')
        for block in blocks:
            lines = [line.strip() for line in block.splitlines() if line.strip()]
            if len(lines) < 2:
                raise CandidateNetlistError('Empty Protel network block')
            name = lines[0]
            pins = set()
            for line in lines[1:]:
                token = line.split()[0]
                designator = next((value for value in sorted(designators, key=len, reverse=True)
                                   if token.startswith(value + '-')), None)
                if designator is None:
                    raise CandidateNetlistError('Unknown Protel component pin: ' + token)
                pins.add(designator + '.' + token[len(designator) + 1:])
            nets.setdefault(name, set()).update(pins)
        return checked_nets(nets)
    if dialect == 'easyeda-json':
        try:
            document = json.loads(text)
            nets = {}
            for component in document['components'].values():
                designator = component['props']['Designator']
                for pin in component['pinInfoMap'].values():
                    if pin['net']:
                        nets.setdefault(pin['net'], set()).add(f"{designator}.{pin['number']}")
        except (json.JSONDecodeError, KeyError, TypeError, AttributeError) as error:
            raise CandidateNetlistError('Invalid EasyEDA native netlist') from error
        return checked_nets(nets)
    nets = {}
    owners = {}
    active = False
    seen_networks = False
    ended = False
    name = None
    for number, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line:
            continue
        upper = line.upper()
        if upper.startswith('*REMARK*'):
            continue
        if upper == ('$NETS' if dialect == 'pads-tel' else '*NET*'):
            active = True
            seen_networks = True
            continue
        if upper == '$END' or dialect == 'pads-asc' and re.fullmatch(r'\*END\*(?:\s+.*)?', upper):
            ended = True
            break
        if dialect == 'pads-tel' and upper == '$SCHEDULE':
            active = False
            continue
        if not active:
            continue
        new_name = None
        if dialect == 'pads-asc' and upper.startswith('*SIGNAL*'):
            new_name = line[len('*SIGNAL*'):].strip()
            line = ''
        elif dialect == 'pads-tel' and ';' in line:
            new_name, line = line.split(';', 1)
        if new_name is not None:
            name = new_name.strip().strip('\'"')
            if not name:
                raise CandidateNetlistError(f'Empty network name at line {number}')
            nets.setdefault(name, set())
        pins = re.split(r'[\s,]+', line.strip(' ,')) if line.strip(' ,') else []
        if pins and name is None:
            raise CandidateNetlistError(f'Pins precede their network at line {number}')
        for pin in pins:
            if not re.fullmatch(r'[^\s,;.*]+\.[^\s,;.*]+', pin):
                raise CandidateNetlistError(f'Invalid pin token at line {number}: {pin}')
            if pin in owners and owners[pin] != name:
                raise CandidateNetlistError(f'Pin {pin} assigned to multiple networks')
            owners[pin] = name
            nets[name].add(pin)
    if not seen_networks or not ended or not nets or any(not pins for pins in nets.values()):
        raise CandidateNetlistError('Incomplete or empty native netlist')
    return checked_nets(nets)


def checked_nets(nets):
    owners = {}
    if not nets or any(not name or not pins for name, pins in nets.items()):
        raise CandidateNetlistError('Empty native network data')
    for name, pins in nets.items():
        for pin in pins:
            if not re.fullmatch(r'[^\s,;.*]+\.[^\s,;.*]+', pin):
                raise CandidateNetlistError('Invalid native component pin: ' + pin)
            if pin in owners and owners[pin] != name:
                raise CandidateNetlistError('Native pin assigned to multiple networks: ' + pin)
            owners[pin] = name
    return {name: sorted(pins) for name, pins in nets.items()}


def read_native_text(path):
    data = path.read_bytes()
    try:
        return data.decode('utf-8-sig'), 'utf-8'
    except UnicodeDecodeError:
        if re.match(rb'!PADS[^\r\n]*-CP936!', data, re.I):
            return data.decode('cp936'), 'cp936'
        raise


def find_netlist(files, root, excerpt):
    candidates = []
    for path in files:
        if path.is_symlink():
            continue
        with path.open('rb') as stream:
            header = stream.read(8192)
        try:
            prefix = header.decode('utf-8-sig')
        except UnicodeDecodeError:
            prefix = header.decode('utf-8-sig', errors='replace')
        dialect = netlist_format(prefix)
        if dialect:
            candidates.append((path, dialect))
    failures = []
    for path, dialect in candidates:
        try:
            text, encoding = read_native_text(path)
            nets = pads_nets(text)
        except (UnicodeDecodeError, CandidateNetlistError) as error:
            failures.append({'file': str(path.relative_to(root)), 'error': str(error)})
            continue
        return {'file': str(path.relative_to(root)), 'format': dialect, 'encoding': encoding, 'text': excerpt(text, 18000),
                'nets': nets, 'error': None, 'rejected_candidates': failures}
    return {'text': '', 'nets': None, 'error': None, 'parse_error': 'Missing or unreadable native netlist',
            'rejected_candidates': failures}
