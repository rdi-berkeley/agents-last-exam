import json
import zipfile


def replace_receiver(source, destination, silkscreen=None):
    silkscreen = silkscreen or {'attributes': {}, 'records': {}}
    receiver_ids = {'0bea2213989945d8', '566191447832cea7'}
    device = '1690000000000002'
    symbol = '1690000000000001'
    decoder = json.JSONDecoder()
    changed_components = set()
    changed_attributes = set()
    changed_silk_attributes = set()
    changed_silk_records = set()
    with zipfile.ZipFile(source) as original, zipfile.ZipFile(destination, 'w', compression=zipfile.ZIP_DEFLATED) as target:
        for member in original.infolist():
            data = original.read(member)
            if member.filename.endswith('.epru'):
                lines = []
                document_type = None
                document_id = None
                for line in data.decode('utf-8-sig').splitlines():
                    if '||' not in line:
                        lines.append(line)
                        continue
                    outer, inner = line.split('||', 1)
                    header = json.loads(outer)
                    try:
                        value, end = decoder.raw_decode(inner.strip())
                    except json.JSONDecodeError:
                        lines.append(line)
                        continue
                    changed = False
                    if header['type'] in ('DOCHEAD', 'DOCTYPE') and isinstance(value, dict):
                        document_type = value.get('docType')
                        document_id = value.get('uuid')
                    if header['type'] == 'COMPONENT' and header.get('id') in receiver_ids:
                        if 'partId' in value:
                            value['partId'] = 'AO3400A.1'
                        value.setdefault('attrs', {})['DeviceName'] = json.dumps({'name': 'AO3400A', 'source': '', 'uuid': device})
                        changed_components.add(header['id'])
                        changed = True
                    elif header['type'] == 'ATTR' and isinstance(value, dict) and value.get('parentId') in receiver_ids:
                        updates = {'Device': device, 'Symbol': symbol, 'Name': 'AO3400A'}
                        if value.get('key') in updates:
                            value['value'] = updates[value['key']]
                            changed_attributes.add((value['parentId'], value['key']))
                            changed = True
                    if document_type == 'PCB' and header['type'] == 'ATTR' and header.get('id') in silkscreen['attributes']:
                        value.update(silkscreen['attributes'][header['id']])
                        changed_silk_attributes.add(header['id'])
                        changed = True
                    record_key = header['type'] + ':' + str(header.get('id'))
                    overrides = silkscreen.get('records', {}).get(document_id, {})
                    if document_type == 'FOOTPRINT' and record_key in overrides:
                        if header['type'] not in ('POLY', 'FILL') or not isinstance(value, dict) or value.get('layerId') != 3:
                            raise RuntimeError('Silkscreen override targets a non-silkscreen primitive')
                        if overrides[record_key] is None:
                            value = ''
                        else:
                            value.update(overrides[record_key])
                        changed_silk_records.add((document_id, record_key))
                        changed = True
                    lines.append(outer + '||' + json.dumps(value, ensure_ascii=False, separators=(',', ':')) + inner.strip()[end:] if changed else line)
                data = ('\n'.join(lines) + '\n').encode('utf-8')
            target.writestr(member, data)
    if changed_components != receiver_ids or not all((identifier, 'Device') in changed_attributes for identifier in receiver_ids):
        raise RuntimeError('Receiver substitution did not update both native schematic and PCB instances')
    expected_records = {(identifier, key) for identifier, values in silkscreen.get('records', {}).items() for key in values}
    if changed_silk_attributes != set(silkscreen['attributes']) or changed_silk_records != expected_records:
        raise RuntimeError('Silkscreen adjustments did not match every requested native primitive')
