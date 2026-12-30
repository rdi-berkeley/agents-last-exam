"""Compare the model.blend Blender renders with the submitted OBJ in millimeters.

The model.blend side uses physical scene units and Blender's render evaluation of the
active view layer (a render through an engine that only collects the evaluated surfaces), so the
model is what Blender renders, as the instruction states. Objects, collections and modifiers
disabled for rendering, and collections excluded from the view layer, are not part of it; objects
and collections hidden only in the viewport are; an object linked into several collections counts
when one of them renders; modifiers and other quality settings take their render values. This is
what the OBJ exporter writes in its Render evaluation mode. v1.1 took the viewport evaluation with
modifiers switched by their render toggle, so a model exported as the instruction says scored 0
when a part was hidden only in the viewport or sat in a collection disabled for rendering.
"""

import argparse
from collections import Counter
import json
from pathlib import Path
import sys

import bpy
from mathutils import Vector
from mathutils.bvhtree import BVHTree
from mathutils.kdtree import KDTree
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from north_facade import north_facade


def native_millimeters(points, units):
    factor = 1.0 if units.system == "NONE" else 1000.0 * units.scale_length
    if not np.isfinite(factor) or factor <= 0:
        raise ValueError("Invalid Blender scene unit scale")
    return points * factor, {"unit_system": units.system, "mm_per_blender_unit": factor}


def explicit_glazing(material):
    """Recognize clear glass/transparent surface shaders, not material names or viewport colors."""
    if material is None or not material.use_nodes or material.node_tree is None:
        return False
    output = material.node_tree.get_output_node('CYCLES')
    if not output or not output.inputs['Surface'].is_linked:
        return False
    shader = output.inputs['Surface'].links[0].from_node
    if shader.mute:
        return False
    if shader.type in {'BSDF_GLASS', 'BSDF_TRANSPARENT', 'BSDF_REFRACTION'}:
        return True
    if shader.type != 'BSDF_PRINCIPLED':
        return False
    alpha = shader.inputs['Alpha']
    transmission = shader.inputs['Transmission Weight']
    metallic = shader.inputs['Metallic']
    return ((not alpha.is_linked and alpha.default_value < 0.5) or
            (not transmission.is_linked and not metallic.is_linked and
             transmission.default_value * (1 - metallic.default_value) > 0.5))


def evaluated_surface(graph=None):
    vertices = []
    triangles = []
    glazed = []
    native = graph is not None
    graph = graph or bpy.context.evaluated_depsgraph_get()
    for instance in graph.object_instances:
        instance_object = instance.object
        if instance_object.hide_render or instance_object.type not in {"MESH", "CURVE", "SURFACE", "FONT", "META"}:
            continue
        mesh = instance_object.to_mesh()
        if mesh is None:
            continue
        try:
            mesh.calc_loop_triangles()
            offset = len(vertices)
            vertices.extend(tuple(instance.matrix_world @ vertex.co) for vertex in mesh.vertices)
            glass_slots = {index for index, slot in enumerate(instance_object.material_slots)
                           if native and explicit_glazing(slot.material)}
            for triangle in mesh.loop_triangles:
                if triangle.material_index in glass_slots:
                    glazed.append(len(triangles))
                triangles.append(tuple(offset + index for index in triangle.vertices))
        finally:
            instance_object.to_mesh_clear()
    points = np.asarray(vertices, dtype=np.float64)
    faces = np.asarray(triangles, dtype=np.int64)
    if not len(faces) or not np.isfinite(points).all():
        raise ValueError("Geometry must contain finite, nonempty surfaces")
    return points, faces, glazed


class RenderedSurface(bpy.types.RenderEngine):
    """A render engine that keeps the surfaces of the render depsgraph instead of drawing them."""

    bl_idname = "VALIDATE_NATIVE_SURFACE"
    bl_label = "Rendered surface"
    result = None

    def render(self, depsgraph):
        try:
            type(self).result = evaluated_surface(depsgraph)
        except Exception as error:  # noqa: BLE001 - Blender swallows exceptions raised in render()
            type(self).result = error


def rendered_surface():
    """The evaluated surfaces of the active view layer as Blender renders them."""
    scene = bpy.context.scene
    view_layer = bpy.context.view_layer
    view_layer.use = True
    camera = bpy.data.objects.new("validate_native_camera", bpy.data.cameras.new("validate_native_camera"))
    scene.collection.objects.link(camera)
    scene.camera = camera
    render = scene.render
    render.engine = RenderedSurface.bl_idname
    render.resolution_x = render.resolution_y = 4
    render.resolution_percentage = 100
    render.use_compositing = render.use_sequencer = render.use_multiview = False
    RenderedSurface.result = None
    bpy.ops.render.render(write_still=False, layer=view_layer.name, scene=scene.name)
    result = RenderedSurface.result
    if isinstance(result, Exception):
        raise result
    if result is None:
        raise RuntimeError(f"Blender rendered with {scene.render.engine}, not {RenderedSurface.bl_idname}")
    return result


def corresponding_triangles(source, source_faces, target, target_faces):
    if len(source_faces) != len(target_faces):
        return None
    tree = KDTree(len(target))
    for index, point in enumerate(target):
        tree.insert(Vector(point), index)
    tree.balance()
    queries = [tree.find(Vector(point)) for point in source]
    maximum = max(query[2] for query in queries)
    if maximum > 1.0:
        return None
    source_labels = [query[1] for query in queries]
    target_labels = [tree.find(Vector(point))[1] for point in target]
    source_triangles = Counter(tuple(sorted(source_labels[index] for index in face)) for face in source_faces)
    target_triangles = Counter(tuple(sorted(target_labels[index] for index in face)) for face in target_faces)
    return maximum if source_triangles == target_triangles else None


