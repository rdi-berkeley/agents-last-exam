You are a BIM modeler using Blender to build the Betonwerk Katzenberger
building in 3D, given the architectural drawings of the project.

The building is a Bavarian concrete-plant complex with two main parts:
  - a wide, low workshop Hall housing three prefabricated workshop modules
    (one of them the Hostel) and a Foodcourt
  - a tall narrow Tower attached at one end

## Inputs
All input materials are under:
  /media/user/data/agenthle/engineering/2d_drawings_to_3d_building_model/base/input

Required files:
- README.md — natural-language task brief
- output_contract.json — machine-readable spec (file names, formats,
  coordinate convention, required geometry components)
- architectural_drawings/*.pdf — 6 drawings (three Hall floor plans, the Tower's
  floor plans and section, a partial elevation and facade section of the Hostel
  module, and a concept diagram)
- 3D Snapshot.png — rendered preview of the finished building
- base_model.obj — footprint-only positioning anchor: the convex outline of
  everything built at ground level, not the outline of the Hall

## Software
Blender 4.5 is installed at /opt/blender-4.5.1/blender. GUI and scripting
workflows are both allowed; rendering and evaluation work on a CPU.

## What You Must Do
- Read README.md and output_contract.json. Use the PDFs and register the
  model to the ground-level outline in base_model.obj. Importing the lines or
  using their coordinates numerically is equally acceptable. Keep the
  dimensions, orientation and ground-floor elevation.
- Build the geometry described in the brief, including the Foodcourt, partial
  Hall mezzanines, Tower floor plates, circulation core, eastern stair annex,
  glass curtain wall and structural framing. Include the long projecting
  structural members shown in the snapshot; their lengths are approximate,
  but they must extend substantially past the footprint.
- The snapshot is a render of the finished model. Where heights or massing in
  the drawings disagree with the snapshot, follow the snapshot; take the plan
  layout from the drawings, except where drawn walls extend beyond the outline
  of base_model.obj: there the outline wins (structural members may project
  beyond it, as the snapshot shows).
- Deliver /media/user/data/agenthle/engineering/2d_drawings_to_3d_building_model/base/output/model.obj (Wavefront OBJ ASCII) and
   /media/user/data/agenthle/engineering/2d_drawings_to_3d_building_model/base/output/model.blend (Blender native). Both must contain the same
   evaluated geometry, including applied modifiers and instances.
   Mesh organization, object names and triangulation are unrestricted.
   The model is what Blender renders: objects disabled for rendering are not
   part of it and must not be exported; objects hidden only in the viewport
   are part of it.
   Pack linked geometry so the saved project reopens independently.

## Hard Constraints
- Do not output any `.dwg` (evaluator cannot read DWG; forbidden).
- OBJ coordinates are millimeters. In Blender, world coordinates times the
  scene Unit Scale give meters when units are enabled; for Unit System None,
  one Blender unit means one millimeter. The surfaces must agree in physical
  space within 1 mm. Changing display units alone does not rescale a model.
- +X east, +Y north, +Z up; the occupied ground floor is at z=0.
  Slabs and foundations may extend below grade. A ground-level plan must
  show the building, not its footings.
- Common X/Y translation of the complete model is allowed. Evaluation centers
  the views independently; absolute horizontal origin is not scored. Relative
  placement of Hall, Tower, structure and workshop modules remains required.
- Reproduce the Hall/Tower dimensions and proportions, floor levels and circulation,
  Tower placement, the solid north Hall facade, the open south structural frame,
  the Tower curtain-wall mullions, module and Foodcourt layout, and the four
  elevation silhouettes. Model the north Hall metal-panel cladding as an
  opaque envelope following the north-facing walls, including above the
  Foodcourt. A smooth continuous surface is sufficient at LOD 200. Do not
  substitute glazing or open framing. Shaders, textures and relief are optional.

The two files, their consistency, the no-DWG rule, scale, axes and occupied
datum are prerequisites for partial credit. The complete building must span
at least 40 m in each plan axis and 20–80 m above grade; these broad export
checks are not design dimensions. The eight architectural features listed
above are then assessed equally using physical geometry and comparative views.

Complete the task fully autonomously; no user will intervene.
When finished, terminate all child processes you started.
The user will evaluate your performance based on your delivered artifacts.
