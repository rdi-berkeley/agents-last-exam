import math
from dataclasses import dataclass


@dataclass(frozen=True)
class Interval:
    low: float
    high: float


def interval_math(operation, values):
    first, second = (value if isinstance(value, Interval) else Interval(value, value) for value in values[:2])
    if operation == 'LESS_THAN':
        return 1.0 if first.high < second.low else 0.0 if first.low >= second.high else None
    if operation == 'GREATER_THAN':
        return 1.0 if first.low > second.high else 0.0 if first.high <= second.low else None
    if operation == 'ADD':
        return Interval(first.low + second.low, first.high + second.high)
    if operation == 'SUBTRACT':
        return Interval(first.low - second.high, first.high - second.low)
    if operation == 'MULTIPLY':
        products = [left * right for left in (first.low, first.high) for right in (second.low, second.high)]
        return Interval(min(products), max(products))
    return None


def plain_value(value):
    if isinstance(value, (int, float)):
        return float(value)
    try:
        return tuple(float(component) for component in value)
    except (TypeError, ValueError):
        return None


def uniform_value(node, socket, bindings):
    if bindings is None:
        return None
    name = getattr(socket, 'identifier', socket.name)
    if node.type == 'OBJECT_INFO':
        return bindings['object_info'].get(name)
    if node.type == 'ATTRIBUTE' and node.attribute_type in ('OBJECT', 'INSTANCER'):
        value = bindings['attributes'][node.attribute_type].get(node.attribute_name, (0.0,) * 4)
        if name == 'Alpha':
            return value[3]
        if name == 'Fac':
            return sum(value[:3]) / 3
        if name in ('Color', 'Vector'):
            return value if name == 'Color' else value[:3]
    if node.type == 'TEX_COORD' and node.from_instancer:
        return bindings.get('dupli_' + name.lower())
    return None


def constant(socket, context=(), active=None, bindings=None):
    active = set() if active is None else active
    if not socket.is_linked:
        return plain_value(getattr(socket, 'default_value', None))
    return output_value(socket.links[0].from_socket, context, active, bindings)


def output_value(socket, context, active, bindings=None):
    if len(active) >= 64:
        return None
    node = socket.node
    key = (socket.as_pointer(), tuple(item.as_pointer() for item in context))
    if key in active:
        return None
    active = active | {key}
    value = uniform_value(node, socket, bindings)
    if value is not None:
        return value
    if node.type == 'NEW_GEOMETRY' and socket.name == 'Position' and bindings is not None:
        return tuple(Interval(*limits) for limits in bindings['position_bounds'])
    if node.type in ('RGB', 'VALUE'):
        return plain_value(socket.default_value)
    if node.type == 'REROUTE':
        return constant(node.inputs[0], context, active, bindings)
    if node.type in ('SEPXYZ', 'SEPRGB', 'SEPARATE_COLOR'):
        value = constant(node.inputs[0], context, active, bindings)
        if isinstance(value, tuple) and (node.type != 'SEPARATE_COLOR' or node.mode == 'RGB'):
            return value[list(node.outputs).index(socket)]
    if node.type in ('COMBXYZ', 'COMBRGB'):
        values = tuple(constant(item, context, active, bindings) for item in node.inputs)
        return values if all(isinstance(item, float) for item in values) else None
    if node.type == 'GROUP':
        outputs = [item for item in node.node_tree.nodes if item.type == 'GROUP_OUTPUT' and item.is_active_output]
        if outputs:
            incoming = next((item for item in outputs[0].inputs if item.identifier == socket.identifier), None)
            return constant(incoming, context + (node,), active, bindings) if incoming else None
    if node.type == 'GROUP_INPUT' and context:
        incoming = next((item for item in context[-1].inputs if item.identifier == socket.identifier), None)
        return constant(incoming, context[:-1], active, bindings) if incoming else None
    if node.type == 'MATH':
        values = [constant(item, context, active, bindings) for item in node.inputs]
        if any(not isinstance(item, (float, Interval)) for item in values):
            return None
        if any(isinstance(item, Interval) for item in values):
            value = interval_math(node.operation, values)
            if isinstance(value, Interval) and node.use_clamp:
                value = Interval(min(1.0, max(0.0, value.low)), min(1.0, max(0.0, value.high)))
            return value.low if isinstance(value, Interval) and value.low == value.high else value
        first, second, third = values
        operations = {
            'ADD': lambda: first + second, 'SUBTRACT': lambda: first - second,
            'MULTIPLY': lambda: first * second, 'DIVIDE': lambda: first / second if second else 0.0,
            'MULTIPLY_ADD': lambda: first * second + third,
            'MINIMUM': lambda: min(first, second), 'MAXIMUM': lambda: max(first, second),
            'LESS_THAN': lambda: float(first < second), 'GREATER_THAN': lambda: float(first > second),
        }
        if node.operation in operations:
            value = operations[node.operation]()
            return min(1.0, max(0.0, value)) if node.use_clamp else value
    return None


