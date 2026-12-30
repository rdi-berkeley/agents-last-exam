import hashlib
import json
import sys
from pathlib import Path

import bpy


arguments = sys.argv[sys.argv.index("--") + 1:]
candidate, output = map(Path, arguments)
bpy.ops.wm.open_mainfile(filepath=str(candidate), load_ui=False)
scene = bpy.context.scene
render = scene.render
bpy.context.preferences.system.memory_cache_limit = 256
for render_scene in bpy.data.scenes:
    if render_scene.sequence_editor:
        render_scene.sequence_editor.use_cache_raw = False
        render_scene.sequence_editor.use_cache_final = False
if hasattr(render.image_settings, "media_type"):
    render.image_settings.media_type = "VIDEO"
render.image_settings.file_format = "FFMPEG"
render.ffmpeg.format = "MPEG4"
render.ffmpeg.codec = "H264"
render.ffmpeg.audio_codec = "AAC"
render.ffmpeg.audio_channels = "STEREO"
render.ffmpeg.audio_mixrate = 48000
scene.frame_step = 1
render.filepath = str(output / "native_render.mp4")
bpy.ops.render.render(animation=True, scene=scene.name)
report = {"file": "native_render.mp4", "frame_start": scene.frame_start, "frame_end": scene.frame_end,
          "project_sha256": hashlib.sha256(candidate.read_bytes()).hexdigest(), "state": "fresh_process_saved_project",
          "constant_rate_factor": render.ffmpeg.constant_rate_factor,
          "replay_script_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest()}
(output / "native_replay.json").write_text(json.dumps(report, indent=2))
