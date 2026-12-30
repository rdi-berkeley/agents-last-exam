import importlib.metadata
import json
import os
import subprocess
import tempfile
from pathlib import Path

import nbtlib


def main():
    tool_shell = subprocess.run([
        "sh", "-c",
        "set -e; command -v python; command -v python3.10; command -v ffmpeg; "
        "command -v ffprobe; command -v render_schem; command -v npm; "
        "python -c 'import cv2, nbtlib, mcschematic, numpy, PIL'; "
        "python3.10 -c 'import cv2, nbtlib, mcschematic, numpy, PIL'; "
        "python3 -c 'import sys; assert sys.version_info >= (3, 12)'; "
        "ffmpeg -version; ffprobe -version; render_schem --help",
    ], env={**os.environ, "PATH": "/usr/local/bin:/usr/bin:/bin"},
        check=True, capture_output=True, text=True, timeout=60)
    login = subprocess.run([
        "bash", "-lc",
        "set -e; command -v python3.10; command -v ffmpeg; command -v ffprobe; "
        "command -v render_schem; command -v npm; "
        "python3.10 -c 'import cv2, nbtlib, mcschematic, numpy, PIL'",
    ], check=True, capture_output=True, text=True, timeout=60)
    destination = Path("/home/user/output")
    destination.mkdir(parents=True, exist_ok=True)
    for source in sorted(Path("assets/output").glob("*.schem")):
        schematic = nbtlib.load(source, gzipped=True)
        target = destination / source.name
        schematic.save(target, gzipped=True)
        assert nbtlib.load(target, gzipped=True) == schematic
    versions = {name: importlib.metadata.version(name) for name in (
        "numpy", "Pillow", "opencv-python-headless", "nbtlib", "mcschematic")}
    videos = {}
    for video in sorted(Path("/home/user/input").glob("b*/tutorial.mp4")):
        probe = subprocess.run([
            "/opt/ffmpeg/bin/ffprobe", "-v", "error", "-show_streams", "-show_format",
            "-of", "json", str(video),
        ], check=True, capture_output=True, text=True, timeout=60)
        data = json.loads(probe.stdout)
        streams = data["streams"]
        assert len(streams) == 1 and streams[0]["codec_type"] == "video"
        assert (streams[0]["width"], streams[0]["height"]) == (1920, 1080)
        assert streams[0]["avg_frame_rate"] == "30/1"
        videos[video.parent.name] = float(data["format"]["duration"])
    assert len(videos) == 12
    with tempfile.TemporaryDirectory(prefix="voxel-oracle-smoke-") as temporary:
        frame = Path(temporary) / "frame.png"
        preview = Path(temporary) / "preview.png"
        subprocess.run([
            "/opt/ffmpeg/bin/ffmpeg", "-v", "error", "-threads", "1", "-ss", "12.5",
            "-i", "/home/user/input/b02/tutorial.mp4", "-frames:v", "1", str(frame),
        ], check=True, timeout=60)
        subprocess.run([
            "/opt/voxel/bin/render_schem", str(destination / "b02.schem"),
            "--front", "east", "--out", str(preview),
        ], check=True, timeout=120)
        from PIL import Image

        with Image.open(frame) as image:
            assert image.size == (1920, 1080)
        with Image.open(preview) as image:
            preview_size = image.size
    print(json.dumps({"installed_versions": versions, "video_durations": videos,
                      "renderer_preview_size": preview_size, "round_trips": 12,
                      "nonlogin_standard_path_commands": tool_shell.stdout.splitlines(),
                      "login_shell_commands": login.stdout.splitlines()}))


if __name__ == "__main__":
    main()
