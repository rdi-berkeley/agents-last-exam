#!/usr/bin/env python3
"""Validate the public physical-cell netlist interface and compute hierarchical area."""
import ast
import json
import math
import os
import re
import shlex
import stat
import sys
from fractions import Fraction
from functools import lru_cache
from pathlib import Path

TOP = "ota"
PINS = "vdd vss inp inm outp outn vcm p1 p2".split()
PFX = "sky130_fd_pr__"
CELLS = {
    "nfet_01v8": ("mos", 4, 0.15),
    "nfet_01v8_lvt": ("mos", 4, 0.15),
    "pfet_01v8": ("mos", 4, 0.15),
    "pfet_01v8_lvt": ("mos", 4, 0.35),
    "pfet_01v8_hvt": ("mos", 4, 0.15),
    **{f"res_{kind}_po_{width}": ("res", 3, 0.5)
       for kind in ("high", "xhigh") for width in ("0p35", "0p69", "1p41")},
    "cap_mim_m3_1": ("mim", 2, 2.0),
    "cap_mim_m3_2": ("mim", 2, 2.0),
    "pnp_05v5_w3p40l3p40": ("pnp", 3, 0.0),
    "pnp_05v5_w0p68l0p68": ("pnp", 3, 0.0),
}
RES_W = {"0p35": 0.35, "0p69": 0.69, "1p41": 1.41}
PNP_A = {"pnp_05v5_w3p40l3p40": 3.4 ** 2, "pnp_05v5_w0p68l0p68": 0.68 ** 2}
NUMBER = r"(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?"
NUM = re.compile(rf"^([-+]?{NUMBER})(meg|[fpnumkgt])?$", re.I)
SCALE = {"f": 1e-15, "p": 1e-12, "n": 1e-9, "u": 1e-6, "m": 1e-3,
         "k": 1e3, "meg": 1e6, "g": 1e9, "t": 1e12}
TOKEN = re.compile(r"\{[^{}]*\}|'[^']*'|\"[^\"]*\"|[^\s=]+|=")


def finite(value):
    result = float(value)
    if not math.isfinite(result):
        raise ValueError("non-finite number")
    return result


# Keep arithmetic bounded even for nested powers and repeated squaring.
# Beyond the full binary64 exponent span, retain the simulator's float precision.
RATIONAL_BITS = sys.float_info.max_exp - sys.float_info.min_exp


def bounded(value):
    rounded = finite(value)
    if max(value.numerator.bit_length(), value.denominator.bit_length()) > RATIONAL_BITS:
        return Fraction(str(rounded))
    return value


def num(text, params):
    value = text.strip().strip("{}'\"").strip().lower()
    if value in params:
        return Fraction(str(params[value])) if isinstance(params[value], float) else params[value]
    match = NUM.fullmatch(value)
    if not match:
        raise ValueError(f"not a plain number: {text}")
    # Preserve the decimal token and engineering suffix through parameter scopes.
    # Check the simulator's numeric range before expanding a scientific exponent.
    if not finite(match[1]):
        return Fraction(0)
    return bounded(Fraction(match[1]) * Fraction(str(SCALE.get(match[2], 1))))


def expression(text, params):
    value = text.strip().strip("{}'\"").strip().lower()
    try:
        return num(value, params)
    except ValueError:
        pass
    # Parse SPICE numbers first: Python rejects e.g. 015 in {015/100}.
    # Use names absent from the source, so ast.parse only handles operators.
    literals = {}

    def literal(match):
        key = f"_number_{len(literals)}"
        while key in value:
            key += "_"
        literals[key] = num(match[0], {})
        return key

    value = re.sub(rf"(?<![\w.]){NUMBER}(?:meg|[fpnumkgt])?(?![\w.])", literal, value)

    def evaluate(node):
        if isinstance(node, ast.Name):
            if node.id in literals:
                return literals[node.id]
            if node.id in params:
                return num(node.id, params)
        if isinstance(node, ast.UnaryOp):
            operand = evaluate(node.operand)
            if isinstance(node.op, ast.UAdd):
                return operand
            if isinstance(node.op, ast.USub):
                return -operand
        if isinstance(node, ast.BinOp):
            left, right = evaluate(node.left), evaluate(node.right)
            if isinstance(node.op, ast.Add):
                return bounded(left + right)
            if isinstance(node.op, ast.Sub):
                return bounded(left - right)
            if isinstance(node.op, ast.Mult):
                return bounded(left * right)
            if isinstance(node.op, ast.Div):
                return bounded(left / right)
            if isinstance(node.op, ast.Pow):
                # Avoid expanding an unbounded integer exponent. Non-integral
                # powers also retain the original floating-point semantics.
                size = max(left.numerator.bit_length(), left.denominator.bit_length())
                if right.denominator != 1 or abs(right) * size > RATIONAL_BITS:
                    return Fraction(str(finite(float(left) ** float(right))))
                return bounded(left ** right.numerator)
        raise ValueError(f"unsupported numeric expression: {text}")

    try:
        return evaluate(ast.parse(value, mode="eval").body)
    except (SyntaxError, TypeError, OverflowError, ZeroDivisionError, RecursionError) as exc:
        raise ValueError(f"invalid numeric expression: {text}") from exc


