# Betonwerk Katzenberger architectural reconstruction

Reconstruct the workshop Hall and the Tower from the six architectural
PDFs and the supplied 3D snapshot. This is a complete architectural model at
LOD 200–300, including the building shell, structure, facade and internal
workshop modules. Furniture, annotations and surrounding landscape are excluded.

Use Blender 4.5 on Linux, installed at `/opt/blender-4.5.1/blender`. Both the
graphical editor and scripts are allowed. Use the coordinates of `base_model.obj`
numerically or import its lines with +Y forward and +Z up. Its closed
footprint polyline is the convex outline of everything built at ground level, not
the outline of the Hall. Preserve
its axis orientation and millimeter dimensions; +X is east, +Y north, +Z up.
The occupied ground floor is at z=0; slabs and footings can extend below that
datum. A common X/Y translation of the complete building
is allowed; the renderer centers its views independently. Relative component
placement and orientation are scored, not the absolute horizontal origin.
Any legacy `.3dm` copy of this same anchor is optional and requires no Rhino.

## Required building features

- The workshop Hall, roughly 38 m east–west by 58 m north–south and 11.8 m high.
- Opaque metal-panel cladding following the north-facing Hall walls, including
  above the Foodcourt. A smooth continuous wall surface can represent the
  panels at LOD 200; neither seams nor ribs are required. Glazing, an open
  frame or the Foodcourt wall alone is not a substitute.
- An open south structural frame, with the Hall interior visible through it.
- The Hall ceiling near 11,820 mm and partial mezzanines near 4,030, 6,130 and
  7,830 mm, following the drawings. Include real floor areas, within the
  modules or as galleries in the Hall; roofs and beams are not mezzanines.
- Three workshop modules, one of them the Hostel, in the locations and
  orientations shown in the Hall ground-floor drawing.
- The separate Foodcourt shown in the northern part of the ground plan,
  respecting the positioning outline.
- The tall narrow Tower at the north-eastern end, about 15 by 9 m in plan, with a
  stair annex on its east side.
- Tower slabs, circulation core, curtain-wall glass and mullions, and the metal
  cap above the curtain wall. Follow the Tower drawing (Tower_Layout.pdf: its
  floor plans and section). Partial floor plates are appropriate. Model an
  identifiable multi-storey shaft/core or flights within the Tower or its
  annex; an empty outer annex shell alone does not show circulation. Detailed
  treads are not necessary at LOD 200.

Use the drawing dimensions to resolve details. The snapshot is a render of the
finished model: where heights or massing in the drawings disagree with the
snapshot, follow the snapshot; take the plan layout from the drawings, except
where drawn walls extend beyond the anchor's outline: there the outline wins. The
snapshot also shows long structural members projecting beyond the enclosed
Hall. Reproduce their approximate reach beyond the footprint; the anchor is not a requirement to
clip every component to a rectangular bounding box.

## Deliverables

Save `model.obj` and `model.blend` in the output directory specified in the task
prompt. The OBJ must contain actual polygon geometry in millimeters, +Z up.
The Blender file must reopen with the same evaluated surfaces, including
modifiers and instances, within 1 mm in physical space. With a scene unit
system enabled, multiply Blender world coordinates by Unit Scale and 1,000
to get millimeters. With Unit System None, one unit means one millimeter.
Pack external geometry dependencies. Object names,
object counts, polygon counts and triangulation are unrestricted. The two
representations must contain the same evaluated geometry. The model is what
Blender renders: objects disabled for rendering are not part of it and must not be
exported; objects hidden only in the viewport are part of it. Do not submit DWG files.

Model the specified architectural materials by their geometry and role. A
plain, unshaded solid envelope on the north Hall represents metal panels; if
you assign a material there, keep it consistent with opaque metal cladding.
Shader setup, material names and textures are not required. Equivalent architectural
geometry and different mesh organization are acceptable. The complete model
must reproduce the proportions, floor levels, relative placement, facade
features and elevation silhouettes shown in the drawings and the snapshot.
