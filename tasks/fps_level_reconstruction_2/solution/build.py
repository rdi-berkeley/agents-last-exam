import json
import math
import sys

import bpy


def main():
    reference_path, output_path = sys.argv[sys.argv.index("--") + 1:]
    with open(reference_path, encoding="utf-8") as handle:
        truth = json.load(handle)
    level = bpy.data.collections["LEVEL"]
    if len(level.objects) or len(level.children):
        raise RuntimeError("The supplied starter LEVEL is not empty")
    kit = {collection.name: collection for collection in bpy.data.collections["KIT"].children}
    for index, piece in enumerate(truth["pieces"]):
        instance = bpy.data.objects.new(f"piece_{index:04d}", None)
        instance.instance_type = "COLLECTION"
        instance.instance_collection = kit[piece["type"]]
        instance.location = (piece["x"], piece["y"], piece["z"])
        instance.rotation_euler = (0.0, 0.0, math.radians(piece["yaw"]))
        level.objects.link(instance)
    bpy.context.view_layer.update()
    bpy.context.preferences.filepaths.save_version = 0
    bpy.ops.wm.save_as_mainfile(filepath=output_path, compress=True)
    print(f"Saved {len(level.objects)} kit instances using Blender {bpy.app.version_string}")


if __name__ == "__main__":
    main()
