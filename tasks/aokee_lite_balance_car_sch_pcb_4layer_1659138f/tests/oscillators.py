import math
import re
import unicodedata


ALIASES = {
    'esr': ('ESR', 'Equivalent Series Resistance(ESR)', 'Equivalent Series Resistance',
            'Series Resistance', 'Series Resistance(R1)', 'R1', 'Rs', '等效串联电阻(ESR)'),
    'load_capacitance': ('Load Capacitance', 'Load Capacitance(CL)', 'CL', '负载电容'),
    'shunt_capacitance': ('Shunt Capacitance', 'Shunt Capacitance(C0)', 'Static Capacitance',
                          'Parallel Capacitance', 'C0', '并联电容', '静态电容'),
    'frequency': ('Frequency', 'Nominal Frequency', 'Oscillation Frequency', '频率'),
    'drive_level': ('Drive Level', 'Drive Level(Max)', 'Maximum Drive Level', 'DL', '激励功率'),
    'motional_capacitance': ('Motional Capacitance', 'Motional Capacitance(C1)', 'Cm'),
    'temperature': ('Operating Temperature', 'Operating Temperature Range', '工作温度'),
    'tolerance': ('Tolerance', 'Frequency Tolerance', 'Frequency Stability',
                  'Normal temperature Frequency Tolerance'),
    'voltage': ('Voltage Rating', 'Rated Voltage', 'Voltage - Supply', 'Voltage-Supply(Max)'),
}
UNITS = {'esr': 'ohm', 'load_capacitance': 'F', 'shunt_capacitance': 'F',
         'motional_capacitance': 'F', 'frequency': 'Hz', 'drive_level': 'W', 'voltage': 'V'}
IDENTITY_KEYS = ('Manufacturer', 'Manufacturer Part', 'Supplier Part', 'Datasheet', 'Driver Circuitry')


def key_token(value):
    return re.sub(r'[\W_]+', '', unicodedata.normalize('NFKC', str(value)).casefold())


def parameter_key(key):
    token = key_token(key)
    for canonical, aliases in ALIASES.items():
        for alias in aliases:
            base = key_token(alias)
            if token in (base, base + 'max', base + 'maximum', base + 'typ', base + 'typical'):
                return canonical
    return None


def quantity(value, unit):
    text = unicodedata.normalize('NFKC', str(value)).strip().replace('μ', 'u').replace('µ', 'u')
    text = text.replace('Ω', 'ohm').replace('Ω', 'ohm')
    units = {'ohm': r'(?:ohms?|R)', 'F': 'F', 'Hz': 'Hz', 'W': 'W', 'V': 'V'}
    match = re.fullmatch(r'([+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)\s*'
                         r'([pnuUmMkKMG]?)\s*' + units[unit], text, re.I)
    if not match:
        return None
    prefix = match[2]
    scale = {'': 1, 'p': 1e-12, 'n': 1e-9, 'u': 1e-6, 'U': 1e-6,
             'm': 1e-3, 'k': 1e3, 'K': 1e3, 'M': 1e6, 'G': 1e9}.get(prefix)
    if scale is None:
        return None
    result = float(match[1]) * scale
    return result if math.isfinite(result) and result >= 0 else None


def parameter_evidence(values, source):
    raw = {key: value for key, value in values.items() if key in IDENTITY_KEYS or parameter_key(key)}
    parameters = {}
    for key, value in raw.items():
        canonical = parameter_key(key)
        if canonical:
            entry = {'source_key': key, 'raw': value}
            if canonical in UNITS:
                entry.update(unit=UNITS[canonical], si_value=quantity(value, UNITS[canonical]))
            parameters.setdefault(canonical, []).append(entry)
    frequencies = {quantity(match.group(), 'Hz') for match in re.finditer(
        r'(?<![\w.])(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?\s*[pnuUmMkKMG]?\s*Hz\b',
        str(values.get('Value', '')), re.I)} - {None}
    if not parameters.get('frequency') and len(frequencies) == 1:
        parameters['frequency'] = [{'source_key': 'Value', 'raw': values['Value'],
                                    'unit': 'Hz', 'si_value': next(iter(frequencies))}]
    return {'component_attributes': raw, 'parameters': parameters, 'parameter_source': source}


def single_parameter(component, key):
    entries = component.get('parameters', {}).get(key, [])
    values = {entry['si_value'] for entry in entries if entry.get('si_value') is not None}
    return next(iter(values)) if len(values) == 1 and len(entries) == sum(entry.get('si_value') is not None for entry in entries) else None


