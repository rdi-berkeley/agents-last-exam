from pathlib import Path

import bmesh
import bpy
from mathutils import Vector
import numpy as np

from material_surface import uniform_value


class SurfaceProbe:
    def __init__(self, directory, target):
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)
        self.records = []
        self.scene = None
        self.target = target
        self.frame = bpy.context.scene.frame_current
        self.subframe = bpy.context.scene.frame_subframe

    def setup(self):
        if self.scene is not None:
            return
        self.scene = bpy.data.scenes.new('controlled surface evidence')
        self.scene.frame_set(self.frame, subframe=self.subframe)
        self.scene.render.engine = 'CYCLES'
        self.scene.cycles.device = 'CPU'
        self.scene.cycles.samples = 8
        self.scene.cycles.use_denoising = False
        self.scene.cycles.seed = 1729
        self.scene.cycles.film_transparent_glass = True
        self.scene.render.threads_mode = 'FIXED'
        self.scene.render.threads = 4
        self.scene.render.resolution_x = 64
        self.scene.render.resolution_y = 64
        self.scene.render.resolution_percentage = 100
        self.scene.render.film_transparent = True
        self.scene.render.image_settings.file_format = 'OPEN_EXR'
        self.scene.render.image_settings.color_mode = 'RGBA'
        self.scene.render.image_settings.color_depth = '32'
        self.scene.view_settings.view_transform = 'Standard'
        self.scene.world = bpy.data.worlds.new('controlled white illumination')
        self.scene.world.use_nodes = True
        background = self.scene.world.node_tree.nodes.get('Background')
        background.inputs['Color'].default_value = (1, 1, 1, 1)
        background.inputs['Strength'].default_value = 1
        self.camera = bpy.data.objects.new('surface evidence camera', bpy.data.cameras.new('surface evidence camera'))
        self.camera.data.type = 'ORTHO'
        self.scene.collection.objects.link(self.camera)
        self.scene.camera = self.camera
        self.control = bpy.data.materials.new('opaque coverage control')
        self.control.use_nodes = True
        nodes = self.control.node_tree.nodes
        emission = nodes.new('ShaderNodeEmission')
        emission.inputs['Color'].default_value = (1, 1, 1, 1)
        self.control.node_tree.links.new(emission.outputs[0], self.control.node_tree.get_output_node('CYCLES').inputs['Surface'])

    def pixels(self, name):
        path = self.directory / (name + '.exr')
        self.scene.render.filepath = str(path)
        bpy.ops.render.render(scene=self.scene.name, write_still=True)
        image = bpy.data.images.load(str(path), check_existing=False)
        try:
            values = np.empty(len(image.pixels), dtype=np.float32)
            image.pixels.foreach_get(values)
            return values.reshape((-1, 4))
        finally:
            bpy.data.images.remove(image)
            path.unlink()

    def pigment_material(self, material):
        copied = material.copy()
        groups = []
        if not copied.use_nodes:
            copied.use_nodes = True
            tree = copied.node_tree
            emission = tree.nodes.new('ShaderNodeEmission')
            emission.inputs['Color'].default_value = material.diffuse_color
            tree.links.new(emission.outputs[0], tree.get_output_node('CYCLES').inputs['Surface'])
            return copied, groups
        pending = [copied.node_tree]
        mapped = {}
        while pending:
            tree = pending.pop()
            for node in list(tree.nodes):
                if node.type == 'GROUP' and node.node_tree is not None:
                    key = node.node_tree.as_pointer()
                    if key not in mapped:
                        mapped[key] = node.node_tree.copy()
                        groups.append(mapped[key])
                        pending.append(mapped[key])
                    node.node_tree = mapped[key]
                colour = node.inputs.get('Base Color') if node.type == 'BSDF_PRINCIPLED' else node.inputs.get('Color')
                outgoing = next((socket for socket in node.outputs if socket.type == 'SHADER'), None)
                if colour is None or outgoing is None or node.type in ('BSDF_TRANSPARENT', 'HOLDOUT', 'GROUP', 'EMISSION'):
                    continue
                emission = tree.nodes.new('ShaderNodeEmission')
                if colour.is_linked:
                    tree.links.new(colour.links[0].from_socket, emission.inputs['Color'])
                else:
                    emission.inputs['Color'].default_value = colour.default_value
                for link in list(outgoing.links):
                    tree.links.new(emission.outputs[0], link.to_socket)
        return copied, groups

    def sample_views(self, proxy, rendered_material, pigment, centre, radius, probe_id, resolution):
        self.scene.render.resolution_x = resolution
        self.scene.render.resolution_y = resolution
        visible, total, colours = 0, 0, []
        for index, direction in enumerate(((1, 0, 0), (-1, 0, 0), (0, 1, 0), (0, -1, 0), (0, 0, 1), (0, 0, -1))):
            self.camera.location = centre + Vector(direction) * max(1, radius * 4)
            self.camera.rotation_euler = (centre - self.camera.location).to_track_quat('-Z', 'Y').to_euler()
            proxy.data.materials[0] = self.control
            control = self.pixels('control')
            proxy.data.materials[0] = rendered_material
            candidate = self.pixels('candidate')
            mask = control[:, 3] > 0.95
            present = candidate[:, 3] > 0.02
            total += int(mask.sum())
            visible += int((mask & present).sum())
            if pigment is not None and np.any(mask & present):
                proxy.data.materials[0] = pigment
                pigment_pixels = self.pixels('pigment')
                colour_mask = (control[:, 3] > 0.999) & present
                if np.any(colour_mask):
                    pigment_colours = pigment_pixels[:, :3] / np.maximum(pigment_pixels[:, 3:4], 1e-8)
                    colours.append(pigment_colours[colour_mask])
            if probe_id < 16:
                image = bpy.data.images.new('surface probe evidence', width=128, height=64, alpha=True)
                try:
                    factor = resolution // 64
                    thumbnails = [pixels.reshape((64, factor, 64, factor, 4)).mean(axis=(1, 3))
                                  for pixels in (control, candidate)]
                    image.pixels.foreach_set(np.concatenate(thumbnails, axis=1).ravel())
                    image.filepath_raw = str(self.directory / f'probe-{probe_id:02d}-{index}.png')
                    image.file_format = 'PNG'
                    image.save()
                finally:
                    bpy.data.images.remove(image)
        return visible, total, colours

    def specialize(self, material, bindings):
        copied = material.copy()
        pending = [copied.node_tree] if copied.use_nodes else []
        groups, mapped = [], {}
        while pending:
            tree = pending.pop()
            for node in list(tree.nodes):
                if node.type == 'GROUP' and node.node_tree is not None:
                    key = node.node_tree.as_pointer()
                    if key not in mapped:
                        mapped[key] = node.node_tree.copy()
                        groups.append(mapped[key])
                        pending.append(mapped[key])
                    node.node_tree = mapped[key]
                for socket in node.outputs:
                    if not socket.is_linked:
                        continue
                    value = uniform_value(node, socket, bindings)
                    if value is None:
                        continue
                    if socket.type == 'VECTOR':
                        replacement = tree.nodes.new('ShaderNodeCombineXYZ')
                        for incoming, component in zip(replacement.inputs, value):
                            incoming.default_value = component
                    elif socket.type == 'RGBA':
                        replacement = tree.nodes.new('ShaderNodeRGB')
                        replacement.outputs[0].default_value = tuple(value[:3]) + (value[3] if len(value) > 3 else 1.0,)
                    else:
                        replacement = tree.nodes.new('ShaderNodeValue')
                        replacement.outputs[0].default_value = value
                    for link in list(socket.links):
                        tree.links.new(replacement.outputs[0], link.to_socket)
        return copied, groups

    def inspect(self, mesh, material, slots, palette, need_colour, obj, matrix, bindings=None):
        self.setup()
        rendered_material, context_groups = self.specialize(material, bindings)
        if rendered_material.use_nodes:
            output = rendered_material.node_tree.get_output_node(self.target)
            if output is not None:
                for node in list(rendered_material.node_tree.nodes):
                    if node.type == 'OUTPUT_MATERIAL' and node != output:
                        rendered_material.node_tree.nodes.remove(node)
                output.target = 'ALL'
        pigment, groups = self.pigment_material(rendered_material) if need_colour else (None, [])
        copied = mesh.copy()
        editable = bmesh.new()
        try:
            editable.from_mesh(copied)
            bmesh.ops.delete(editable, geom=[face for face in editable.faces if face.material_index not in slots], context='FACES_ONLY')
            editable.to_mesh(copied)
        finally:
            editable.free()
        copied.materials.clear()
        copied.materials.append(rendered_material)
        for face in copied.polygons:
            face.material_index = 0
        proxy = obj.copy()
        proxy.data = copied
        for slot in proxy.material_slots:
            slot.link = 'DATA'
        proxy.parent = None
        proxy.animation_data_clear()
        proxy.modifiers.clear()
        proxy.constraints.clear()
        proxy.matrix_world = matrix
        proxy.hide_render = False
        proxy.hide_viewport = False
        proxy.color = bindings['object_info']['Color'] if bindings is not None else obj.color
        self.scene.collection.objects.link(proxy)
        points = [matrix @ copied.vertices[index].co for face in copied.polygons for index in face.vertices]
        centre = sum(points, Vector()) / len(points)
        radius = max((point - centre).length for point in points)
        self.camera.data.ortho_scale = max(0.01, radius * 2.2)
        self.camera.data.clip_end = max(1000, radius * 20)
        probe_id = len(self.records)
        try:
            for resolution in (64, 256, 512):
                visible, total, colours = self.sample_views(proxy, rendered_material, pigment, centre, radius,
                                                           probe_id, resolution)
                if total:
                    break
            if not total:
                raise RuntimeError('Opaque surface control has no measurable interior at bounded resolutions')
            fraction = visible / total
            measured = np.median(np.concatenate(colours), axis=0) if colours else None
            resolved = None
            distance = None
            colour_coverage = None
            if measured is not None and palette:
                resolved = min(palette, key=lambda colour: np.linalg.norm(measured - colour))
                distance = float(np.linalg.norm(measured - resolved))
                samples = np.concatenate(colours)
                observed = np.rint(samples * 100).astype(np.int64)
                expected = np.rint(np.asarray(resolved) * 100).astype(np.int64)
                colour_coverage = float(np.mean(np.all(observed == expected, axis=1)))
                if colour_coverage < 0.98:
                    resolved = None
            record = {'material': material.name, 'visible_fraction': fraction, 'control_pixels': total,
                      'object': obj.name, 'world_matrix': [list(row) for row in matrix],
                      'object_info': bindings['object_info'] if bindings is not None else None,
                      'resolution': resolution,
                      'measured_colour': measured.tolist() if measured is not None else None,
                      'palette_distance': distance, 'colour_coverage': colour_coverage, 'resolved_colour': resolved}
            self.records.append(record)
            return fraction, resolved
        finally:
            bpy.data.objects.remove(proxy, do_unlink=True)
            bpy.data.meshes.remove(copied)
            bpy.data.materials.remove(rendered_material)
            if pigment is not None:
                bpy.data.materials.remove(pigment)
            for group in groups + context_groups:
                bpy.data.node_groups.remove(group)
