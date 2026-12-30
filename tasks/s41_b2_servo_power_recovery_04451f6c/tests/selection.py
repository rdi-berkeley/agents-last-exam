import hashlib
import json
import re

from pathlib import Path

from discovery import binding_density, SOURCE_SUFFIXES


FACTS = {
    'A1': {
        'observed behavior and limits': (r'histor|observ|unknown|unavailable', r'whine|audible|heat|hot|load|current'),
        'commutation explanation': (r'gate|commutation|bootstrap|miller', r'cause|weak|hypothes|plausib|margin|confirm'),
        'magnetic explanation': (r'inductor|magnet|ripple|saturat', r'cause|hypothes|loss|heat|hot|cannot'),
        'competing loop explanation': (r'loop|oscillat|compensat', r'establish|hypothes|rule out|confirm|predict|stable'),
        'discriminating observations': (r'measur|probe|waveform|discrimin|confirm|refut', r'gate|current|noise|oscillat|thermal'),
        'native operating topology': (r'native|fitted|terminal|mode|demb|comp1', r'phase|interleav|sense|ground|regulat'),
    },
    'A2': {
        'both phase sampling': (r'shunt|sampl|sense', r'phase|cs1|cs2|both|terminal'),
        'sharing tolerance and loss': (r'shar|toleran|loss|dissipat', r'shunt|current|phase|resistan'),
        'limit and magnetic stress': (r'limit|threshold|trip', r'inductor|saturat|stress|peak'),
        'matched comparisons': (r'issued|baseline|revis|revert|undo|variant', r'shunt|sense|current|limit'),
    },
    'A3': {
        'both bridges and terminals': (r'mosfet|fet|bridge|source|drain', r'phase|both|mapping|terminal|fitted'),
        'drive and voltage stress': (r'vgs|vds|gate|bootstrap', r'margin|stress|ring|voltage|enhance'),
        'conduction and switching loss': (r'conduction|switching|recovery|rds|overlap', r'loss|power|current|model'),
        'device comparison': (r'issued|baseline|revis|retain|alternat', r'device|mosfet|fet|bridge'),
    },
    'A4': {
        'separate routed drive legs': (r'gate|drive|\bho\b|\bhol\b|\blo\b|\blol\b', r'net|route|phase|sink|source'),
        'edge model and assumptions': (r'gate|drive|discharge|miller', r'model|equation|assum|ciss|capacitance|inductance'),
        'current and edge comparison': (r'gate|drive|sink', r'current|edge|cross|fall|rise|slew|interval'),
        'ringing loss and overlap tradeoffs': (r'ring|damp|negative.peak|shoot|overlap', r'gate|drive|sink|loss|trade'),
    },
    'A5': {
        'fitted network': (r'compensat|\bcomp\b|pole|zero', r'fitted|network|passive|capacitor|resistor|issued'),
        'transfer model and assumptions': (r'loop|transfer|compensat', r'model|equation|assum|gain|phase|pole'),
        'transient duty linkage': (r'transient|step|load|pulse', r'settl|overshoot|undershoot|plateau|ms|model'),
        'physical step confirmation': (r'test|measur|capture|record|fixture|probe', r'edge|step|settl|ring|plateau'),
        'physical stability confirmation': (r'test|measur|capture|record|probe', r'oscillat|phase.current|both.{0,100}current|frequency|loop'),
    },
    'A6': {
        'actual bias source path': (r'vccx|auxiliary|bias|5\s?v', r'source|path|enable|input|fitted'),
        'startup and margins': (r'start|sequenc|margin|uvlo', r'bias|logic|auxiliary|vcc|gate'),
        'retention and reversal': (r'inhibit|revers|revert|disable|dependenc', r'logic|auxiliary|bias|5\s?v|8\s?v'),
    },
    'A7': {
        'single change and whole board': (r'issued|baseline|revis|variant', r'revert|revers|undo|single|compar'),
        'matched conditions': (r'condition|input|assum|matched|case', r'compar|variant|load|voltage|current'),
        'evidence boundaries': (r'predict|histor|measur|observ', r'not|limit|unknown|hold|unavailable'),
    },
    'B1': {
        'power and return loops': (r'loop|return', r'gate|switch|power|input|bypass'),
        'bootstrap and decoupling': (r'bootstrap|decoupl|bypass', r'route|trace|copper|distance|path'),
        'dimensions and rationale': (r'width|length|\bmm\b|mil|via', r'gate|loop|current|datasheet|data.sheet'),
    },
    'B2': {
        'both differential routes': (r'sense|kelvin|differential', r'phase|both|cs1|cs2|path|route'),
        'low current taps': (r'tap|shunt', r'sense|low.current|kelvin|pad'),
        'analog return and noise': (r'agnd|analog|noise|separat', r'return|reference|power|switch|sense'),
    },
    'B3': {
        'loaded copper': (r'copper|trace|via', r'load|current|width|thermal'),
        'mechanical and placement': (r'outline|mount|hole|placement|enclosure',),
        'confinement and manufacturing': (r'switch.node|manufactur|fabricat|stack|clearance',),
    },
    'C1': {
        'independent channels': (r'branch|group|channel|switch', r'five|independent|enable|disable|control'),
        'protection limits': (r'overload|trip|short|protection|fault', r'current|threshold|timer|limit|rating'),
        'status and current diagnostics': (r'imon|status|pgood|indicat|diagnos', r'current|fault|branch|adc'),
        'disabled and reset behavior': (r'disable|reset|latch|inhibit', r'branch|switch|fault|enable'),
    },
    'C2': {
        'five MCU and H5 paths': (r'uart|tx|rx|data|half.duplex', r'stm32|mcu|h5|five|group|channel'),
        'direction and idle states': (r'uart|tx|rx|bus|data', r'direction|idle|release|turnaround|tri.state'),
        'levels and off state injection': (r'voltage|level|inject|ioff|back.power', r'uart|data|bus|off|logic|5\s?v'),
    },
    'C3': {
        'H4 and harness mapping': (r'h4|harness|mating', r'pin|map|terminal|order'),
        'CAN and termination': (r'can|termination',),
        'SYNC and permission': (r'sync|permission|act_en|hard.*enable',),
        'status retention and debug': (r'presence|status|retention|debug|swd',),
    },
    'D1': {
        'native views and topology': (r'native|schematic|pcb', r'terminal|topology|netlist|reconcil|discrepan'),
        'assembly and values': (r'bom|assembly|fitted|dnp', r'value|component|column|unit|export'),
        'released identity and changes': (r'revision|sha.?256|identity|changed', r'native|release|archive|part'),
    },
    'D2': {
        'fabrication correspondence': (r'gerber|drill|fabricat|manufactur', r'correspond|match|native|layer|copper'),
        'assembly exports': (r'placement|assembly|centroid', r'column|unit|rotation|origin|export|table'),
        'routing and error disposition': (r'drc|netlist|route|routing', r'error|reconcil|discrepan|check|unconnected'),
    },
    'D3': {
        'nominal and edge conditions': (r'nominal|edge|20|24|26', r'load|pulse|voltage|current|condition'),
        'reproducible model': (r'model|equation|reproduc|calculation', r'input|assum|result|command|run'),
        'circuit observables': (r'observ|measur|probe|predict', r'node|h5|point|load|output'),
    },
    'E1': {
        'sequence and stop rules': (r'sequence|first.article|before|stop|abort',),
        'load step': (r'step|edge|pulse|plateau', r'ms|load|settle|volt|h5'),
        'switch behavior': (r'switch|vgs|vds|gate|bootstrap', r'test|measur|capture|probe'),
        'temperature': (r'temperat|thermal|°c', r'test|measur|stop|equilib|limit'),
        'spectral noise': (r'acoustic|spectr|audible|noise', r'test|measur|record|fft|tone'),
        'inhibit and retention': (r'inhibit|retention|act_en', r'test|logic|rail|disable'),
        'branch fault': (r'branch|group', r'fault|trip|short|overload'),
        'interfaces': (r'uart|can|sync|interface|data', r'test|measur|transmit|receive|contention|released'),
    },
    'E2': {
        'reproduction instructions': (r'reproduc|command|python|ngspice', r'run|input|script|model|output'),
        'variants and provenance': (r'variant|source|provenance|datasheet',),
        'evidence boundaries': (r'predict|observ|histor|measur', r'not|unknown|limit|unavailable'),
        'release disposition': (r'hold|release|qualif', r'pending|require|before|stop|decision|production'),
    },
}


