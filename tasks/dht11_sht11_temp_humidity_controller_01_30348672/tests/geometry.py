import collections
import math

from shapely import affinity
from shapely.geometry import GeometryCollection, LineString, Point, Polygon, box
from shapely.ops import unary_union

from native import MIL


GEOMETRY_EPSILON = 0.0001


def arc_points(start, finish, sweep, scale):
    delta_x, delta_y = finish[0] - start[0], finish[1] - start[1]
    angle = math.radians(sweep)
    chord = math.hypot(delta_x, delta_y)
    if abs(angle) < 1e-10 or chord < 1e-10:
        return [finish]
    offset = chord / (2 * math.tan(angle / 2))
    center = ((start[0] + finish[0]) / 2 - delta_y * offset / chord,
              (start[1] + finish[1]) / 2 + delta_x * offset / chord)
    radius = math.hypot(start[0] - center[0], start[1] - center[1])
    initial = math.atan2(start[1] - center[1], start[0] - center[0])
    steps = max(2, math.ceil(abs(angle) / max(0.005, 2 * math.acos(max(-1, 1 - 0.0005 / max(radius * scale, 0.0005))))))
    return [(center[0] + radius * math.cos(initial + angle * index / steps),
             center[1] + radius * math.sin(initial + angle * index / steps)) for index in range(1, steps + 1)]


def path_geometry(path, scale=MIL, filled=False, width=0):
    if not path:
        return GeometryCollection()
    if isinstance(path[0], list):
        result = GeometryCollection()
        for child in path:
            shape = path_geometry(child, scale, filled, width)
            result = result.symmetric_difference(shape) if filled else result.union(shape)
        return result
    if path[0] == "CIRCLE":
        shape = Point(path[1] * scale, path[2] * scale).buffer(path[3] * scale, resolution=128)
        return shape if filled else shape.boundary.buffer(max(width * scale / 2, 1e-8))
    if path[0] == "R":
        left, top, horizontal, vertical, angle, radius = path[1:7]
        shape = box(left * scale, (top - vertical) * scale, (left + horizontal) * scale, top * scale)
        if radius:
            shape = shape.buffer(-radius * scale).buffer(radius * scale, resolution=64)
        shape = affinity.rotate(shape, angle, origin=(left * scale, top * scale))
        return shape if filled else shape.boundary.buffer(max(width * scale / 2, 1e-8))
    if not isinstance(path[0], (int, float)) or len(path) < 2:
        raise RuntimeError(f"Unsupported native geometric path command {path[0]!r}")
    points = [(path[0], path[1])]
    index = 2
    while index < len(path):
        command = path[index]
        if command == "L":
            index += 1
        elif command == "ARC":
            sweep = path[index + 1]
            finish = (path[index + 2], path[index + 3])
            points.extend(arc_points(points[-1], finish, sweep, scale))
            index += 4
        elif isinstance(command, (int, float)):
            points.append((command, path[index + 1]))
            index += 2
        else:
            raise RuntimeError(f"Unsupported native path operation {command!r}")
    points = [(horizontal * scale, vertical * scale) for horizontal, vertical in points]
    if len(points) < 2:
        return GeometryCollection()
    if filled:
        return Polygon(points).buffer(0)
    return LineString(points).buffer(width * scale / 2, resolution=32)


def pad_hole_geometry(pad):
    source = pad['local']
    hole = source.get('hole')
    if source['layerId'] != 12 or not isinstance(hole, dict):
        return GeometryCollection()
    width = float(hole.get('width') or 0) * MIL
    height = float(hole.get('height') or hole.get('width') or 0) * MIL
    if min(width, height) <= 0:
        return GeometryCollection()
    if hole['holeType'] == 'ROUND':
        geometry = Point(0, 0).buffer(width / 2, resolution=128)
    elif hole['holeType'] == 'SLOT':
        geometry = LineString([(-max(0, width-height)/2, -max(0, height-width)/2),
                               (max(0, width-height)/2, max(0, height-width)/2)]).buffer(min(width, height)/2, resolution=128)
    else:
        raise ValueError(f"Unsupported native hole geometry {hole['holeType']}")
    return place_pad_geometry(geometry, pad)


