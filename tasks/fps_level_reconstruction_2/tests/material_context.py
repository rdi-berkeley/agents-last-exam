from material_surface import plain_value


def matrix_key(matrix):
    return tuple(float(value) for row in matrix for value in row)


def path_key(parents):
    return tuple(parent.original.as_pointer() for parent in parents)


def property_rgba(value):
    if isinstance(value, (str, bytes)) or hasattr(value, 'keys'):
        return None
    if not isinstance(value, (int, float)):
        try:
            if any(not isinstance(component, (int, float)) or isinstance(component, bool) for component in value):
                return None
        except TypeError:
            return None
    value = plain_value(value)
    if isinstance(value, float):
        return (value, value, value, 1.0)
    if isinstance(value, tuple) and 1 <= len(value) <= 4:
        return value + (0.0,) * max(0, 3 - len(value)) + ((1.0,) if len(value) < 4 else ())
    return None


def object_random(name):
    hashed = 0
    for character in name.encode('utf-8'):
        hashed = (hashed * 37 + (character if character < 128 else character - 256)) & 0xffffffff
    seed = 0xdeadbeef + 21
    values = [(seed + hashed) & 0xffffffff, seed, seed]
    for target, source, shift in ((2, 1, 14), (0, 2, 11), (1, 0, 25), (2, 1, 16),
                                  (0, 2, 4), (1, 0, 14), (2, 1, 24)):
        rotated = ((values[source] << shift) | (values[source] >> (32 - shift))) & 0xffffffff
        values[target] = ((values[target] ^ values[source]) - rotated) & 0xffffffff
    return values[2] / 0xffffffff


class MaterialContexts:
    def __init__(self, depsgraph, materials):
        names, trees, seen = set(), [], set()
        for material in materials:
            if material.node_tree is not None:
                trees.append(material.node_tree)
        while trees:
            tree = trees.pop()
            if tree.as_pointer() in seen:
                continue
            seen.add(tree.as_pointer())
            for node in tree.nodes:
                if node.type == 'ATTRIBUTE' and node.attribute_type in ('OBJECT', 'INSTANCER'):
                    names.add(node.attribute_name)
                if node.type == 'GROUP' and node.node_tree is not None:
                    trees.append(node.node_tree)
        self.names = names
        self.instances = {}
        self.cache = {}
        self.assigned = {}
        for instance in depsgraph.object_instances:
            obj = instance.object
            parent = instance.parent if instance.is_instance else None
            parent_key = parent.original.as_pointer() if parent is not None else None
            key = (obj.original.as_pointer(), parent_key)
            context = self.snapshot(obj, instance.matrix_world, parent)
            context['object_info']['Random'] = ((instance.random_id & 0xffffffff) / 0xffffffff
                                                 if instance.is_instance else object_random(obj.name))
            context['dupli_generated'] = tuple(0.5 * value - 0.5 for value in instance.orco) if parent else (0.0,) * 3
            context['dupli_uv'] = tuple(instance.uv) + (0.0,)
            self.instances.setdefault(key, []).append(context)

    def attributes(self, obj):
        values = {}
        for name in self.names:
            value = obj.get(name)
            if value is None:
                try:
                    value = obj.path_resolve(name)
                except (ValueError, AttributeError):
                    continue
            value = property_rgba(value)
            if value is not None:
                values[name] = value
        return values

    def snapshot(self, obj, matrix, parent):
        attributes = self.attributes(obj.data) if obj.data is not None else {}
        attributes.update(self.attributes(obj))
        inherited = dict(attributes)
        if parent is not None:
            inherited.update(self.attributes(parent))
        return {'matrix': matrix.copy(), 'key': matrix_key(matrix),
                'object_info': {'Location': tuple(matrix.translation), 'Color': tuple(obj.color),
                                'Alpha': float(obj.color[3]), 'Object Index': float(obj.pass_index),
                                'Random': object_random(obj.name)},
                'attributes': {'OBJECT': attributes, 'INSTANCER': inherited}}

    def get(self, obj, matrix, parents=()):
        parent = parents[0] if parents else None
        identity = (obj.original.as_pointer(), parent.original.as_pointer() if parent else None)
        key = (obj.original.as_pointer(), path_key(parents), matrix_key(matrix))
        if key not in self.cache:
            matches = self.instances.get(identity, ())
            distance = lambda item: max(abs(first - second) for first, second in zip(item['key'], key[-1]))
            candidates = [item for item in matches if distance(item) <= 0.0001]
            if candidates:
                minimum = min(distance(item) for item in candidates)
                candidates = [item for item in candidates if distance(item) == minimum]
                occurrence = (identity, tuple(id(item) for item in candidates))
                index = self.assigned.get(occurrence, 0)
                context = candidates[index % len(candidates)]
                self.assigned[occurrence] = index + 1
            elif parent is not None:
                raise RuntimeError('No evaluated material context for instance: ' + obj.name)
            else:
                context = self.snapshot(obj, matrix, parent)
            context = dict(context, key=key)
            self.cache[key] = context
        return self.cache[key]
