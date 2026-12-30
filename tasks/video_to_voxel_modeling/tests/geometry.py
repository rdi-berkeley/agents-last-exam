from typing import Dict, Optional, Set, Tuple


EXACT_GEOMETRY_PROPERTIES = {"north", "east", "south", "west", "up", "down", "shape", "snowy", "geometry"}

Pos = Tuple[int, int, int]

class Rejected(Exception):
    pass

def parse_state(text: str) -> Tuple[str, Dict[str, str]]:
    text = text.strip()
    name, props = text, {}
    if "[" in text:
        if not text.endswith("]"):
            raise Rejected("malformed block state %r" % text)
        name, inner = text[:-1].split("[", 1)
        for part in inner.split(","):
            if part.strip():
                if "=" not in part:
                    raise Rejected("malformed block state %r" % text)
                key, value = part.split("=", 1)
                props[key.strip()] = value.strip()
    name = name.strip()
    if name.startswith("minecraft:"):
        name = name[len("minecraft:"):]
    return name, props

def format_state(name: str, props: Dict[str, str]) -> str:
    return name + ("[%s]" % ",".join("%s=%s" % item for item in sorted(props.items()))
                   if props else "")

def canonical(text: str, defaults: Dict[str, Dict[str, str]]) -> str:
    name, props = parse_state(text)
    merged = dict(defaults.get(name, {}))
    merged.update(props)
    return format_state(name, merged)

def constrained_alternatives(reference: Dict[Pos, str], accepted: Dict[str, list],
                             defaults: Dict[str, Dict[str, str]]) -> Dict[Pos, Set[str]]:
    result = {}
    for location, states in accepted.items():
        pos = tuple(map(int, location.split(",")))
        reference_name, reference_props = parse_state(reference[pos])
        allowed = set()
        for state in states:
            name, props = parse_state(state)
            if name != reference_name:
                continue
            if name.endswith("_door"):
                # The reference pairs agree. Bind each half to that shared door
                # state so hidden-face alternatives cannot contradict its mate.
                props = {**defaults.get(name, {}), **props}
                if any(props.get(key) != reference_props.get(key)
                       for key in ("facing", "half", "hinge", "open")):
                    continue
            if "waterlogged" in defaults.get(name, {}):
                props.setdefault("waterlogged", defaults[name]["waterlogged"])
            if props.get("waterlogged") != reference_props.get("waterlogged"):
                continue
            for key in EXACT_GEOMETRY_PROPERTIES & reference_props.keys():
                props.setdefault(key, reference_props[key])
            if any(props.get(key) != reference_props.get(key) for key in EXACT_GEOMETRY_PROPERTIES):
                continue
            allowed.add(format_state(name, props))
        result[pos] = allowed
    return result

STAIR_GEOMETRY = {
    "east,bottom,inner_left": "inner:0:270",
    "east,bottom,inner_right": "inner:0:0",
    "east,bottom,outer_left": "outer:0:270",
    "east,bottom,outer_right": "outer:0:0",
    "east,bottom,straight": "straight:0:0",
    "east,top,inner_left": "inner:180:0",
    "east,top,inner_right": "inner:180:90",
    "east,top,outer_left": "outer:180:0",
    "east,top,outer_right": "outer:180:90",
    "east,top,straight": "straight:180:0",
    "north,bottom,inner_left": "inner:0:180",
    "north,bottom,inner_right": "inner:0:270",
    "north,bottom,outer_left": "outer:0:180",
    "north,bottom,outer_right": "outer:0:270",
    "north,bottom,straight": "straight:0:270",
    "north,top,inner_left": "inner:180:270",
    "north,top,inner_right": "inner:180:0",
    "north,top,outer_left": "outer:180:270",
    "north,top,outer_right": "outer:180:0",
    "north,top,straight": "straight:180:270",
    "south,bottom,inner_left": "inner:0:0",
    "south,bottom,inner_right": "inner:0:90",
    "south,bottom,outer_left": "outer:0:0",
    "south,bottom,outer_right": "outer:0:90",
    "south,bottom,straight": "straight:0:90",
    "south,top,inner_left": "inner:180:90",
    "south,top,inner_right": "inner:180:180",
    "south,top,outer_left": "outer:180:90",
    "south,top,outer_right": "outer:180:180",
    "south,top,straight": "straight:180:90",
    "west,bottom,inner_left": "inner:0:90",
    "west,bottom,inner_right": "inner:0:180",
    "west,bottom,outer_left": "outer:0:90",
    "west,bottom,outer_right": "outer:0:180",
    "west,bottom,straight": "straight:0:180",
    "west,top,inner_left": "inner:180:180",
    "west,top,inner_right": "inner:180:270",
    "west,top,outer_left": "outer:180:180",
    "west,top,outer_right": "outer:180:270",
    "west,top,straight": "straight:180:180"
}

def with_stair_geometry(blocks: Dict[Pos, str]) -> Dict[Pos, str]:
    """Replace every stair's delivered facing/half/shape by its model and rotation."""
    out = dict(blocks)
    for pos, state in blocks.items():
        name, props = parse_state(state)
        if not name.endswith("_stairs"):
            continue
        key = "%s,%s,%s" % (props.pop("facing", "north"), props.pop("half", "bottom"),
                            props.pop("shape", "straight"))
        props["geometry"] = STAIR_GEOMETRY.get(key, key)
        out[pos] = format_state(name, props)
    return out

def best_alignment(reference: Dict[Pos, str], output: Dict[Pos, str],
                   box: Tuple[int, int, int],
                   accepted: Optional[Dict[Pos, Set[str]]] = None) -> Tuple[float, Pos, int]:
    accepted = accepted or {}
    if not output:
        return 0.0, (0, 0, 0), 0
    lo = [min(p[i] for p in output) for i in range(3)]
    hi = [max(p[i] for p in output) + 1 for i in range(3)]
    extent = [hi[i] - lo[i] for i in range(3)]
    if any(extent[i] > box[i] for i in range(3)):
        raise Rejected("non-air extent %s exceeds the bounding box %s" % (
            "x".join(map(str, extent)), "x".join(map(str, box))))
    shifted = {(x - lo[0], y - lo[1], z - lo[2]): s for (x, y, z), s in output.items()}
    best = (-1.0, (0, 0, 0), 0)
    for dx in range(box[0] - extent[0] + 1):
        for dy in range(box[1] - extent[1] + 1):
            for dz in range(box[2] - extent[2] + 1):
                correct = 0
                for (x, y, z), s in shifted.items():
                    p = (x + dx, y + dy, z + dz)
                    ref = reference.get(p)
                    if ref is not None and (ref == s or s in accepted.get(p, ())):
                        correct += 1
                score = correct / float(len(reference) + len(shifted) - correct)
                if score > best[0]:
                    best = (score, (dx, dy, dz), correct)
    return best