def place_pad_geometry(geometry, pad):
    angle = pad['local'].get('padAngle', 0)
    if pad['component_layer'] == 2 and not pad.get('standalone'):
        geometry = affinity.scale(geometry, 1, -1, origin=(0, 0))
        angle = -angle
    geometry = affinity.rotate(geometry, angle + pad['component_angle'], origin=(0, 0))
    return affinity.translate(geometry, *pad['position_mm'])


def pad_geometry(pad):
    source = pad["local"]
    shape = source["defaultPad"]
    kind = shape["padType"]
    width, height = float(shape.get('width') or 0) * MIL, float(shape.get('height') or 0) * MIL
    if kind == "ELLIPSE":
        geometry = affinity.scale(Point(0, 0).buffer(1, resolution=128), width / 2, height / 2)
    elif kind == "RECT":
        geometry = box(-width / 2, -height / 2, width / 2, height / 2)
        radius = shape.get("radius", 0) * MIL
        if radius:
            geometry = geometry.buffer(-radius).buffer(radius, resolution=64)
    elif kind == "OVAL":
        radius = min(width, height) / 2
        geometry = LineString([(-max(0, width - height) / 2, -max(0, height - width) / 2),
                               (max(0, width - height) / 2, max(0, height - width) / 2)]).buffer(radius, resolution=128)
    elif kind == "POLYGON":
        geometry = path_geometry(shape["path"], filled=True)
    else:
        raise RuntimeError(f"Unsupported native pad geometry {kind}")
    geometry = affinity.translate(geometry, source.get("padOffsetX", 0) * MIL, source.get("padOffsetY", 0) * MIL)
    geometry = place_pad_geometry(geometry, pad)
    if source.get('plated') is False:
        geometry = geometry.difference(pad_hole_geometry(pad))
    return geometry


def arc_sweep(track):
    return float(track['arcAngle'] if 'arcAngle' in track else track['angle'])


def copper_shapes(board):
    shapes = []
    for pad in board["pads"]:
        net = pad["net"]
        if not net:
            net = f"unconnected:{pad['refdes']}.{pad['pin']}"
        local = pad["local"]
        layers = [1, 2] if local["layerId"] == 12 else [pad["component_layer"]]
        shape = pad_geometry(pad)
        if shape.is_empty:
            continue
        for layer in layers:
            shapes.append({"net": net, "layer": layer, "kind": "pad", "shape": shape,
                           "pin": f"{pad['refdes']}.{pad['pin']}", "plated": bool(local.get("hole") and local.get("plated")),
                           "position": pad["position_mm"]})
    for track in board["tracks"]:
        if track["layerId"] not in {1, 2}:
            continue
        shape = LineString([(track["startX"] * MIL, track["startY"] * MIL),
                            (track["endX"] * MIL, track["endY"] * MIL)]).buffer(track["width"] * MIL / 2, resolution=32)
        shapes.append({"net": track["netName"], "layer": track["layerId"], "kind": "track", "shape": shape})
    for track in board["arcs"]:
        if track["layerId"] not in {1, 2}:
            continue
        path = [track["startX"], track["startY"], "ARC", arc_sweep(track), track["endX"], track["endY"]]
        shape = path_geometry(path, width=track["width"])
        shapes.append({"net": track["netName"], "layer": track["layerId"], "kind": "track", "shape": shape})
    for index, via in enumerate(board["vias"]):
        position = (via["centerX"] * MIL, via["centerY"] * MIL)
        for layer in [1, 2]:
            shapes.append({"net": via["netName"], "layer": layer, "kind": "via",
                           "shape": Point(position).buffer(via["viaDiameter"] * MIL / 2, resolution=64),
                           "pin": f"via:{index}", "plated": True, "position": position})
    for identifier, pour in board["pours"].items():
        key = '["POURED","' + identifier + '"]'
        data = board["filled"].get(key, {})
        for fragment in data.get("pourFill", []):
            shape = path_geometry(fragment["path"], MIL * 10, fragment["fill"], fragment["strokeWidth"])
            if not shape.is_empty:
                shapes.append({"net": pour["netName"], "layer": pour["layerId"], "kind": "pour", "shape": shape})
    for fill in board.get('solid_fills', []):
        if fill['layerId'] in {1, 2}:
            shape = path_geometry(fill['path'], filled=True)
            shapes.append({'net': fill['netName'], 'layer': fill['layerId'], 'kind': 'pour', 'shape': shape})
    return shapes


