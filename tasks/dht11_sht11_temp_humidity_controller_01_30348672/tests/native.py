import base64
import collections
import gzip
import json
import math
import re
import sqlite3
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from contracts import InvalidCandidate


MIL = 0.0254


def history_records(text):
    decoder = json.JSONDecoder()
    for line in text.splitlines():
        line = line.strip()
        if not line or line == '|':
            continue
        header, position = decoder.raw_decode(line)
        if line[position:position + 2] != "||":
            raise RuntimeError("Unsupported native history record representation")
        remainder = line[position + 2:]
        payload = None if remainder in {"", "|"} else decoder.raw_decode(remainder)[0]
        yield header, payload


def apply_history(text, documents, heads):
    active = None
    for header, payload in history_records(text):
        if header['type'] == 'EDIT_HEAD':
            continue
        if header['type'] == 'DOCHEAD':
            active = payload['uuid'] if payload is not None else header.get('id')
            if not active:
                raise InvalidCandidate('Native DOCHEAD has no document identity')
            documents.setdefault(active, {})
            if payload is None:
                heads.pop(active, None)
            else:
                heads[active] = payload
        elif active is None:
            raise InvalidCandidate('Native record lacks a document')
        else:
            identifier = header.get('id', header['type'])
            if payload is None:
                documents[active].pop(identifier, None)
            else:
                documents[active][identifier] = {'type': header['type'], 'data': payload}


