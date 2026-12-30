"""Blender-side extractor (run by score.py):
    blender -b --factory-startup --disable-autoexec final.blend --python extract_level.py -- <kit_fingerprints.json> <out.json>

Walks the ACTIVE SCENE for physical surfaces and restricts kit-piece credit to LEVEL and its enabled descendants.
A LEVEL collection that is not linked into the active scene, or that is excluded / disabled -- itself
or through an ancestor collection: LEVEL counts only if some path from the scene collection down to it has no
collection excluded from the view layer and none with "Disable in Renders" / "Disable in Viewports" -- is an error
(nothing is credited).
Physical traversal follows render visibility (including camera rays and view-layer exclusions).
Viewport-disabled objects, collections and nested instances still supply rendered collision surfaces. They are
reported separately and ineligible for kit credit. Temporary eye toggles do not affect eligibility. Instanced
collection contents ignore layer exclusions, as in Blender. For kit credit we also require:
  * render-consistent geometry: before evaluation every modifier is set to its render state (show_viewport :=
    show_render; Subdivision Surface / Multires viewport levels := render levels).  A mesh object whose viewport and
    render geometry can differ -- a modifier with show_viewport != show_render, a Subdivision Surface / Multires
    modifier with levels != render_levels, or a Geometry Nodes modifier whose node tree uses an "Is Viewport" node --
    is never recognised as a kit piece (counted as "render_viewport_mismatch_mesh"; a collection containing one is
    not a kit collection).
Kit pieces are recognised by their geometry, never by names:
  * collection instances whose instanced collection has exactly the (visible) content of a kit collection: same
    number of objects, and for every object the same evaluated mesh at the same internal transform (relative to the
    collection's instance offset, rounded to 0.0001), as recorded in reference/kit_fingerprints.json
    ("collections").  The piece pose is the instancing empty's world matrix (the instance offset is accounted for
    once, in the internal transforms).  Collection, object and material names do not matter.
    Instances of any other collection (renamed or altered kit collections, prefabs that group several kit
    instances, ...) are expanded iteratively (nested instancing, child poses = empty @ inverse offset @ object)
    and their objects are recognised one by one;
  * mesh objects (real or linked duplicates) whose evaluated mesh matches a kit mesh signature ("mesh"; the red and
    blue banner walls have identical geometry and are told apart by the base colours actually bound to their faces); the door
    leaf mesh is reported as "door_leaf" and the door frame as "doorway" (score.py merges a frame and a leaf in the
    same edge slot into a door).
Mesh signature = vertex / edge / face counts + one hash over the local vertex coordinates rounded to 0.1 mm (sorted),
the faces as cyclic sequences of rounded corner coordinates (winding kept, start rotated to the smallest, sorted)
and the edges as sorted coordinate pairs (sorted): the same points wired into different faces do not match.
Every emitted pose carries upright (local Z within 5 deg of world Z), scale_ok (unit axis lengths +-5 %, not
mirrored) and sheared (axes not orthogonal: |cos| between two axes > 0.01) flags; score.py rejects tilted, scaled,
mirrored and sheared pieces for identity credit while their actual geometry still participates in collision checks.
Effective connected material outputs establish visible content; inactive shaders and unused slots do not.
Unresolved surface coverage and banner pigments are measured in controlled, six-view CPU renders of actual faces.
Other objects (cameras, lights, unknown or altered meshes, plain empties) earn nothing and are counted.  Every
visible surface object, including recognized and invalid-pose kit geometry, supplies connected triangulated
render-state surfaces in "obstacles". Bounds accelerate exact surface/interior clearance queries. Valid dynamic
door leaves and the support of a flight are identified separately, without filling doorway or stair voids.
Output: {"pieces", "obstacles", "ignored_objects", "warnings", "level", "scene"} or {"error": ...}.  An error caused
by the deliverable (no LEVEL, LEVEL not in the scene / excluded / disabled) is a plain error; a fault on the evaluator
side (kit_fingerprints.json unreadable or not the expected schema / version, an exception inside this script) also
carries "infrastructure_error": true.
"""
import hashlib
import json
import math
import re
import sys
from pathlib import Path

