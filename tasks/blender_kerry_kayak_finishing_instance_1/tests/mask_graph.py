"""Find connected native-mask expressions without depending on Blender at import time."""


MASK_OPERATORS = {
    "CompositorNodeMath", "ShaderNodeMath", "CompositorNodeMapRange", "ShaderNodeMapRange", "CompositorNodeMapValue",
    "CompositorNodeInvert", "CompositorNodeMixRGB", "CompositorNodeMix", "ShaderNodeMix", "CompositorNodeClamp", "ShaderNodeClamp",
    "CompositorNodeTransform", "CompositorNodeTranslate", "CompositorNodeScale", "CompositorNodeRotate",
    "CompositorNodeBlur", "CompositorNodeBilateralblur", "CompositorNodeDilateErode", "CompositorNodeFilter",
    "CompositorNodeGamma", "CompositorNodeBrightContrast", "CompositorNodeRGBToBW", "CompositorNodeValToRGB",
    "CompositorNodeCurveRGB", "CompositorNodeSetAlpha", "NodeReroute",
}
CONSTANT_NODES = {"ShaderNodeValue", "ShaderNodeRGB", "CompositorNodeRGB"}


def mask_expression_targets(roots):
    targets = []
    emitted = set()
    memo = {}

    def matching_socket(sockets, source):
        return next((socket for socket in sockets if socket.identifier == source.identifier), None)

    def input_dependencies(socket, context, visiting):
        masks = {}
        for link in socket.links:
            upstream = dependencies(link.from_socket, context, visiting)
            if upstream is None:
                return None
            masks.update(upstream)
        return masks

    def dependencies(socket, context, visiting=frozenset()):
        node = socket.node
        key = (socket.as_pointer(), tuple(group.as_pointer() for group in context))
        if key in visiting:
            return None
        if key in memo:
            return memo[key]
        visiting = visiting | {key}
        kind = node.bl_idname
        if node.mute:
            internal = next((link.from_socket for link in node.internal_links if link.to_socket == socket), None)
            result = input_dependencies(internal, context, visiting) if internal else None
        elif kind == "CompositorNodeMask":
            result = {node.as_pointer(): node.mask} if node.mask is not None else None
        elif kind in CONSTANT_NODES:
            result = {}
        elif kind == "NodeGroupInput":
            external = matching_socket(context[-1].inputs, socket) if context else None
            result = input_dependencies(external, context[:-1], visiting) if external else None
        elif getattr(node, "node_tree", None) is not None:
            output = next((child for child in node.node_tree.nodes
                           if child.bl_idname == "NodeGroupOutput" and child.is_active_output), None)
            internal = matching_socket(output.inputs, socket) if output else None
            result = input_dependencies(internal, context + (node,), visiting) if internal else None
        elif kind in MASK_OPERATORS:
            result = {}
            for input_socket in node.inputs:
                upstream = input_dependencies(input_socket, context, visiting)
                if upstream is None:
                    result = None
                    break
                result.update(upstream)
        else:
            result = None
        memo[key] = result
        return result

    def walk(scene, tree, context=(), trail=frozenset()):
        if tree is None or tree.as_pointer() in trail:
            return
        trail = trail | {tree.as_pointer()}
        for node in tree.nodes:
            for socket in node.outputs:
                masks = dependencies(socket, context)
                if not masks or node.bl_idname == "CompositorNodeMask" or not socket.links:
                    continue
                boundary = any(not any(dependencies(output, context) for output in link.to_node.outputs)
                               for link in socket.links)
                if boundary and socket.as_pointer() not in emitted:
                    emitted.add(socket.as_pointer())
                    targets.append({"scene": scene, "owner": node, "socket": socket, "masks": list(masks.values())})
            child_tree = getattr(node, "node_tree", None)
            if child_tree is not None:
                walk(scene, child_tree, context + (node,), trail)

    for scene, tree in roots:
        walk(scene, tree)
    return targets


def guide_modifier_groups(reachable, uses):
    """Keep each guide's nested path separate from plate-only branches."""
    modifiers = {}
    for use in uses:
        if use["kind"] == "modifier":
            key = (use["scene"].name, use["strip"].name)
            modifiers.setdefault(key, []).append(use)

    direct, paths = [], []
    for record in reachable:
        if record["type"] != "MOVIE":
            continue
        if not any(file["name"] == "clip_c.mp4" and file["in_input"] for file in record["files"]):
            continue
        source = (record["scene"], record["name"])
        direct.append(source)
        paths.append([source, *record["ancestors"]])

    # Retain the original joint bypass of parallel source strips too. Deduplicate
    # repeated scene references by modifier, not by Mask datablock or strip name.
    seen = set()
    for path in [direct, *paths]:
        group = {u["owner"].as_pointer(): u for key in path for u in modifiers.get(tuple(key), ())}
        identity = frozenset(group)
        if len(group) > 1 and identity not in seen:
            seen.add(identity)
            yield list(group.values())
