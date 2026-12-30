You are a 3D artist using Blender.

Your task is to reproduce the UV unwrap and textured material appearance of the provided model.

Official input, in `/media/user/data/agenthle/visual_media/uv_reproduction/uv_reproduction_anime_singing_girl/input`:
- White model OBJ: `singing_raw.obj` (no texture coordinates, no materials)
- Target UV layout: `reference_images/target_uv_layout.png`, every face's edges drawn on a 1024 × 1024
  image, a texture coordinate (u, v) at pixel (u × 1023, (1 − v) × 1023), so v points up as in OBJ.
  Expect stacked charts: different faces can share the same UVs. The drawing does not label the
  faces or show how many edges coincide.
- Reference renders of the textured target model, with a transparent background:
  `reference_images/front.png`, `back.png`, `left.png`, `right.png`, `top_front.png`, `bottom_front.png`

Required submission:
- `/media/user/data/agenthle/visual_media/uv_reproduction/uv_reproduction_anime_singing_girl/output/submission/singing.obj`,
  linking to the library with `mtllib material.mtl` and assigning materials to faces with `usemtl`
- `/media/user/data/agenthle/visual_media/uv_reproduction/uv_reproduction_anime_singing_girl/output/submission/material.mtl`,
  whose `map_Kd` names the base colour texture
- textures referenced by your material under
  `/media/user/data/agenthle/visual_media/uv_reproduction/uv_reproduction_anime_singing_girl/output/submission/textures`,
  by paths relative to `material.mtl`, in any common image format up to 16384 × 16384 pixels

Keep the model's geometry: the vertex positions and faces of `singing_raw.obj`. Their order, a
translation, a uniform scale and the export's axis convention do not matter, and the six-sided
face may be split into triangles.

Blender 5.0.1 is installed and on PATH as `blender`. The machine has no network.

How the evaluator scores the submission (0 to 1):
- If `singing.obj` is missing, has no texture coordinates or is not the input mesh, the score is 0.
  Appearance requires an explicit `mtllib`, defined `usemtl` names and at least one UV-bearing
  face using a `map_Kd` texture. The library and all base colour maps referenced by used materials
  must be readable through relative paths inside `submission` after it is moved. A broken link
  or an absolute path is not repaired: appearance scores 0, but the UV layout is still scored.
- UV layout, half of the score: the share of face corners whose texture coordinate lies within 2
  pixels of the 1024-pixel layout image (2/1024 in UV units) of its target coordinate. Identical
  wire coverage alone is not enough: the coordinates must belong to the corresponding mesh corners.
  The evaluator allows rotations and reflections that map an island's UV vertices and faces onto
  themselves, not arbitrary swaps between islands. For the six-sided face, an island of its own,
  any cyclic shift or reversal of its corner coordinates counts.
- Appearance, the other half. The evaluator draws your texture coordinates and `map_Kd` texture on
  the input mesh with its original normals. Retain those normals when previewing; the submitted
  normals and MTL lighting parameters are not graded separately. The evaluator applies `map_Kd`
  offset and scale and uses the fixed lighting below. Only the six supplied views are compared;
  surfaces not visible in them are not independently assessed for appearance. A model pixel (one
  the reference render covers) matches when its colour is within 15 (CIE76 ΔE) of the reference
  render's. If, averaged over the six views, fewer than 75% of the model pixels match, appearance
  scores 0. Otherwise appearance is 0.3 × a render score (0 at 75% matching, 1 from 95%) plus 0.7
  × the share of YES from a visual reviewer who compares the six views side by side: is the
  texture placement and orientation correct, are the reference material appearance and colour
  palette preserved, and are obvious UV seams, stretching and texture artifacts absent? These are
  separate judgments; minor lighting differences and tiny seams are acceptable.

The renders are made with Blender 5.0.1's Workbench engine, its default view transform (AgX),
studio lighting, colour from the texture, shadows at intensity 0.2, no cavity or outline, FXAA,
1024 × 1024 pixels; every material metallic 0, roughness 0.5, specular 0.5. The OBJ is imported
with Blender's default axes (forward −Z, up Y). A perspective camera with a 55 mm lens and a 36 mm
sensor aims at the centre c of the mesh's bounding box from distance d = 2.8 × the bounding box's
largest side, placed at c + d × (sin a · cos e, −cos a · cos e, sin e) for azimuth a and elevation
e: front 0° and 18°, back 180° and 18°, left 90° and 18°, right 270° and 18°, top_front 0° and
45°, bottom_front 0° and −18°.

Complete the task fully autonomously; no user will intervene.
When finished, terminate all child processes you started.
The user will evaluate your performance based on your delivered artifacts.