import bpy
from mathutils import Matrix, Vector

sys.path.insert(0, str(Path(__file__).resolve().parent))
from scene_walk import SceneCycleError, TraversalBudget, TraversalBudgetExceeded, walk_expanded
from surface_signature import face_colour_signature
from material_surface import colour_key, contextual_material, effective_surface
from surface_probe import SurfaceProbe
from material_context import MaterialContexts, matrix_key, path_key
from collision import surface_components
from score import snap

budget = TraversalBudget()

argv = sys.argv[sys.argv.index("--") + 1:]
FP_PATH, OUT = argv[0], argv[1]


def write(obj):
    with open(OUT, "w") as f:
        json.dump(obj, f)


# ---- geometry signatures (identical code in generator/kit_fingerprints.py) ----------------------------------------
def _r(v):
    return "%.4f" % (round(v, 4) + 0.0)


def mesh_signature(me):
    """vertex / edge / face counts + hash of the rounded local vertex coordinates, the faces (cyclic corner
    sequences of rounded coordinates, winding kept) and the edges (coordinate pairs), each sorted (order-free)."""
    if me is None or len(me.vertices) == 0:
        return None
    co = ["%s,%s,%s" % (_r(v.co.x), _r(v.co.y), _r(v.co.z)) for v in me.vertices]
    faces = []
    for poly in me.polygons:
        seq = [co[i] for i in poly.vertices]
        faces.append("(" + ";".join(min(tuple(seq[k:] + seq[:k]) for k in range(len(seq)))) + ")")
    edges = ["%s|%s" % tuple(sorted((co[e.vertices[0]], co[e.vertices[1]]))) for e in me.edges]
    payload = ";".join(sorted(co)) + "#" + "".join(sorted(faces)) + "#" + "/".join(sorted(edges))
    h = hashlib.sha1(payload.encode()).hexdigest()[:16]
    return "%d:%d:%d:%s" % (len(me.vertices), len(me.edges), len(me.polygons), h)


def matrix_signature(M):
    return ",".join(_r(M[i][j]) for i in range(3) for j in range(4))


def collection_signature(obj_sigs):
    return "%d:%s" % (len(obj_sigs), hashlib.sha1("|".join(sorted(obj_sigs)).encode()).hexdigest()[:20])


def object_matrix(ob, dg):
    """World matrix of ob in its own space: the depsgraph-evaluated one if ob is evaluated, else rebuilt from
    matrix_basis and the parent chain (a stored matrix_world can be stale for objects outside the view layer)."""
    current = ob
    suffix = Matrix.Identity(4)
    seen = set()
    while current is not None:
        budget.step()
        if current.as_pointer() in seen:
            raise SceneCycleError("Scene contains a cyclic object-parent chain")
        seen.add(current.as_pointer())
        evaluated = current.evaluated_get(dg)
        if evaluated is not current and evaluated.is_evaluated:
            return evaluated.matrix_world.copy() @ suffix
        if current.parent is None:
            return current.matrix_basis.copy() @ suffix
        suffix = current.matrix_parent_inverse @ current.matrix_basis @ suffix
        current = current.parent


def legacy_material_colour_key(ob):
    """Interpret the supplied pristine kit's legacy identifiers, never candidate material outputs."""
    out = []
    for s in ob.material_slots:
        m = s.material
        col = None
        if m is not None and m.node_tree is not None:
            for n in m.node_tree.nodes:
                if n.type == "BSDF_PRINCIPLED" and not n.inputs["Base Color"].is_linked:
                    col = tuple(n.inputs["Base Color"].default_value)[:3]
                    break
        if m is not None and col is None:
            col = tuple(m.diffuse_color)[:3]
        out.append("none" if col is None else ",".join("%.2f" % (round(c, 2) + 0.0) for c in col))
    return "|".join(out)


def bound_colour_signature(me, colours):
    return face_colour_signature(
        [tuple(vertex.co) for vertex in me.vertices],
        [(tuple(polygon.vertices), polygon.material_index) for polygon in me.polygons],
        colours)