def triangle_distances(points, triangles):
    offsets = np.asarray(points)[..., None, :] - triangles
    edges = np.roll(triangles, -1, axis=1) - triangles
    lengths = np.sum(edges * edges, axis=2)
    factors = np.divide(np.sum(offsets * edges, axis=2), lengths, out=np.zeros_like(lengths), where=lengths > 0)
    residuals = offsets - np.clip(factors, 0, 1)[..., None] * edges
    edge_distances = np.sum(residuals * residuals, axis=2).min(axis=1)
    normals = np.cross(edges[:, 0], -edges[:, 2])
    normal_squared = np.sum(normals * normals, axis=1)
    numerators = np.sum(np.cross(offsets, np.roll(offsets, -1, axis=1)) * normals[:, None, :], axis=2)
    inside = (numerators >= -1e-12 * normal_squared[:, None]).all(axis=1) & (normal_squared > 1e-24)
    signed = np.sum(offsets[:, 0] * normals, axis=1)
    plane_distances = np.divide(signed * signed, normal_squared, out=np.full_like(signed, np.inf), where=normal_squared > 1e-24)
    return np.sqrt(np.where(inside, np.minimum(edge_distances, plane_distances), edge_distances))


def sampled_distance(source, source_faces, target, target_faces, origin):
    source = source - origin
    target = target - origin
    tree = BVHTree.FromPolygons([Vector(point) for point in target], target_faces.tolist(), all_triangles=True)
    source_triangles = source[source_faces]
    areas = np.linalg.norm(np.cross(source_triangles[:, 1] - source_triangles[:, 0], source_triangles[:, 2] - source_triangles[:, 0]), axis=1)
    useful = areas > 1e-6
    if not useful.any():
        raise ValueError("Geometry contains no nondegenerate surfaces")
    generator = np.random.default_rng(1729)
    selected = source_triangles[generator.choice(len(areas), 12000, p=areas / areas.sum())]
    first = np.sqrt(generator.random((len(selected), 1)))
    second = generator.random((len(selected), 1))
    samples = (1 - first) * selected[:, 0] + first * (1 - second) * selected[:, 1] + first * second * selected[:, 2]
    queries = np.vstack((source[np.unique(source_faces[useful])], source_triangles[useful].mean(axis=1), samples))
    nearest_faces = []
    for point in queries:
        nearest = tree.find_nearest(Vector(point))
        if nearest[0] is None:
            raise ValueError("Surface comparison failed")
        nearest_faces.append(nearest[2])
    target_triangles = target[target_faces]
    distances = triangle_distances(queries, target_triangles[nearest_faces])
    largest = float(distances[distances <= 1].max(initial=0))
    lower = target_triangles.min(axis=1)
    upper = target_triangles.max(axis=1)
    for index in np.flatnonzero(distances > 1):
        point = queries[index]
        outside = np.maximum(np.maximum(lower - point, point - upper), 0)
        candidates = np.sum(outside * outside, axis=1) <= distances[index] ** 2 + 1e-8
        exact = float(triangle_distances(point, target_triangles[candidates]).min())
        largest = max(largest, exact)
        if largest > 1:
            return largest
    return largest


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--obj", required=True)
    parser.add_argument("--blend", required=True)
    parser.add_argument("--report", required=True)
    args = parser.parse_args(sys.argv[sys.argv.index("--") + 1:])
    try:
        bpy.ops.wm.open_mainfile(filepath=args.blend, load_ui=False, use_scripts=False)
        native_points, native_faces, glazed = rendered_surface()
        native_points, units = native_millimeters(native_points, bpy.context.scene.unit_settings)
        bpy.ops.wm.read_factory_settings(use_empty=True)
        bpy.ops.wm.obj_import(filepath=args.obj, forward_axis="Y", up_axis="Z")
        obj_points, obj_faces, _ = evaluated_surface()
        origin = native_points.mean(axis=0)
        equivalent = corresponding_triangles(native_points - origin, native_faces, obj_points - origin, obj_faces)
        distances = {"native_to_obj_mm": equivalent, "obj_to_native_mm": equivalent}
        if equivalent is None:
            distances = {
                "native_to_obj_mm": sampled_distance(native_points, native_faces, obj_points, obj_faces, origin),
                "obj_to_native_mm": sampled_distance(obj_points, obj_faces, native_points, native_faces, origin),
            }
        report = {"valid": max(distances.values()) <= 1.0, "tolerance_mm": 1.0, **units, **distances,
                  "native_triangles": len(native_faces), "obj_triangles": len(obj_faces),
                  "explicit_glazing_triangles": len(glazed)}
        if report['valid'] and glazed:
            mask = np.zeros(len(native_faces), dtype=bool)
            mask[glazed] = True
            report['opaque_north_facade'] = north_facade(native_points, native_faces, mask)
    except (ValueError, RuntimeError, OSError) as error:
        report = {"valid": False, "error": str(error)}
    Path(args.report).write_text(json.dumps(report, indent=2))
    print(json.dumps(report))
    if not report["valid"]:
        raise SystemExit(2)


if __name__ == "__main__":
    bpy.utils.register_class(RenderedSurface)
    main()
