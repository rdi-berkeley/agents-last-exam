"""Score final.blend and preview.mp4 in a separate verifier (skelanim/evaluate.py says how).

The reference animation (Singing.fbx), the clean reference video and Singing.obj are the
verifier's copies in assets/; the fitted camera is in skelanim/reference_camera.json.
Blender 5.0.1 is in its image. The deliverables are the collected files; a link or anything but a
regular file counts as missing. The visual Judge is called here.
"""

import sys
import tempfile
from pathlib import Path

from orbit_verify import judge, write

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from skelanim.evaluate import evaluate  # noqa: E402

SUBMISSION = Path("/media/user/data/agenthle/visual_media/skeletal_animation_reproduction/"
                  "skeletal_animation_reproduction_singing_anime_character/output/submission")


def motion_judge(prompt, output_schema, files):
    return judge("llm", "motion_review", prompt=prompt, output_schema=output_schema, files=files)


def regular(path: Path) -> Path | None:
    return path if path.is_file() and not path.is_symlink() and path.stat().st_size > 0 else None


def verify() -> dict:
    with tempfile.TemporaryDirectory(prefix="skelanim-verify-") as directory:
        return evaluate(regular(SUBMISSION / "final.blend"), regular(SUBMISSION / "preview.mp4"),
                        HERE / "assets", Path(directory), motion_judge)


write(verify())