def parameter_scope(defaults, inherited, overrides):
    pending = {key: value for key, value in defaults.items() if key not in overrides}
    scope = {key: value for key, value in inherited.items() if key not in pending}
    scope.update(overrides)
    while pending:
        resolved = []
        for key, value in pending.items():
            evaluation_scope = dict(scope)
            if key in inherited:
                evaluation_scope[key] = inherited[key]
            try:
                scope[key] = (value if isinstance(value, (int, float, Fraction))
                              else expression(value, evaluation_scope))
            except ValueError:
                continue
            resolved.append(key)
        if not resolved:
            raise ValueError("unresolved or cyclic subckt defaults: " + ", ".join(pending))
        for key in resolved:
            del pending[key]
    return scope


def logical_lines(text):
    lines = []
    for raw in text.splitlines():
        line = raw.split("$")[0].split(";")[0].strip()
        if not line or line.startswith("*"):
            continue
        if line.startswith("+"):
            if not lines:
                raise ValueError("continuation without a preceding line")
            lines[-1] += " " + line[1:]
        else:
            lines.append(line)
    return lines


def split_fields(text):
    tokens = TOKEN.findall(text)
    positional, parameters = [], {}
    index = 0
    while index < len(tokens):
        token = tokens[index].lower()
        if token == "params:":
            index += 1
            continue
        if index + 1 < len(tokens) and tokens[index + 1] == "=":
            if index + 2 >= len(tokens) or not re.fullmatch(r"[a-z_]\w*", token):
                raise ValueError("malformed parameter assignment")
            parameters[token] = tokens[index + 2]
            index += 3
        else:
            if token == "=" or parameters:
                raise ValueError("positional field after parameters or missing value")
            positional.append(token)
            index += 1
    return positional, parameters


def parse(text, model_parameters=frozenset()):
    subs, globals_, current = {}, {}, None
    for line in logical_lines(text):
        positional, parameters = split_fields(line)
        collisions = parameters.keys() & model_parameters
        if collisions:
            raise ValueError("fixed PDK parameters may not be assigned: " + ", ".join(sorted(collisions)))
        if not positional:
            raise ValueError("missing statement name")
        key = positional[0]
        if key == ".subckt":
            if current is not None or len(positional) < 3:
                raise ValueError("nested or incomplete .subckt")
            name = positional[1]
            if name in subs or name.startswith("sky130"):
                raise ValueError(f"duplicate or reserved subckt: {name}")
            current = name
            subs[name] = {"pins": positional[2:], "defaults": parameters,
                          "params": {}, "instances": []}
        elif key == ".ends":
            if current is None or parameters or len(positional) > 2:
                raise ValueError("unmatched .ends")
            if len(positional) == 2 and positional[1] != current:
                raise ValueError(".ends name does not match .subckt")
            current = None
        elif key == ".param":
            if len(positional) != 1 or not parameters:
                raise ValueError("malformed .param")
            target = globals_ if current is None else subs[current]["params"]
            for name, value in parameters.items():
                target[name] = num(value, {**globals_, **target})
        elif key.startswith("x"):
            if current is None or len(positional) < 3:
                raise ValueError("instance outside a subckt or incomplete instance")
            subs[current]["instances"].append({"name": key, "nodes": positional[1:-1],
                                               "cell": positional[-1], "params": parameters})
        else:
            raise ValueError(f"only .subckt, .ends, .param and X instances allowed: {key}")
    if current is not None:
        raise ValueError("missing .ends")
    if TOP not in subs or subs[TOP]["pins"] != PINS:
        raise ValueError(".subckt ota pins must be exactly: " + " ".join(PINS))
    for name, sub in subs.items():
        seen = set()
        for instance in sub["instances"]:
            if instance["name"] in seen:
                raise ValueError(f"duplicate instance in {name}: {instance['name']}")
            seen.add(instance["name"])
            cell = instance["cell"]
            if cell in subs:
                count = len(subs[cell]["pins"])
            elif cell.startswith(PFX) and cell[len(PFX):] in CELLS:
                count = CELLS[cell[len(PFX):]][1]
            else:
                raise ValueError(f"cell not allowed: {cell}")
            if len(instance["nodes"]) != count:
                raise ValueError(f"wrong node count for {cell}: expected {count}")
            if any(node in ("0", "gnd", "gnd!") for node in instance["nodes"]):
                raise ValueError("global ground not allowed; use vss")
    return subs, globals_


