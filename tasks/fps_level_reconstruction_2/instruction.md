# Level rebuild from walkthrough capture

You are a level designer on a remaster team. The source files of one dungeon level of the original
first-person game have been lost. What survives is a first-person walkthrough capture recorded from the
original build, and the modular kit of the level, which the remaster team has already rebuilt with new
materials (same geometry and dimensions as the original pieces). Your job is to rebuild the level in Blender,
piece by piece, with the remaster kit, so that it matches the original.

## Inputs (in `/home/user/input`)
- `walkthrough.mp4` — first-person capture of a walk through the whole level, both storeys (about 6 minutes,
  24 fps, no HUD). It shows the original build's look and lighting, not the remaster's.
- `kit_spec.md` — grid, storey, slot, pivot and orientation conventions of the kit, the capture camera and the
  start position. Read it carefully; all coordinates you produce follow it.
- `template.blend` — starter file: the remaster kit (collections inside the excluded `KIT` collection), the capture
  camera at the start pose, and an empty `LEVEL` collection.
- `kit.blend` — the remaster kit library on its own.

## What to deliver
Save `/home/user/output/final.blend` (Blender 5.0.1). It must contain your rebuilt level inside the `LEVEL`
collection: one kit instance per original piece (Collection Instances of the kit collections are the expected
form; linked duplicates of the kit meshes with unapplied transforms also work), each in its correct slot on the
correct storey with the correct orientation:
- every floor slab (plain or with a drain grate) and every stairs flight,
- every wall-type module — plain or cracked wall, window, doorway, arched doorway, door, gallery railing — and every
  decorated wall module (`wall_torch`, `wall_lantern`, `wall_banner_red`, `wall_banner_blue`, `wall_shield`) with its
  decoration on the correct side,
- every pillar, crate, small crate, barrel and chest, at its position on the 0.5 m prop lattice (chests facing the
  right way).

## Acceptance
Follow the delivery conventions in `kit_spec.md`. Reproduce the original layout, including look-alike variants,
slots and storeys, prop positions and the facing sides of decorated walls, chests and stairs. Keep the kit geometry
and face topology unchanged, and retain the distinct red and blue banner colours. Names and collection organization
are free. The level must be visible and consistent between viewport and render, including its parent collections.

The rebuild should be complete and faithful across floors, stairs, wall modules, variants, landmarks and props.
Missing pieces and pieces that do not exist in the original are both errors; do not pad the level with guesses.
Parts that never appear clearly in the capture (lit, at a usable distance, in a steady view) are not required;
omitting those unseen pieces does not make an otherwise correct rebuild unacceptable.

Starting from the start cell, every room (including the side rooms the capture only looks into), every gallery
and every stairs flight of the original must be reachable on foot. Keep stair entries, flights, arrivals and
headroom clear of physical obstructions. Preserve the original connections, room dimensions, corridor lengths
and walking distances: blocked openings, unintended shortcuts, disconnected areas and misplaced floors are errors.

Work only inside `/home/user` and do not modify `input/`. The original game build and its data files are not
available; the capture and the kit are all there is.

## Environment and scope

This task uses the official Linux build of Blender 5.0.1 instead of the Windows build.
The same modular kit, native `.blend` deliverable and QA conventions apply. Blender is
available as `blender` (GUI or background mode). Python 3.12 with NumPy, SciPy,
OpenCV and Pillow, plus FFmpeg/ffprobe, is installed for optional analysis.
The machine has 4 CPU cores, 16 GiB RAM and no GPU. Network access is disabled.
You have 5 hours. The supplied level has 15 rooms plus 3 side rooms across two storeys,
with 964 original pieces; this is scale information, not a requirement to include
pieces that are never clearly visible. The capture lasts about 6.3 minutes and
does not return to the start.

Use `/home/user` for working files and leave the supplied `/home/user/input` files
unchanged. The only required deliverable is `/home/user/output/final.blend`.
Keep output as ordinary files and directories, not symlinks.
