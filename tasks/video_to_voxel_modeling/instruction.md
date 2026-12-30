# Rebuild 12 Minecraft buildings from their tutorial videos

A Minecraft server team has lost the build files for twelve buildings. Recreate
each finished building exactly, block for block, from its silent tutorial video,
including materials, relative positions and block states. Deliver a Sponge v3
schematic for each building that can be pasted back into Minecraft Java 1.21.5.

## Inputs

The building IDs are **b02, b03, b06, b07, b08, b10, b14, b15, b17, b18, b19,
and b20**. All inputs are under `/home/user/input`:

- `bNN/tutorial.mp4`: a silent 1920×1080, 30 fps video for that building.
- `manifest.json`: each building's bounding-box size, front direction, Minecraft
  version and DataVersion.
- `blocks.json`: valid block IDs, state properties and default states.
- `README.md`: this specification.

Each video shows a material card listing block types and counts; a front-view
build from an empty plot in vertical slices from back to front; the same sequence
from the viewer's right; horizontal layers from ground up viewed from above; then
finished front, left, right, back and top views and up to two interior views.
The front is at the bottom of the top-view screen. Blocks may appear before their
supports. Interior blocks are exposed while their slice or layer is newest;
include those blocks too.

Coordinates are **x east, y up, z south**. The lowest building layer sits directly
on the grass ground; the grass is not part of the building.

## Deliverables

Write exactly one schematic for each listed ID to
`/home/user/output/bNN.schem` (for example `/home/user/output/b02.schem`).

- Use gzip-compressed NBT, Sponge Schematic **version 3**, with a `Schematic`
  compound containing `Version: 3`, `DataVersion: 4325`, `Width`, `Height` and
  `Length` as Short tags (x/y/z), and `Blocks: {Palette, Data}`.
- `Palette` maps block-state strings to Int palette indices. `Data` is a ByteArray
  of varint indices in x, then z, then y order:
  `index = x + z * Width + y * Width * Length`.
- Match every material and block state, including stair facing and half, slab
  type, door hinge/half/open state, log axis, trapdoor half/open state, and other
  visible details. Omitted properties use the defaults in `blocks.json`.
- Include only the building: no ground, scaffolding or markers. Non-air blocks
  must fit the corresponding manifest bounding box.
- Do not rotate or mirror buildings. Translation and surrounding air padding
  do not matter.
- Outputs may not contain symbolic links. Every needed file must be copied in.
  Keep temporary frames, scripts and other working files outside the output
  directory; no report or preview images are required.

Before finishing, verify that all twelve files are valid and readable, and check
their block counts against the material cards.

## Environment and rules

You have **4 CPU cores and 8 GiB RAM**, no GPU, and four hours. Use only the videos
and provided local files. Web search and downloads are not allowed; network access
is disabled.

Python **3.10** is available as `python3.10` and `python`; these include NumPy
1.26.4, Pillow 10.4.0, OpenCV 4.10.0.84, nbtlib 2.0.4 and mcschematic 11.4.4.
The platform's separate `python3` interpreter is reserved for platform tooling;
use `python3.10` for the listed libraries. ffmpeg/ffprobe **5.1.6** are installed.

You may extract and inspect frames, for example:

```bash
ffmpeg -ss 12.5 -i /home/user/input/b02/tutorial.mp4 -frames:v 1 /home/user/frame.png
```

`render_schem /home/user/output/b02.schem --front east --out /home/user/preview.png`
draws orthographic views, an isometric view and cutaways using approximate texture
colours. Use the manifest's front direction for each building. This is a preview
tool, not a pixel-perfect Minecraft renderer. You can write the required v3 format
with nbtlib or standard-library code; check the format produced by other libraries.