def dimensions(subs, globals_):
    area = {kind: 0.0 for kind in ("mos", "res", "mim", "pnp")}
    inventory, mim_capacitance, mos_dimensions = {}, 0.0, {}
    pending = [(TOP, globals_, {}, 1.0, ())]
    while pending:
        name, inherited, overrides, multiplier, stack = pending.pop()
        if name in stack:
            raise ValueError(f"recursive subckt: {name}")
        sub = subs[name]
        scope = parameter_scope({**sub["defaults"], **sub["params"]}, inherited, overrides)
        for instance in sub["instances"]:
            parameters = {key: expression(value, scope) for key, value in instance["params"].items()}
            multiplicity = multiplier
            for key in ("m", "mult"):
                factor = finite(parameters.pop(key, 1.0))
                if factor < 1 or not factor.is_integer():
                    raise ValueError("m/mult must be positive integers")
                multiplicity = finite(multiplicity * factor)
            cell = instance["cell"]
            if cell in subs:
                pending.append((cell, scope, parameters, multiplicity, stack + (name,)))
                continue
            cell = cell[len(PFX):]
            kind, _, minimum_length = CELLS[cell]
            allowed = {"mos": {"w", "l", "nf"}, "res": {"l"},
                       "mim": {"w", "l"}, "pnp": set()}[kind]
            if parameters.keys() - allowed:
                raise ValueError(f"unsupported parameters for {cell}: {parameters.keys() - allowed}")
            # Compare MOS length before conversion for area, bins and JSON.
            length_um = parameters.get("l")
            parameters = {key: finite(value) for key, value in parameters.items()}
            inventory[cell] = inventory.get(cell, 0) + int(multiplicity)
            if kind == "mos":
                width, length = parameters.get("w"), parameters.get("l")
                fingers = parameters.get("nf", 1.0)
                if width is None or length is None or fingers < 1 or not fingers.is_integer():
                    raise ValueError("MOS requires W, L and positive integer nf")
                if length_um < Fraction(str(minimum_length)) or width / fingers < 0.42:
                    raise ValueError("MOS dimensions below allowed minimum")
                mos_dimensions.setdefault((cell, width, length, fingers), {
                    "cell": cell, "w": width, "l": length, "nf": fingers,
                    "instance": ".".join(stack + (name, instance["name"]))})
                area[kind] += finite(multiplicity * width * length)
            elif kind == "res":
                length = parameters.get("l")
                if length is None or length < minimum_length:
                    raise ValueError("resistor L must be >=0.5 um")
                area[kind] += finite(multiplicity * RES_W[cell[-4:]] * length)
            elif kind == "mim":
                width, length = parameters.get("w", 0), parameters.get("l", 0)
                if not (2 <= width <= 30 and 2 <= length <= 30):
                    raise ValueError("MIM w,l must be in [2,30] um")
                area[kind] += multiplicity * width * length
                mim_capacitance += multiplicity * (2e-15 * width * length + 0.38e-15 * (width + length))
            else:
                area[kind] += multiplicity * PNP_A[cell]
    return {"ok": True, "errors": [], "inventory": inventory,
            "area_um2": area, "area_total_um2": finite(sum(area.values())),
            "mos_dimensions": list(mos_dimensions.values()),
            "mim_total_pf": mim_capacitance * 1e12}


class ModelDependencyError(RuntimeError):
    """Installed model data is missing, unreadable or malformed."""