def trusted_colour_bindings(fingerprints, ambiguous):
    """Read face bindings from the pristine kit; retain the supplied fingerprint identifiers unchanged."""
    bindings = {}
    with bpy.data.libraries.load('/home/user/input/kit.blend', link=False) as (source, target):
        target.objects = source.objects
    try:
        for obj in target.objects:
            if obj is None or obj.type != 'MESH':
                continue
            geometry = mesh_signature(obj.data)
            if geometry not in ambiguous:
                continue
            colours = legacy_material_colour_key(obj)
            legacy = geometry + '#' + colours
            if legacy not in fingerprints:
                raise InfrastructureError('Pristine kit colours do not match the supplied fingerprints')
            binding = (geometry, bound_colour_signature(obj.data, colours.split('|')))
            if binding in bindings and bindings[binding] != legacy:
                raise InfrastructureError('Pristine kit has conflicting face-colour bindings')
            bindings[binding] = legacy
    finally:
        for obj in target.objects:
            if obj is not None:
                bpy.data.objects.remove(obj, do_unlink=True)
    expected = {signature for signature in fingerprints if signature.split('#')[0] in ambiguous}
    if set(bindings.values()) != expected:
        raise InfrastructureError('Pristine kit is missing required face-colour bindings')
    return bindings
# -------------------------------------------------------------------------------------------------------------------


FINGERPRINT_VERSION = 3


def fingerprint_problems(fp):
    """Schema / version check of kit_fingerprints.json (same check in score.py): [] if usable."""
    if not isinstance(fp, dict):
        return ["not a JSON object"]
    bad = []
    if fp.get("version") != FINGERPRINT_VERSION:
        bad.append("version %r != %d" % (fp.get("version"), FINGERPRINT_VERSION))
    types = fp.get("types")
    if not (isinstance(types, list) and types and all(isinstance(t, str) for t in types)):
        bad.append("types: not a non-empty list of names")
        types = []
    for key, extra in (("mesh", {"door_leaf"}), ("collections", set())):
        d = fp.get(key)
        if not (isinstance(d, dict) and d):
            bad.append("%s: not a non-empty object" % key)
        elif not all(isinstance(k, str) and v in set(types) | extra for k, v in d.items()):
            bad.append("%s: signature -> unknown type" % key)
    amb = fp.get("colour_disambiguated", [])
    if not (isinstance(amb, list) and all(isinstance(x, str) for x in amb)):
        bad.append("colour_disambiguated: not a list of signatures")
    return bad


class InfrastructureError(Exception):
    pass


def node_tree_uses_is_viewport(tree, seen=None):
    seen = set() if seen is None else seen
    pending = [tree] if tree is not None else []
    while pending:
        budget.step()
        current = pending.pop()
        if current.as_pointer() in seen:
            continue
        seen.add(current.as_pointer())
        for node in current.nodes:
            budget.step()
            if node.bl_idname == "GeometryNodeIsViewport":
                return True
            if getattr(node, "node_tree", None) is not None:
                pending.append(node.node_tree)
    return False


def render_state_modifiers():
    """Set every modifier to its render state (geometry is then evaluated as rendered) and return the pointers of
    the objects whose viewport and render geometry can differ (never recognised as kit pieces)."""
    mismatch = set()
    for ob in bpy.data.objects:
        for m in ob.modifiers:
            diff = m.show_viewport != m.show_render
            if m.type in ("SUBSURF", "MULTIRES") and m.levels != m.render_levels:
                diff = True
                try:
                    m.levels = m.render_levels
                except Exception:  # noqa  (linked library data may be read-only; the object is rejected anyway)
                    pass
            if m.type == "NODES" and node_tree_uses_is_viewport(getattr(m, "node_group", None)):
                diff = True
            if m.show_viewport != m.show_render:
                try:
                    m.show_viewport = m.show_render
                except Exception:  # noqa
                    pass
            if diff:
                mismatch.add(ob.as_pointer())
    return mismatch