def copper_audit(board, shapes=None):
    if shapes is None:
        shapes = copper_shapes(board)
    groups = collections.defaultdict(list)
    for item in shapes:
        groups[(item["layer"], item["net"], item["kind"])].append(item["shape"])
    unions = {key: unary_union(values) for key, values in groups.items()}
    contact_nets = {net for pin, net in board["pins"].items()
                    if pin.split(".")[0] in {"H1", "H3", "H4", "H5"} and net}
    violations = []
    minimum_contact = math.inf
    grouped = list(unions.items())
    for index, (first_key, first_shape) in enumerate(grouped):
        layer, net, kind = first_key
        for second_key, second_shape in grouped[index + 1:]:
            other_layer, other_net, other_kind = second_key
            if layer != other_layer or net == other_net:
                continue
            distance = first_shape.distance(second_shape)
            contact_pair = (net in contact_nets) != (other_net in contact_nets)
            if contact_pair:
                minimum_contact = min(minimum_contact, distance)
            threshold = 0.102 if kind == other_kind == "track" else 0.152 if {kind, other_kind} == {"track", "pad"} else 0
            if contact_pair:
                threshold = 0.2
            short = distance == 0 and first_shape.intersection(second_shape).area > GEOMETRY_EPSILON**2
            if short or distance + GEOMETRY_EPSILON < threshold:
                violations.append({"layer": layer, "nets": [net, other_net], "types": [kind, other_kind],
                                   "distance_mm": distance, "required_mm": threshold})
    nets = collections.defaultdict(lambda: collections.defaultdict(list))
    for item in shapes:
        nets[item["net"]][item["layer"]].append(item["shape"])
    opens = []
    for net, layers in nets.items():
        if net.startswith("unconnected:"):
            continue
        islands, nodes = {}, {}
        for layer, values in layers.items():
            merged = unary_union(values).buffer(GEOMETRY_EPSILON)
            members = list(merged.geoms) if hasattr(merged, "geoms") else [merged]
            for index, island in enumerate(members):
                key = (layer, index)
                islands[key] = island
                nodes[key] = key

        def find(key):
            while nodes[key] != key:
                nodes[key] = nodes[nodes[key]]
                key = nodes[key]
            return key

        bridges = collections.defaultdict(list)
        pins = collections.defaultdict(list)
        for item in shapes:
            if item["net"] != net or "pin" not in item:
                continue
            for key, island in islands.items():
                if key[0] == item["layer"] and island.intersects(item["shape"]):
                    pins[item["pin"]].append(key)
                    if item["plated"]:
                        bridges[item["pin"]].append(key)
        for values in bridges.values():
            for key in values[1:]:
                nodes[find(key)] = find(values[0])
        roots = {find(key) for pin, values in pins.items() if not pin.startswith("via:") for key in values}
        if len(roots) > 1:
            opens.append({"net": net, "disconnected_terminal_groups": len(roots)})
    return {"clearance_violations": violations, "opens": opens,
            "minimum_contact_clearance_mm": None if math.isinf(minimum_contact) else minimum_contact,
            "shape_count": len(shapes)}, shapes