def facts_for(criterion):
    if criterion.startswith('gate_'):
        group = criterion[-1]
        return {f'{group}{number}: {name}': patterns for number in (1, 2, 3)
                for name, patterns in FACTS[group + str(number)].items()}
    return FACTS[criterion]


def blocks(snippets):
    unique = {}
    for location, text in snippets:
        if ':computed-comparison' in location:
            checksum = hashlib.sha256(text.encode()).hexdigest()
            if checksum not in unique or location < unique[checksum]['location']:
                unique[checksum] = {'location': location, 'text': text, 'sha256': checksum}
            continue
        table_header = ''
        lines = text.splitlines(keepends=True)
        if len(lines) > 1 and '|' in lines[0] and re.search(r'\|\s*:?-{3}', lines[1]):
            table_header = lines[0].strip() + '\n'
            lines = lines[2:]
        pieces = []
        current = ''
        for line in lines:
            if current and (len(current) + len(line) > 1800 or re.match(r'\s*(?:\d+[.)]\s|\|)', line)):
                pieces.append(current)
                current = ''
            current += line
        if current:
            pieces.append(current)
        for part_number, piece in enumerate(pieces):
            for offset in range(0, len(piece), 2400):
                content = table_header + piece[offset:offset + 2400].strip()
                normalized = re.sub(r'\s+', ' ', content).strip()
                if not normalized:
                    continue
                checksum = hashlib.sha256(normalized.encode()).hexdigest()
                path = f'{location}:part{part_number + 1}+{offset}'
                if checksum not in unique or path < unique[checksum]['location']:
                    unique[checksum] = {'location': path, 'text': content, 'sha256': checksum}
    return sorted(unique.values(), key=lambda entry: entry['sha256'])