try:
    try:
        with open(FP_PATH) as f:
            FP = json.load(f)
        problems = fingerprint_problems(FP)
    except Exception as e:  # noqa
        problems = ["unreadable: %r" % (e,)]
    if problems:
        raise InfrastructureError("kit_fingerprints.json invalid: " + "; ".join(problems))
    MESH_FP = FP["mesh"]
    COLL_FP = FP["collections"]
    AMBIG = set(FP.get("colour_disambiguated", []))
    KIT_TYPES = set(FP["types"])
    COLOUR_BINDINGS = trusted_colour_bindings(MESH_FP, AMBIG)
    # The dependency graph evaluates in viewport mode. Preserve the eligibility flags before
    # enabling render-only geometry in this disposable Blender process for modifier evaluation.
    viewport_disabled = set()
    for items in (bpy.data.collections, bpy.data.objects):
        for item in items:
            if item.hide_viewport:
                viewport_disabled.add(item.as_pointer())
                if not item.hide_render:
                    item.hide_viewport = False
    MISMATCH = render_state_modifiers()
    bpy.context.view_layer.update()
    DG = bpy.context.evaluated_depsgraph_get()
    MATERIAL_TARGET = 'CYCLES' if bpy.context.scene.render.engine == 'CYCLES' else 'EEVEE'
    MATERIAL_OVERRIDE = bpy.context.view_layer.material_override
    MATERIAL_CONTEXTS = MaterialContexts(DG, bpy.data.materials)
    PALETTE = sorted({tuple(float(value) for value in colour.split(','))
                      for signature in MESH_FP if '#' in signature
                      for colour in signature.split('#')[1].split('|') if colour != 'none'})
    PROBES = SurfaceProbe(Path(argv[2]) if len(argv) > 2 else Path(OUT).parent / 'surface-evidence', MATERIAL_TARGET)
    material_cache = {}
    context_cache = {}
    probe_cache = {}

    def surface_states(mesh, obj, geometry, matrix, parent):
        materials = [MATERIAL_OVERRIDE or slot.material for slot in obj.material_slots]
        states = {}
        used = {face.material_index for face in mesh.polygons}
        for index in sorted(used):
            material = materials[index] if index < len(materials) else MATERIAL_OVERRIDE
            pointer = material.as_pointer() if material is not None else None
            if pointer not in material_cache:
                material_cache[pointer] = effective_surface(material, MATERIAL_TARGET)
                context_cache[pointer] = contextual_material(material)
            state = material_cache[pointer]
            bindings = MATERIAL_CONTEXTS.get(obj, matrix, parent) if context_cache[pointer] else None
            if bindings is not None:
                bindings = dict(bindings, object_info=dict(bindings['object_info'], **{
                    'Material Index': float(material.pass_index)}))
                world_points = [matrix @ vertex.co for vertex in mesh.vertices]
                bindings['position_bounds'] = tuple((min(point[axis] for point in world_points),
                                                     max(point[axis] for point in world_points)) for axis in range(3))
                state = effective_surface(material, MATERIAL_TARGET, bindings)
            opacity, colour = state['opacity'], state['colour']
            fraction = None if opacity is None else float(opacity > 0.02)
            needs_colour = geometry in AMBIG and colour is None and fraction != 0 and material is not None
            if fraction is None or needs_colour:
                slots = tuple(slot for slot in sorted(used)
                              if (materials[slot] if slot < len(materials) else MATERIAL_OVERRIDE) == material)
                surface_key = (tuple(face.material_index for face in mesh.polygons),
                               tuple((layer.name, tuple(tuple(loop.uv) for loop in layer.data))
                                     for layer in mesh.uv_layers))
                context_key = bindings['key'] if bindings is not None else None
                cache_key = (context_key, geometry, pointer, slots, surface_key, needs_colour)
                if cache_key not in probe_cache:
                    probe_cache[cache_key] = PROBES.inspect(mesh, material, slots, PALETTE, needs_colour,
                                                          obj, matrix, bindings)
                measured_fraction, measured_colour = probe_cache[cache_key]
                if fraction is None:
                    fraction = measured_fraction
                if needs_colour:
                    colour = measured_colour
            states[index] = {'visible_fraction': fraction, 'colour': colour_key(colour)}
        return states

    def base(n):
        return re.sub(r"\.\d{3,}$", "", n)

    sig_cache = {}

    def object_mesh_signature(ob, matrix, parent=()):
        """Signature of the object's EVALUATED mesh (modifiers in their render state, shape keys, geometry nodes
        applied), including actual face-bound colours for banner walls. None for inconsistent objects."""
        return evaluated_signature(ob, matrix, parent)[0]

    def local_bounds(me):
        if me is None or len(me.polygons) == 0:
            return None
        indices = {index for polygon in me.polygons for index in polygon.vertices}
        xs = [me.vertices[index].co.x for index in indices]
        ys = [me.vertices[index].co.y for index in indices]
        zs = [me.vertices[index].co.z for index in indices]
        return (min(xs), min(ys), min(zs)), (max(xs), max(ys), max(zs))

    def mesh_evidence(me, ob, matrix, parent):
        sig = mesh_signature(me)
        if me is None or not len(me.polygons):
            return sig, None, []
        states = surface_states(me, ob, sig, matrix, parent)
        colours = [states.get(index, {}).get('colour', 'none') for index in range(max(states) + 1)]
        visible_slots = {index for index, state in states.items() if state['visible_fraction'] > 0}
        content_visible = all(state['visible_fraction'] >= 0.98 for state in states.values())
        if sig in AMBIG:
            sig = COLOUR_BINDINGS.get((sig, bound_colour_signature(me, colours)))
        if not content_visible:
            sig = None
        surfaces = mesh_surfaces(me, visible_slots)
        return sig, local_bounds(me) if surfaces else None, surfaces

    def mesh_surfaces(mesh, visible_slots=None):
        if mesh is None or not len(mesh.polygons):
            return []
        mesh.calc_loop_triangles()
        selected = [triangle for triangle in mesh.loop_triangles
                    if visible_slots is None or mesh.polygons[triangle.polygon_index].material_index in visible_slots]
        triangles = [tuple(tuple(mesh.vertices[index].co) for index in triangle.vertices) for triangle in selected]
        return surface_components(triangles, [tuple(triangle.vertices) for triangle in selected])

    realize_group = None

    def rendered_surface_evidence(ob, evaluated, matrix, parent):
        """Inspect all mesh surfaces, realizing procedural instances on a temporary evaluation copy."""
        try:
            geometry = evaluated.evaluated_geometry()
        except TypeError as error:
            if not str(error).startswith('Expected a geometry object, not '):
                raise
            return None, None, []
        instances = geometry.instances_pointcloud()
        if instances is None or not len(instances.points):
            return mesh_evidence(geometry.mesh, evaluated, matrix, parent)
        global realize_group
        if realize_group is None:
            realize_group = bpy.data.node_groups.new('verification surface realization', 'GeometryNodeTree')
            realize_group.interface.new_socket(name='Geometry', in_out='INPUT', socket_type='NodeSocketGeometry')
            realize_group.interface.new_socket(name='Geometry', in_out='OUTPUT', socket_type='NodeSocketGeometry')
            incoming = realize_group.nodes.new('NodeGroupInput')
            realization = realize_group.nodes.new('GeometryNodeRealizeInstances')
            outgoing = realize_group.nodes.new('NodeGroupOutput')
            realize_group.links.new(incoming.outputs['Geometry'], realization.inputs['Geometry'])
            realize_group.links.new(realization.outputs['Geometry'], outgoing.inputs['Geometry'])
        proxy = ob.copy()
        try:
            proxy.parent = None
            proxy.matrix_world = object_matrix(ob, DG)
            proxy.hide_viewport = False
            proxy.hide_render = False
            proxy.modifiers.new('verification surface realization', 'NODES').node_group = realize_group
            bpy.context.scene.collection.objects.link(proxy)
            bpy.context.view_layer.update()
            rendered = proxy.evaluated_get(DG)
            realized_geometry = rendered.evaluated_geometry()
            remaining = realized_geometry.instances_pointcloud()
            if remaining is not None and len(remaining.points):
                raise InfrastructureError('Surface instance realization was incomplete')
            return mesh_evidence(realized_geometry.mesh, ob, matrix, parent)
        finally:
            bpy.data.objects.remove(proxy, do_unlink=True)
            bpy.context.view_layer.update()

    def evaluated_signature(ob, matrix, parent=()):
        """Signature, local bounds and connected rendered surface components."""
        ev = ob.evaluated_get(DG)
        contextual = any(contextual_material(MATERIAL_OVERRIDE or slot.material) for slot in ev.material_slots)
        key = (ob.as_pointer(), matrix_key(matrix), path_key(parent)) if contextual else ob.as_pointer()
        if key not in sig_cache:
            if ev is not ob and ev.is_evaluated:
                sig, bb, surfaces = rendered_surface_evidence(ob, ev, matrix, parent)
            elif ob.type == 'MESH':
                sig, bb, surfaces = mesh_evidence(ob.data, ob, matrix, parent)
                if any(m.show_viewport or m.show_render for m in ob.modifiers) or \
                        getattr(ob.data, "shape_keys", None) is not None:
                    sig = None         # not evaluated by the depsgraph and not equal to its base mesh
            else:
                try:
                    try:
                        me = ob.to_mesh()
                    except RuntimeError as error:
                        if str(error).strip() != 'Error: Object does not have geometry data':
                            raise
                        me = None
                    _, bb, surfaces = mesh_evidence(me, ob, matrix, parent)
                    sig = None
                finally:
                    ob.to_mesh_clear()
            if ob.as_pointer() in MISMATCH:
                sig = None             # viewport and render geometry can differ: never a kit piece
            sig_cache[key] = (sig, bb, surfaces)
        return sig_cache[key]

    def render_visible(ob):
        return not ob.hide_render and getattr(ob, "visible_camera", True)

    def viewport_enabled(item):
        return item.as_pointer() not in viewport_disabled

    def visible_objects(coll):
        """Deduplicate render-visible instance members, retaining any viewport-enabled path."""
        out, viewport, hidden = {}, set(), set()

        def expand_collection(entry):
            collection, parent_enabled = entry
            enabled = parent_enabled and viewport_enabled(collection)
            for obj in collection.objects:
                budget.step()
                pointer = obj.as_pointer()
                if render_visible(obj):
                    out[pointer] = obj
                    if enabled and viewport_enabled(obj):
                        viewport.add(pointer)
                else:
                    hidden.add(pointer)
            return collection.as_pointer(), ((child, enabled) for child in collection.children if not child.hide_render)

        walk_expanded([(coll, True)], expand_collection, budget)
        return list(out.values()), viewport, len(hidden)

    coll_cache = {}

    def collection_type(c, matrix, parent, objects):
        """Kit type whose visible collection content (objects, evaluated meshes, internal transforms relative to the
        instance offset) c reproduces, or None."""
        contextual = any(contextual_material(MATERIAL_OVERRIDE or slot.material)
                         for obj in objects for slot in obj.evaluated_get(DG).material_slots)
        key = (c.as_pointer(), matrix_key(matrix), path_key(parent)) if contextual else c.as_pointer()
        if key not in coll_cache:
            off = Matrix.Translation(-Vector(c.instance_offset))
            sigs = []
            for ob in objects:
                if ob.type == "MESH":
                    ms = object_mesh_signature(ob, matrix @ off @ object_matrix(ob, DG), parent)
                    if ms is None:
                        sigs = None
                        break
                    sigs.append(ms + "@" + matrix_signature(off @ object_matrix(ob, DG)))
                else:
                    sigs.append(ob.type + "@" + matrix_signature(off @ object_matrix(ob, DG)))
            coll_cache[key] = COLL_FP.get(collection_signature(sigs)) if sigs else None
        return coll_cache[key]

    pieces = []
    obstacles = []
    ignored = {}
    warnings = []
    cos5 = math.cos(math.radians(5.0))
    ORTHO_TOL = 0.01

    def emit(t, M, src, credit=True):
        loc = M.to_translation()
        R = M.to_3x3()
        cols = [R.col[i].copy() for i in range(3)]
        sc = [c.length for c in cols]
        det = R.determinant()
        zax = cols[2].normalized() if sc[2] > 1e-9 else Vector((0, 0, 0))
        upright = zax.z >= cos5
        scale_ok = all(abs(s - 1.0) <= 0.05 for s in sc) and det > 0
        sheared = min(sc) <= 1e-9 or any(abs(cols[a].dot(cols[b])) / (sc[a] * sc[b]) > ORTHO_TOL
                                         for (a, b) in ((0, 1), (0, 2), (1, 2)))
        yaw = math.degrees(math.atan2(R[1][0], R[0][0]))
        piece = dict(type=t, x=round(loc.x, 5), y=round(loc.y, 5), z=round(loc.z, 5), yaw=round(yaw, 4),
                     upright=bool(upright), scale_ok=bool(scale_ok), sheared=bool(sheared), src=src)
        if credit:
            pieces.append(piece)
        return piece

    def add_obstacle(ob, M, piece=None, parent=()):
        """Physical rendered surfaces, independently of whether this object earns piece credit."""
        bb = evaluated_signature(ob, M, parent)[1]
        if bb is None:
            return
        (x0, y0, z0), (x1, y1, z1) = bb
        pts = [M @ Vector((x, y, z)) for x in (x0, x1) for y in (y0, y1) for z in (z0, z1)]
        if not all(math.isfinite(c) for p in pts for c in p):
            return
        obstacle = dict(x0=round(min(p.x for p in pts), 4), x1=round(max(p.x for p in pts), 4),
                              y0=round(min(p.y for p in pts), 4), y1=round(max(p.y for p in pts), 4),
                              z0=round(min(p.z for p in pts), 4), z1=round(max(p.z for p in pts), 4))
        obstacle['surfaces'] = [dict(closed=component['closed'], triangles=[
            [tuple(round(coordinate, 6) for coordinate in M @ Vector(point)) for point in triangle]
            for triangle in component['triangles']]) for component in evaluated_signature(ob, M, parent)[2]]
        if piece is not None:
            pose = dict(piece, type='door') if piece['type'] == 'door_leaf' else piece
            slot, quarter_turn = snap(pose)
            if slot is not None:
                if piece['type'] == 'stairs':
                    obstacle['stair_support'] = [slot[0] / 2, slot[1] / 2, slot[2] * 3, quarter_turn]
                    obstacle['stair_matrix'] = [list(row) for row in M]
                if piece['type'] in ('floor', 'floor_grate'):
                    obstacle['floor_support'] = [slot[0] / 2, slot[1] / 2, slot[2] * 3, piece['z']]
                if MESH_FP.get(object_mesh_signature(ob, M, parent)) == 'door_leaf':
                    obstacle['dynamic_door'] = True
        obstacles.append(obstacle)

    def count(k):
        ignored[k] = ignored.get(k, 0) + 1

    def handle(entry):
        ob, M, credit, parent, viewport = entry
        if not render_visible(ob):
            count("hidden")
        elif ob.type == "EMPTY" and ob.instance_type == "COLLECTION" and ob.instance_collection is not None:
            c = ob.instance_collection
            if c.hide_render:
                count("hidden_collection_instance")
                return
            parent = parent + (ob,)
            objects, enabled, hidden = visible_objects(c)
            consistent = viewport and len(enabled) == len(objects)
            t = collection_type(c, M, parent, objects) if consistent else None
            if t is not None:
                piece = emit(t, M, "instance", credit)
                transform = M @ Matrix.Translation(-Vector(c.instance_offset))
                for child in objects:
                    add_obstacle(child, transform @ object_matrix(child, DG), piece, parent)
            else:
                if consistent and base(c.name) in KIT_TYPES:
                    warnings.append("collection named like a kit piece without the kit piece's content: expanded")
                ignored["hidden"] = ignored.get("hidden", 0) + hidden
                transform = M @ Matrix.Translation(-Vector(c.instance_offset))
                return c.as_pointer(), ((child, transform @ object_matrix(child, DG), credit, parent,
                                         viewport and child.as_pointer() in enabled) for child in objects)
        elif not viewport:
            # No kit credit or support/door collision exemptions for render-only surfaces.
            if evaluated_signature(ob, M, parent)[1] is not None:
                count("render_only_surface")
                warnings.append("Render-visible geometry disabled in the viewport contributes only to collision checks")
                add_obstacle(ob, M, parent=parent)
        elif ob.type == "MESH":
            sig = object_mesh_signature(ob, M, parent)
            t = MESH_FP.get(sig) if sig else None
            if t is None:
                if ob.as_pointer() in MISMATCH:
                    count("render_viewport_mismatch_mesh")
                    warnings.append("mesh object(s) whose modifiers differ between viewport and render: "
                                    "not recognised")
                else:
                    count("unknown_mesh")
                add_obstacle(ob, M, parent=parent)
            elif t == "door_leaf":
                piece = emit("door_leaf", M @ Matrix.Translation((0.6, 0.0, 0.0)), "mesh", credit)
                add_obstacle(ob, M, piece, parent)
            else:
                piece = emit(t, M, "mesh", credit)
                add_obstacle(ob, M, piece, parent)
        else:
            count(ob.type.lower())
            add_obstacle(ob, M, parent=parent)

    def level_layer_collections(lc, coll, enabled, out):
        """Every layer collection of coll at or below lc, with whether its whole path from the scene collection
        (lc included) is enabled: nothing excluded from the view layer, nothing 'Disable in Renders' /
        'Disable in Viewports'."""
        def expand_layer(entry):
            layer, parent_enabled = entry
            ok = parent_enabled and not layer.exclude and not layer.collection.hide_render and viewport_enabled(layer.collection)
            if layer.collection == coll:
                out.append((layer, ok))
            return layer.as_pointer(), ((child, ok) for child in layer.children)

        walk_expanded([(lc, enabled)], expand_layer, budget)
        return out

    scene = bpy.context.scene
    view_layer = bpy.context.view_layer
    in_scene = set()

    def expand_scene_collection(collection):
        in_scene.add(collection.as_pointer())
        return collection.as_pointer(), iter(collection.children)

    walk_expanded(scene.collection.children, expand_scene_collection, budget)
    cands = sorted((c for c in bpy.data.collections if base(c.name) == "LEVEL"),
                   key=lambda c: (c.name != "LEVEL", c.name))
    linked = [c for c in cands if c.as_pointer() in in_scene]
    if not cands:
        write(dict(error="no LEVEL collection in final.blend"))
    elif not linked:
        write(dict(error="LEVEL collection is not linked into the active scene %r" % scene.name))
    else:
        level = linked[0]
        paths = []
        for ch in view_layer.layer_collection.children:   # below the scene collection (never excluded / disabled)
            level_layer_collections(ch, level, True, paths)
        enabled = [lc for (lc, ok) in paths if ok]
        if not enabled:
            write(dict(error="LEVEL collection (or a parent collection of it) is excluded from the view layer or "
                             "disabled in renders / viewports"))
        else:
            def enabled_layer_objects(layers):
                found, viewport, seen_layers = {}, set(), set()
                pending = [(layer, True) for layer in layers]
                while pending:
                    budget.step()
                    layer, parent_enabled = pending.pop()
                    if layer.as_pointer() in seen_layers:
                        continue
                    seen_layers.add(layer.as_pointer())
                    if layer.exclude or layer.collection.hide_render:
                        continue
                    enabled_path = parent_enabled and viewport_enabled(layer.collection)
                    for obj in layer.collection.objects:
                        budget.step()
                        found[obj.as_pointer()] = obj
                        if enabled_path and viewport_enabled(obj):
                            viewport.add(obj.as_pointer())
                    pending.extend((child, enabled_path) for child in layer.children)
                return found, viewport

            _, delivered = enabled_layer_objects(enabled)
            physical, viewport = enabled_layer_objects([view_layer.layer_collection])
            roots = [(obj, object_matrix(obj, DG), pointer in delivered, (), pointer in viewport)
                     for pointer, obj in physical.items()]
            walk_expanded(roots, handle, budget)
            write(dict(pieces=pieces, obstacles=obstacles, ignored_objects=ignored, warnings=sorted(set(warnings)),
                       surface_probes=PROBES.records,
                       level=level.name, scene=scene.name))
except SceneCycleError as e:
    write(dict(error=str(e)))
except (InfrastructureError, TraversalBudgetExceeded) as e:
    write(dict(error=str(e), infrastructure_error=True))
except Exception as e:  # noqa  -- a fault of this script, not of the deliverable
    write(dict(error="extractor exception: %r" % (e,), infrastructure_error=True))