def pierce_screen(frequency, esr, load, shunt=None, gm=2.8e-6):
    if any(value is None or not math.isfinite(value) or value <= 0 for value in (frequency, esr, load, gm)):
        return {'status': 'insufficient_parameters'}
    if shunt is not None and (not math.isfinite(shunt) or shunt < 0):
        return {'status': 'insufficient_parameters'}
    optimistic = shunt is None
    try:
        critical = 4 * esr * (2 * math.pi * frequency)**2 * (load + (shunt or 0))**2
    except OverflowError:
        critical = math.inf
    if not math.isfinite(critical) or critical <= 0 or not math.isfinite(gm / critical):
        return {'status': 'outside_numeric_range', 'frequency_hz': frequency, 'esr_ohm': esr,
                'load_f': load, 'shunt_f': shunt, 'gm_min_s': gm,
                'interpretation': 'Supplied parameters exceed floating-point calculation range; inspect source values and units. No startup conclusion is inferred.'}
    margin = gm / critical
    return {'status': 'below_recommended_margin' if margin < 5 else 'requires_topology_and_drive_review',
            'frequency_hz': frequency, 'esr_ohm': esr, 'load_f': load, 'shunt_f': shunt,
            'gm_min_s': gm, 'gm_critical_s': critical, 'gain_margin': margin,
            'margin_is_optimistic_upper_bound': optimistic,
            'formula': 'gmcrit = 4 * ESR * (2*pi*f)^2 * (CL+C0)^2; margin = gm_min/gmcrit',
            'interpretation': 'C0=0 only gives an optimistic bound when absent. This is a passive Pierce screening calculation, '
                              'not proof of actual startup or drive level; external resistors and actual loading still require review.',
            'authority': 'STM32F405/407 datasheet DS8626 LSE characteristics; ST AN2867 gain-margin section (recommended >=5).'}


def oscillator_evidence(native):
    if not native.get('readable'):
        return {'circuits': [], 'status': 'native circuit unavailable'}
    schematic = native['schematic']
    components = {item['designator']: item for item in schematic['components']}
    pin_nets = {pin: name for name, pins in schematic['nets'].items() for pin in pins}
    component_nets = {}
    for pin, name in pin_nets.items():
        component_nets.setdefault(pin.rsplit('.', 1)[0], set()).add(name)
    circuits = []
    for designator, component in sorted(components.items()):
        identity = ' '.join(str(value or '') for value in (component.get('component_attributes', {}).get('Manufacturer Part'),
                                                          component.get('name'), component.get('value')))
        if 'stm32f405' not in key_token(identity):
            continue
        ground = {pin_nets.get(f'{designator}.{number}') for number in (12, 18, 63)} - {None}
        for mode, numbers in (('LSE', (3, 4)), ('HSE', (5, 6))):
            clock_pins = [f'{designator}.{number}' for number in numbers]
            nodes = {pin_nets[pin] for pin in clock_pins if pin in pin_nets}
            for depth in range(2):
                added = set()
                for reference, nets in component_nets.items():
                    candidate = components.get(reference, {})
                    if nets & nodes and not nets & ground and quantity(candidate.get('value'), 'ohm') is not None:
                        added.update(nets)
                nodes.update(added)
            references = {pin.rsplit('.', 1)[0] for name in nodes for pin in schematic['nets'][name]}
            selected = [components[reference] for reference in sorted(references) if reference in components]
            screens = []
            if mode == 'LSE':
                for candidate in selected:
                    frequency = single_parameter(candidate, 'frequency')
                    if frequency is not None:
                        screens.append({'designator': candidate['designator'],
                                        **pierce_screen(frequency, single_parameter(candidate, 'esr'),
                                                        single_parameter(candidate, 'load_capacitance'),
                                                        single_parameter(candidate, 'shunt_capacitance'))})
            circuits.append({'mcu': designator, 'mode': mode, 'clock_pins': clock_pins,
                             'nodes': {name: schematic['nets'][name] for name in sorted(nodes)},
                             'ground_nodes': sorted(ground), 'components': selected,
                             'component_connections': {reference: {name: [pin for pin in schematic['nets'][name]
                                                                         if pin.rsplit('.', 1)[0] == reference]
                                                                  for name in sorted(component_nets.get(reference, ()))}
                                                       for reference in sorted(references)},
                             'passive_pierce_screening_only': screens})
    return {'circuits': circuits, 'selection': 'Every STM32F405 clock pair by physical package pin; attached components '
            'and up to two series-resistor hops, not the first 180 components in the general layout summary. '
            'Review non-Pierce alternatives using their own conditions, not this screening formula.'}