def read_native(path):
    connection = sqlite3.connect(f"file:{Path(path).resolve()}?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    try:
        if connection.execute("PRAGMA quick_check").fetchone()[0] != "ok":
            raise InvalidCandidate("Native project database is corrupt")
        tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if not {"projects", "branches", "history_data"} <= tables:
            raise InvalidCandidate("Not an EasyEDA Pro project database")
        projects = list(connection.execute("SELECT * FROM projects"))
        if len(projects) != 1:
            raise InvalidCandidate("Project database does not identify one project")
        project = projects[0]
        branch = connection.execute("SELECT * FROM branches WHERE uuid=?", [project["branch_uuid"]]).fetchone()
        if not branch or not re.fullmatch(r"[0-9a-fA-F]+", branch["uuid"]):
            raise InvalidCandidate("Project current branch is absent")
        table = "project_history_" + branch["uuid"]
        if table not in tables:
            raise InvalidCandidate("Current branch history is absent")
        index = {row["uuid"]: dict(row) for row in connection.execute(f'SELECT * FROM "{table}"')}
        lineage, seen = [], set()
        current = branch["history_uuid"]
        while current:
            if current in seen or current not in index:
                raise InvalidCandidate("Broken or cyclic native history")
            seen.add(current)
            row = index[current]
            lineage.append(row)
            current = row["parent"]
        if not lineage:
            raise InvalidCandidate("Empty native design history")
        documents, heads = {}, {}
        for row in reversed(lineage):
            fragments = list(connection.execute("SELECT uuid,dataStr FROM history_data WHERE history_uuid=? ORDER BY id", [row["uuid"]]))
            if not fragments:
                raise InvalidCandidate("Native design history fragment is absent")
            for fragment in fragments:
                try:
                    compressed = AESGCM(bytes.fromhex(row["key"])).decrypt(
                        bytes.fromhex(row["uuid"]), base64.b64decode(fragment["dataStr"], validate=True), None)
                    text = gzip.decompress(compressed).decode("utf-8")
                except (InvalidTag, ValueError, gzip.BadGzipFile, UnicodeDecodeError) as error:
                    raise InvalidCandidate("Native history payload is corrupt") from error
                apply_history(text, documents, heads)
        return {"heads": heads, "state": {identifier: document for identifier, document in documents.items() if identifier in heads},
                "history_entries": len(lineage)}
    except sqlite3.DatabaseError as error:
        if getattr(error, "sqlite_errorname", "") in {"SQLITE_CORRUPT", "SQLITE_NOTADB"}:
            raise InvalidCandidate("Unreadable native project database") from error
        raise
    finally:
        connection.close()


def of_type(document, kind):
    return {identifier: record["data"] for identifier, record in document.items() if record["type"] == kind}


def select_document(native, kind):
    selected = [identifier for identifier, head in native["heads"].items()
                if head["docType"] == kind and 'META' in native['state'][identifier]]
    if len(selected) != 1:
        raise InvalidCandidate(f"Expected a single {kind} document, found {len(selected)}")
    return selected[0], native["state"][selected[0]]


def schematic_pages(native):
    _, board = select_document(native, "PCB")
    owner = board['META']['data'].get('board')
    schematics = [identifier for identifier, head in native['heads'].items()
                  if head['docType'] == 'SCH' and owner
                  and native['state'][identifier].get('META', {}).get('data', {}).get('board') == owner]
    if len(schematics) != 1:
        raise InvalidCandidate('PCB must identify one associated schematic')
    pages = []
    for identifier, head in native['heads'].items():
        if head['docType'] != 'SCH_PAGE':
            continue
        document = native['state'][identifier]
        metadata = document.get('META', {}).get('data', {})
        if not metadata.get('schematic'):
            raise InvalidCandidate('Schematic page has no schematic association')
        if metadata['schematic'] == schematics[0]:
            pages.append((identifier, document))
    if not pages:
        raise InvalidCandidate('PCB-associated schematic has no pages')
    return schematics[0], sorted(pages)


def attributes(document):
    result = collections.defaultdict(dict)
    for item in of_type(document, "ATTR").values():
        result[item.get("parentId", "")][item["key"]] = item["value"]
    return result


def merge_schematic_component(result, refdes, component):
    parts = component.get('part_ids', [component.get('partId')])
    if refdes not in result:
        result[refdes] = {**component, 'part_ids': list(parts)}
        return
    previous = result[refdes]
    matching = all(previous['properties'].get(key) == component['properties'].get(key)
                   for key in ('Device', 'Symbol', 'Footprint', 'Value'))
    if not matching or not all(parts) or set(parts) & set(previous['part_ids']):
        raise InvalidCandidate(f'Duplicate or inconsistent component designator {refdes}')
    previous['part_ids'].extend(parts)


def components(native, document, schematic=False):
    attrs = attributes(document)
    result = {}
    for identifier, item in of_type(document, "COMPONENT").items():
        own = attrs[identifier]
        refdes = own.get("Designator")
        if not refdes:
            continue
        device = own.get("Device")
        inherited = {}
        if device:
            if device not in native["state"]:
                raise InvalidCandidate(f"Missing embedded device for {refdes}")
            inherited = native["state"][device].get("META", {}).get("data", {}).get("attributes", {})
        effective = {**inherited, **{key: value for key, value in own.items() if value is not None}}
        component = {"id": identifier, **item, "properties": effective}
        if schematic:
            merge_schematic_component(result, refdes, component)
        elif refdes in result:
            raise InvalidCandidate(f"Duplicate component designator {refdes}")
        else:
            result[refdes] = component
    return result


def transform(component, horizontal, vertical):
    angle = math.radians(component.get("angle", component.get("rotation", 0)))
    if component.get("layerId") == 2:
        vertical = -vertical
    return ((component["x"] + horizontal * math.cos(angle) - vertical * math.sin(angle)) * MIL,
            (component["y"] + horizontal * math.sin(angle) + vertical * math.cos(angle)) * MIL)


def board_facts(native):
    identifier, document = select_document(native, "PCB")
    items = components(native, document)
    names = {item["id"]: refdes for refdes, item in items.items()}
    pin_nets = {}
    pad_nets = {}
    for key, value in of_type(document, "PAD_NET").items():
        fields = json.loads(key)
        refdes = names.get(fields[1])
        if refdes:
            pin = f"{refdes}.{fields[2]}"
            net = value["padNet"]
            if pin in pin_nets and pin_nets[pin] != net:
                raise InvalidCandidate(f"Duplicate pads for {pin} have conflicting nets")
            pin_nets[pin] = net
            pad_nets[(fields[1], fields[3])] = net
    pads = []
    for refdes, component in items.items():
        footprint = component["properties"].get("Footprint")
        if footprint not in native["state"]:
            raise InvalidCandidate(f"Missing embedded footprint for {refdes}")
        library = native["state"][footprint]
        component["footprint_name"] = library.get("META", {}).get("data", {}).get("title", "")
        component["position_mm"] = [component["x"] * MIL, component["y"] * MIL]
        for pad_id, pad in of_type(library, "PAD").items():
            position = transform(component, pad["centerX"], pad["centerY"])
            pads.append({"refdes": refdes, "pin": str(pad["num"]), "position_mm": position,
                         "net": pad_nets.get((component["id"], pad_id), ""), "local": pad,
                         "component_layer": component["layerId"], "component_angle": component["angle"]})
    for pad_id, pad in of_type(document, "PAD").items():
        pads.append({"refdes": "@pcb", "pin": pad_id, "native_id": pad_id,
                     "position_mm": (pad["centerX"] * MIL, pad["centerY"] * MIL),
                     "net": pad.get("netName", ""), "local": pad,
                     "component_layer": pad["layerId"], "component_angle": 0,
                     "standalone": True})
    return {"uuid": identifier, "components": items, "pins": pin_nets, "pads": pads,
            "tracks": list(of_type(document, "LINE").values()),
            "arcs": list(of_type(document, "ARC").values()),
            "solid_fills": list(of_type(document, "FILL").values()),
            "vias": list(of_type(document, "VIA").values()),
            "outlines": [{**record['data'], 'primitive': record['type']} for record in document.values()
                         if record['type'] in {'LINE', 'POLY', 'ARC', 'R', 'CIRCLE', 'FILL'}
                         and record['data'].get('layerId') == 11],
            "pours": of_type(document, "POUR"), "filled": of_type(document, "POURED"),
            "layers": of_type(document, "LAYER"), "stackup": of_type(document, "LAYER_PHYS"),
            "rules": of_type(document, "RULE"), "strings": list(of_type(document, "STRING").values()),
            "attributes": list(of_type(document, "ATTR").values())}


def schematic_facts(native):
    schematic_uuid, pages = schematic_pages(native)
    mounted = {}
    parents = {}

    def find(node):
        parents.setdefault(node, node)
        if parents[node] != node:
            parents[node] = find(parents[node])
        return parents[node]

    def join(first, second):
        parents[find(first)] = find(second)

    def on_segment(point, segment):
        horizontal, vertical = point
        start_x, start_y, end_x, end_y = segment
        return (min(start_x, end_x) - 1e-6 <= horizontal <= max(start_x, end_x) + 1e-6
                and min(start_y, end_y) - 1e-6 <= vertical <= max(start_y, end_y) + 1e-6
                and abs((horizontal - start_x) * (end_y - start_y)
                        - (vertical - start_y) * (end_x - start_x)) < 1e-5)

    pin_nodes = {}
    unconnected = set()
    for page_uuid, document in pages:
        attrs = attributes(document)
        for refdes, component in components(native, document, schematic=True).items():
            merge_schematic_component(mounted, refdes, {**component, 'page_uuid': page_uuid})
        wires = of_type(document, "WIRE")
        segments, points = [], []
        for line in of_type(document, "LINE").values():
            group = line.get("lineGroup")
            if group not in wires:
                continue
            node = f"{page_uuid}:wire:{group}"
            coords = (line["startX"], line["startY"], line["endX"], line["endY"])
            segments.append((node, coords))
            net = attrs[group].get("NET")
            if net:
                join(node, "name:" + net)
        for component_id, component in of_type(document, "COMPONENT").items():
            properties = attrs[component_id]
            symbol_id = properties.get("Symbol")
            if symbol_id not in native["state"]:
                raise InvalidCandidate("Schematic symbol library is absent")
            symbol = native["state"][symbol_id]
            pin_attributes = attributes(symbol)
            angle = math.radians(-component.get("rotation", 0))
            for pin_id, pin in of_type(symbol, "PIN").items():
                if pin.get("partId") != component.get("partId"):
                    continue
                horizontal = -pin["x"] if component.get("isMirror") else pin["x"]
                vertical = pin["y"]
                point = (round(component["x"] + horizontal * math.cos(angle) - vertical * math.sin(angle), 6),
                         round(component["y"] + horizontal * math.sin(angle) + vertical * math.cos(angle), 6))
                node = f"{page_uuid}:point:{point}"
                points.append((node, point))
                refdes = properties.get("Designator")
                if refdes:
                    effective_pin = {**pin_attributes[pin_id], **attrs[component_id + "-" + pin_id]}
                    number = pin_attributes[pin_id].get("Pin Number")
                    if number is None:
                        raise InvalidCandidate(f"Missing symbol pin number on {refdes}")
                    endpoint = f"{refdes}.{number}"
                    if endpoint in pin_nodes:
                        join(node, pin_nodes[endpoint])
                    if effective_pin.get("NO_CONNECT") == "yes":
                        unconnected.add(endpoint)
                    pin_nodes[endpoint] = node
                if properties.get("Global Net Name"):
                    join(node, "name:" + properties["Global Net Name"])
        for node, coords in segments:
            points.extend([(node, coords[:2]), (node, coords[2:])])
        for node, point in points:
            for segment_node, coords in segments:
                if on_segment(point, coords):
                    join(node, segment_node)
    labels = collections.defaultdict(set)
    for node in list(parents):
        if node.startswith("name:"):
            labels[find(node)].add(node[5:])
    group_sizes = collections.Counter(find(node) for node in pin_nodes.values())
    pins = {}
    floating, flagged_connected = [], []
    for endpoint, node in pin_nodes.items():
        group = find(node)
        group_labels = labels[group]
        if endpoint in unconnected:
            if group_labels or group_sizes[group] > 1:
                flagged_connected.append(endpoint)
            pins[endpoint] = "NC"
        elif group_labels or group_sizes[group] > 1:
            pins[endpoint] = sorted(group_labels)[0] if group_labels else group
        else:
            pins[endpoint] = ""
            floating.append(endpoint)
    return {"uuid": pages[0][0], "schematic_uuid": schematic_uuid,
            "page_uuids": [identifier for identifier, _ in pages], "components": mounted, "pins": pins,
            "no_connect": sorted(unconnected), "floating": sorted(floating),
            "flagged_connected": sorted(flagged_connected),
            "merged_net_labels": [sorted(names) for names in labels.values() if len(names) > 1]}