def shader(socket, context=(), active=None, bindings=None):
    active = set() if active is None else active
    if len(active) >= 64:
        return {'opacity': None, 'colour': None}
    if not socket.is_linked:
        return {'opacity': 0.0, 'colour': None}
    outgoing = socket.links[0].from_socket
    node = outgoing.node
    key = (outgoing.as_pointer(), tuple(item.as_pointer() for item in context))
    if key in active:
        return {'opacity': None, 'colour': None}
    active = active | {key}
    if node.mute:
        internal = next((link for link in node.internal_links if link.to_socket == outgoing), None)
        if internal is not None:
            return shader(internal.from_socket, context, active, bindings)
    if node.type == 'REROUTE':
        return shader(node.inputs[0], context, active, bindings)
    if node.type == 'GROUP':
        outputs = [item for item in node.node_tree.nodes if item.type == 'GROUP_OUTPUT' and item.is_active_output]
        if outputs:
            incoming = next((item for item in outputs[0].inputs if item.identifier == outgoing.identifier), None)
            if incoming is not None:
                return shader(incoming, context + (node,), active, bindings)
    if node.type == 'GROUP_INPUT' and context:
        incoming = next((item for item in context[-1].inputs if item.identifier == outgoing.identifier), None)
        if incoming is not None:
            return shader(incoming, context[:-1], active, bindings)
    if node.type in ('BSDF_TRANSPARENT', 'HOLDOUT'):
        return {'opacity': 0.0, 'colour': None}
    if node.type in ('MIX_SHADER', 'ADD_SHADER'):
        if node.type == 'MIX_SHADER':
            factor = constant(node.inputs[0], context, bindings=bindings)
            if isinstance(factor, float):
                factor = min(1.0, max(0.0, factor))
                if factor in (0.0, 1.0):
                    return shader(node.inputs[1 + int(factor)], context, active, bindings)
            first = shader(node.inputs[1], context, active, bindings)
            second = shader(node.inputs[2], context, active, bindings)
        else:
            factor = 0.5
            first = shader(node.inputs[0], context, active, bindings)
            second = shader(node.inputs[1], context, active, bindings)
        if not isinstance(factor, float):
            return first if first == second else {'opacity': None, 'colour': None}
        opacities = first['opacity'], second['opacity']
        opacity = None if None in opacities else (1 - factor) * opacities[0] + factor * opacities[1]
        colours = first['colour'], second['colour']
        if colours[0] == colours[1]:
            colour = colours[0]
        elif opacities[0] == 0:
            colour = colours[1]
        elif opacities[1] == 0:
            colour = colours[0]
        else:
            colour = None
        return {'opacity': opacity, 'colour': colour}
    if node.type in ('BSDF_PRINCIPLED', 'BSDF_DIFFUSE', 'EMISSION'):
        colour_input = 'Base Color' if node.type == 'BSDF_PRINCIPLED' else 'Color'
        colour = constant(node.inputs[colour_input], context, bindings=bindings)
        colour = tuple(colour[:3]) if isinstance(colour, tuple) and all(isinstance(value, float) for value in colour) else None
        opacity = 1.0
        if node.type == 'BSDF_PRINCIPLED':
            opacity = constant(node.inputs['Alpha'], context, bindings=bindings)
            if not isinstance(opacity, float):
                opacity = None
            transmission = constant(node.inputs['Transmission Weight'], context, bindings=bindings)
            if transmission != 0.0:
                opacity = None
        elif node.type == 'EMISSION':
            strength = constant(node.inputs['Strength'], context, bindings=bindings)
            if not isinstance(strength, float):
                colour = None
            elif strength <= 0:
                colour = (0.0, 0.0, 0.0)
        return {'opacity': opacity, 'colour': colour}
    return {'opacity': None, 'colour': None}


def effective_surface(material, target, bindings=None):
    if material is None:
        return {'opacity': 1.0, 'colour': None}
    if not material.use_nodes or material.node_tree is None:
        return {'opacity': None, 'colour': None}
    output = material.node_tree.get_output_node(target)
    if output is None:
        return {'opacity': 0.0, 'colour': None}
    result = shader(output.inputs['Surface'], bindings=bindings)
    if result['opacity'] is not None and not math.isfinite(result['opacity']):
        result['opacity'] = None
    if result['colour'] is not None and not all(math.isfinite(value) for value in result['colour']):
        result['colour'] = None
    return result


def colour_key(colour):
    return 'none' if colour is None else ','.join('%.2f' % (round(value, 2) + 0.0) for value in colour)


def contextual_material(material):
    if material is None or material.node_tree is None:
        return False
    pending, seen = [material.node_tree], set()
    while pending:
        tree = pending.pop()
        if tree.as_pointer() in seen:
            continue
        seen.add(tree.as_pointer())
        for node in tree.nodes:
            if node.type in ('OBJECT_INFO', 'NEW_GEOMETRY', 'ATTRIBUTE', 'VERTEX_COLOR', 'CAMERA',
                             'LIGHT_PATH', 'HAIR_INFO', 'PARTICLE_INFO', 'TEX_ENVIRONMENT'):
                return True
            if node.type == 'TEX_COORD' and (node.from_instancer or any(
                    socket.is_linked and socket.name not in ('Generated', 'UV') for socket in node.outputs)):
                return True
            if node.type == 'GROUP' and node.node_tree is not None:
                pending.append(node.node_tree)
    return False