@lru_cache(maxsize=4)
def load_model_parameters(pdk):
    """Collect external parameters from the fixed five-corner PDK include closure."""
    library = Path(pdk) / "libs.tech/ngspice/sky130.lib.spice"
    parameters, visited, active = set(), set(), set()

    def scan(path, section=None, scope_depth=0):
        path = path.resolve()
        identity = (path, section, scope_depth)
        if identity in active:
            raise ValueError(f"cyclic model include: {path}")
        if identity in visited:
            return
        active.add(identity)
        depth, selected, found = scope_depth, None, section is None
        for line in logical_lines(path.read_text(encoding="utf-8")):
            directive = line.split(None, 1)[0].lower()
            if directive == ".lib":
                fields = shlex.split(line)
                if len(fields) == 2:
                    selected = fields[1].lower()
                    found = found or selected == section
                    continue
            elif directive == ".endl":
                selected = None
                continue
            if selected != section:
                continue
            if directive in (".include", ".inc", ".lib"):
                fields = shlex.split(line)
                expected = 3 if directive == ".lib" else 2
                if len(fields) != expected:
                    raise ValueError(f"malformed model include in {path}: {line}")
                scan(path.parent / fields[1], fields[2].lower() if expected == 3 else None, depth)
            elif directive == ".subckt":
                depth += 1
            elif directive == ".ends":
                depth -= 1
                if depth < scope_depth:
                    raise ValueError(f"unbalanced model scope in {path}")
            elif directive == ".param" and depth == 0:
                names = re.findall(r"\b([a-z_]\w*)\s*=(?!=)", line.lower())
                if not names:
                    raise ValueError(f"empty model parameter declaration in {path}")
                parameters.update(names)
        if not found or depth != scope_depth:
            raise ValueError(f"missing section or unbalanced model scope in {path}: {section}")
        active.remove(identity)
        visited.add(identity)

    try:
        for corner in ("tt", "ss", "ff", "sf", "fs"):
            scan(library, corner)
        if not parameters:
            raise ValueError("no fixed PDK parameters")
    except (OSError, UnicodeError, ValueError, RecursionError) as exc:
        raise ModelDependencyError(f"Task model parameter dependency {library}: {exc}") from exc
    return frozenset(parameters)


def load_model_bins(pdk):
    bins = {}
    for cell, (kind, _, _) in CELLS.items():
        if kind != "mos":
            continue
        bins[cell] = {}
        for corner in ("tt", "ss", "ff", "sf", "fs"):
            path = Path(pdk) / "libs.ref/sky130_fd_pr/spice" / f"{PFX}{cell}__{corner}.pm3.spice"
            try:
                text = path.read_text().lower()
                models = re.findall(rf"(?ms)^\.model\s+{PFX}{cell}__model\.\d+\s+[^\n]+"
                                    r"(.*?)(?=^\.model|\Z)", text)
                bounds = []
                for model in models:
                    values = dict(re.findall(r"\b(lmin|lmax|wmin|wmax)\s*=\s*([^\s]+)", model))
                    bound = tuple(finite(num(values[key], {})) for key in ("lmin", "lmax", "wmin", "wmax"))
                    if not (0 < bound[0] < bound[1] and 0 < bound[2] < bound[3]):
                        raise ValueError("invalid bin bounds")
                    bounds.append(bound)
                if not bounds:
                    raise ValueError("no model bins")
                bins[cell][corner] = bounds
            except (OSError, UnicodeError, ValueError, KeyError) as exc:
                raise ModelDependencyError(f"Task model dependency {path}: {exc}") from exc
    return bins


def in_model_range(value, lower, upper):
    lower, upper = lower * 1e6, upper * 1e6
    return abs(value - lower) < 1e-9 or lower < value < upper


def check_model_bins(result, bins):
    if not result["ok"]:
        return result
    for device in result["mos_dimensions"]:
        width = device["w"] / device["nf"]
        length = device["l"]
        for corner, bounds in bins[device["cell"]].items():
            if not any(in_model_range(length, lmin, lmax) and in_model_range(width, wmin, wmax)
                       for lmin, lmax, wmin, wmax in bounds):
                return {**result, "ok": False, "errors": [
                    f"MOS dimensions outside installed {corner.upper()} model bins: "
                    f"{device['instance']} {PFX}{device['cell']} "
                    f"W={device['w']} L={device['l']} nf={device['nf']}"]}
    return result


def check(path, *, model_parameters=None):
    path = Path(path)
    try:
        mode = path.lstat().st_mode
    except FileNotFoundError:
        return {"ok": False, "errors": ["ota.sp is missing"]}
    if not stat.S_ISREG(mode):
        return {"ok": False, "errors": ["ota.sp must be a regular file"]}
    if model_parameters is None:
        pdk = os.environ.get("SKY130A")
        if not pdk:
            raise ModelDependencyError("Task model parameter dependency missing: SKY130A")
        model_parameters = load_model_parameters(pdk)
    try:
        return dimensions(*parse(path.read_text(encoding="utf-8"), model_parameters))
    except (UnicodeError, ValueError, OverflowError, RecursionError) as exc:
        return {"ok": False, "errors": [str(exc)]}


def main():
    result = check(sys.argv[1])
    if result["ok"]:
        result = check_model_bins(result, load_model_bins(os.environ["SKY130A"]))
    if len(sys.argv) > 2:
        Path(sys.argv[2]).write_text(json.dumps(result, indent=2))
    print(json.dumps(result, indent=2))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