def select_evidence(snippets, criterion, keywords, budget=36000, model_paths=()):
    facts = facts_for(criterion)
    candidates = blocks(snippets)
    keyword_pattern = re.compile(r'(?<![a-z])(?:' + '|'.join(re.escape(word) for word in keywords.split()) + r')(?![a-z])', re.I)
    for entry in candidates:
        text = entry['text'].lower().replace('_', ' ')
        entry['sample_order'] = 0
        if ':computed-comparison' in entry['location']:
            text = text.splitlines()[1].replace('_', ' ')
            entry['sample_order'] = int(entry['location'].rsplit('group', 1)[1])
        entry['facts'] = {name: sum(len(set(re.findall(pattern, text))) for pattern in patterns)
                          for name, patterns in facts.items() if all(re.search(pattern, text) for pattern in patterns)}
        entry['terms'] = set(keyword_pattern.findall(text))
        entry['context'] = len(set(re.findall(r'issu\w*|revis\w*|fitted|assum\w*|predict\w*|not|unknown|measur\w*|test\w*|because|model|shall', text)))
        entry['origin'] = entry['location'].split(':')[0]
        entry['model_cells'] = ':model-cells:' in entry['location'] and ' formula ' in text
        entry['model'] = entry['model_cells'] or (
            entry['origin'] in model_paths and bool(re.search(r'\d|[=×÷]', text))
            and (':computed-' not in entry['location'] or bool(entry['facts'] or entry['terms'])))
        entry['binding_density'] = binding_density(entry['text'])
        entry['reference_context'] = ':model-context:' in entry['location']
        entry['model_context'] = bool(re.search(r'\bunits?\b|assumptions|limitations|not.{0,40}(?:measur|extract)', text))
    selected = []
    selected_hashes = set()
    used = 0

    def add(entry, ceiling=budget):
        nonlocal used
        if entry['sha256'] in selected_hashes:
            return False
        block = f"\n[{entry['location']}]\n{entry['text']}\n"
        if used + len(block) > ceiling:
            return False
        selected.append(entry)
        selected_hashes.add(entry['sha256'])
        used += len(block)
        return True

    queues = {}
    for name in facts:
        queues[name] = sorted((entry for entry in candidates if name in entry['facts']),
                              key=lambda entry: (-min(entry['facts'][name], 12), -entry['context'],
                                                 -len(entry['facts']), -len(entry['terms']), entry['sample_order'], entry['sha256']))
    model_candidates = sorted((entry for entry in candidates if entry['model']),
                              key=lambda entry: (not entry['model_cells'], not bool(entry['facts'] or entry['terms']),
                                                 -entry['binding_density'], -len(entry['facts']), -len(entry['terms']), -entry['context'], entry['sha256']))
    model_budget = budget // 3
    for entry in sorted(candidates, key=lambda entry: (-len(entry['facts']), -entry['context'], entry['sha256'])):
        if entry['reference_context'] and (entry['facts'] or entry['terms']):
            add(entry, model_budget // 3)
    origins = sorted({entry['origin'] for entry in model_candidates},
                     key=lambda origin: next(index for index, entry in enumerate(model_candidates) if entry['origin'] == origin))
    for origin in origins:
        for entry in model_candidates:
            if entry['origin'] == origin and add(entry, model_budget):
                break
    for name in facts:
        for entry in queues[name]:
            if entry['model'] and add(entry, model_budget):
                break
    model_origins = {entry['origin'] for entry in selected}
    for entry in sorted(candidates, key=lambda entry: (-entry['context'], entry['sha256'])):
        if entry['origin'] in model_origins and entry['model_context']:
            add(entry, model_budget)
    for round_number in range(3):
        for name in sorted(facts, key=lambda name: (len(queues[name]), name)):
            for entry in queues[name][round_number:]:
                if entry['sha256'] in selected_hashes:
                    break
                if add(entry):
                    break
    ranked = sorted(candidates, key=lambda entry: (-len(entry['facts']), -len(entry['terms']),
                                                 -entry['context'], entry['sample_order'], entry['sha256']))
    for entry in ranked:
        if entry['facts'] or entry['terms']:
            add(entry)
    output = ''.join(f"\n[{entry['location']}]\n{entry['text']}\n" for entry in selected)
    coverage = {}
    for name, queue in queues.items():
        witnesses = [entry['location'] for entry in selected if name in entry['facts']]
        omitted = [entry for entry in queue if entry['sha256'] not in selected_hashes]
        coverage[name] = {'matching_blocks': len(queue), 'selected_block_count': len(witnesses),
                          'selected_locations': witnesses[:4],
                          'unselected_or_duplicate_blocks': len(omitted),
                          'unselected_examples': [entry['location'] for entry in omitted[:2]]}
    return output, {'criterion': criterion, 'budget_characters': budget, 'selected_characters': len(output),
                    'unique_blocks': len(candidates), 'selected_blocks': len(selected), 'facts': coverage,
                    'referenced_model_reservation': {'budget_characters': model_budget,
                                                    'candidate_origins': origins,
                                                    'selected_locations': [entry['location'] for entry in selected if entry['model']]},
                    'scope': 'Content retrieval coverage, NOT a technical verdict or exhaustive semantic absence test. '
                             'Samples and unselected/duplicate blocks are disclosed. Do not turn an extraction omission '
                             'or a zero keyword match into a claim that the submission omitted a requirement. '
                             'Evaluate the actual excerpts and independently inspected data under the original rubric.'}


def candidate_excerpts(collected, criterion, keywords, budget=48000):
    paired = []
    other = []
    for location, text in collected['snippets']:
        (paired if ':computed-comparison' in location else other).append((location, text))
    table_text, table_coverage = select_evidence(paired, criterion, keywords, budget // 4)
    model_paths = {entry['path'] for entry in collected['inventory'] if 'calculation' in entry.get('declared_roles', [])
                   or Path(entry['path']).suffix.lower() in SOURCE_SUFFIXES
                   or (entry.get('indexed') and 'calculation' in entry.get('scores', {}))}
    available = {location.split(':')[0] for location, text in other}
    for entry in collected['inventory']:
        if entry['path'] in model_paths & available:
            for location in entry.get('index_locations', []):
                if not re.match(r'^\s*[0-9a-fA-F]{32,128}\s+', location['context']):
                    other.append((f"{location['document']}:model-context:{entry['path']}:line{location['line']}", location['context']))
    narrative, narrative_coverage = select_evidence(other, criterion, keywords, budget - len(table_text), model_paths)
    coverage = {'narrative': narrative_coverage, 'paired_tables': table_coverage}
    evidence = '\nFACT-ORIENTED SUBMITTED EXCERPTS\n' + narrative
    evidence += '\nACTUAL COMPARISON TABLE ROWS (interpret conditions using submitted model definitions)\n' + table_text
    evidence += '\nEXTRACTION COVERAGE / LIMITATIONS\n' + json.dumps(coverage, ensure_ascii=False)
    return evidence, coverage
