import copy
import json
import zipfile


CRYSTAL = {
    'Manufacturer': 'Abracon', 'Manufacturer Part': 'ABS07W-32.768KHZ-D-2-T',
    'Supplier Part': '', 'Supplier': '', 'LCSC Part Name': '', 'JLCPCB Part Class': '',
    'Datasheet': 'https://abracon.com/Resonators/ABS07W.pdf',
    'Value': '32.768kHz', 'Name': '={Value}', 'Frequency': '32.768kHz',
    'Load Capacitance': '3pF', 'Equivalent Series Resistance(ESR)': '55kΩ',
    'Shunt Capacitance(C0) Max': '1.3pF', 'Drive Level(Max)': '0.5uW',
    'Operating Temperature': '-40°C to +85°C', 'Frequency Tolerance': '±20ppm',
    'Description': '32.768kHz; CL=3pF; ESR<=55kOhm over -40..85C; C0<=1.3pF; drive<=0.5uW; qualified stock part',
}
CAPACITOR = {
    'Manufacturer': '', 'Manufacturer Part': '', 'Supplier Part': '', 'Supplier': '',
    'LCSC Part Name': '', 'JLCPCB Part Class': '', 'Datasheet': '',
    'Value': '1pF', 'Name': '={Value}', 'Tolerance': '±0.1pF',
    'Voltage Rating': '50V', 'Temperature Coefficient': 'C0G',
    'Description': '1pF ±0.1pF 50V C0G 0603 local component',
}


HSE_CRYSTAL = {
    'Manufacturer': 'Abracon', 'Manufacturer Part': 'ABM8W-12.0000MHZ-4-R40-D2X-T3',
    'Supplier Part': '', 'Supplier': '', 'LCSC Part Name': '', 'JLCPCB Part Class': '',
    'Datasheet': 'https://abracon.com/Resonators/ABM8W.pdf',
    'Value': '12MHz', 'Name': '={Value}', 'Frequency': '12MHz',
    'Load Capacitance': '4pF', 'Equivalent Series Resistance(ESR)': '40Ω',
    'Shunt Capacitance(C0) Max': '2pF', 'Drive Level(Max)': '100uW',
    'Operating Temperature': '-40°C to +85°C', 'Frequency Tolerance': '±20ppm',
    'Normal temperature Frequency Tolerance': '±20ppm', 'Frequency Stability': '±20ppm',
    'Description': '12MHz; CL=4pF; custom R40 ESR<=40Ohm; C0<=2pF; drive<=100uW; manufacturer ordering specification',
}
HSE_CAPACITOR = dict(CAPACITOR, Value='3pF', Description='3pF ±0.1pF 50V C0G 0603 local component')


def correct_rtc(source, destination):
    decoder = json.JSONDecoder()
    changed = set()
    replacements = {'X2': ('26367e5ffd6e8bba', '1690000000000030', CRYSTAL),
                    'C24': ('6eb7a27745004083', '1690000000000031', CAPACITOR),
                    'C27': ('6eb7a27745004083', '1690000000000031', CAPACITOR),
                    'X1': ('f33738b33dd919db', '1690000000000032', HSE_CRYSTAL),
                    'C22': ('6eb7a27745004083', '1690000000000033', HSE_CAPACITOR),
                    'C23': ('6eb7a27745004083', '1690000000000033', HSE_CAPACITOR)}
    with zipfile.ZipFile(source) as original, zipfile.ZipFile(destination, 'w', compression=zipfile.ZIP_DEFLATED) as target:
        for member in original.infolist():
            data = original.read(member)
            if member.filename.endswith('.epru'):
                sections = []
                current = []
                for line in data.decode('utf-8-sig').splitlines():
                    if not line.strip():
                        continue
                    outer, inner = line.split('||', 1)
                    header = json.loads(outer)
                    text = inner.strip()
                    value = None if text in ('', '|', '""', '""|') else decoder.raw_decode(text)[0]
                    if header['type'] in ('DOCHEAD', 'DOCTYPE', 'EDIT_HEAD') and current:
                        sections.append(current)
                        current = []
                    current.append((header, value))
                if current:
                    sections.append(current)
                devices = {section[0][1]['uuid']: section for section in sections
                           if isinstance(section[0][1], dict) and section[0][1].get('docType') == 'DEVICE'}
                created = set()
                new_sections = []
                for old, new, updates in replacements.values():
                    if new in created:
                        continue
                    created.add(new)
                    section = copy.deepcopy(devices[old])
                    section[0][1]['uuid'] = new
                    for header, value in section:
                        if header['type'] == 'META':
                            value.pop('source', None)
                            value.pop('images', None)
                            value['attributes'].update(updates)
                            value['title'] = updates.get('Manufacturer Part') or updates['Description']
                    new_sections.append(section)
                for section in sections:
                    head = section[0][1]
                    kind = head.get('docType') if isinstance(head, dict) else None
                    if kind not in ('SCH_PAGE', 'PCB'):
                        continue
                    designators = {value['parentId']: value['value'] for header, value in section
                                   if header['type'] == 'ATTR' and isinstance(value, dict) and value.get('key') == 'Designator'}
                    removed = {identifier for identifier, reference in designators.items() if reference in ('R17', 'R18')}
                    rewritten = []
                    for header, value in section:
                        parent = value.get('parentId') if isinstance(value, dict) else None
                        if (header['type'] == 'COMPONENT' and header.get('id') in removed) or parent in removed:
                            changed.add((kind, designators.get(header.get('id') if header['type'] == 'COMPONENT' else parent)))
                            continue
                        if header['type'] == 'PAD_NET' and json.loads(header['id'])[1] in removed:
                            continue
                        identifier = header.get('id') if header['type'] == 'COMPONENT' else parent
                        reference = designators.get(identifier)
                        if reference in replacements:
                            old, new, updates = replacements[reference]
                            if header['type'] == 'COMPONENT':
                                value.setdefault('attrs', {})['DeviceName'] = json.dumps({
                                    'name': updates.get('Manufacturer Part') or updates['Description'], 'source': '', 'uuid': new})
                                for key in set(value['attrs']) & updates.keys():
                                    value['attrs'][key] = updates[key]
                            if header['type'] == 'ATTR':
                                if value['key'] == 'Device':
                                    value['value'] = new
                                    changed.add((kind, reference))
                                elif value['key'] in updates:
                                    value['value'] = updates[value['key']]
                        rewritten.append((header, value))
                    section[:] = rewritten
                data = ('\n'.join(json.dumps(header, separators=(',', ':')) + '||' +
                                  json.dumps(value if value is not None else '', ensure_ascii=False, separators=(',', ':')) + '|'
                                  for section in sections + new_sections for header, value in section) + '\n').encode('utf-8')
            target.writestr(member, data)
    expected = {(kind, reference) for kind in ('SCH_PAGE', 'PCB') for reference in (*replacements, 'R17', 'R18')}
    if changed != expected:
        raise RuntimeError(f'Oscillator correction did not update exactly the intended native instances: {changed}')
