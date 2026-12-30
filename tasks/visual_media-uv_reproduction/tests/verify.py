"""Score the UV reproduction bundle in a separate verifier (uvrepro/evaluate.py says how).

The reference OBJ, its MTL and texture are in assets/reference/; Blender 5.0.1 is in this
verifier's image. The submission folder is read from a private copy of its regular files.
"""

import os
import shutil
import sys
import tempfile
from pathlib import Path

from orbit_verify import judge, write

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from uvrepro.evaluate import evaluate  # noqa: E402

SUBMISSION = "/media/user/data/agenthle/visual_media/uv_reproduction/uv_reproduction_anime_singing_girl/output/submission"


def visual_judge(prompt, output_schema, files):
    return judge("llm", "uv_review", prompt=prompt, output_schema=output_schema, files=files)


def private_copy(source: Path, target: Path) -> None:
    """Regular files only; links are not followed."""
    target.mkdir()
    if source.is_symlink() or not source.is_dir():
        return
    for directory, subdirectories, files in os.walk(source):
        here = Path(directory)
        subdirectories[:] = [d for d in subdirectories if not (here / d).is_symlink()]
        destination = target / here.relative_to(source)
        destination.mkdir(parents=True, exist_ok=True)
        for name in files:
            path = here / name
            if path.is_file() and not path.is_symlink():
                try:
                    shutil.copyfile(path, destination / name)
                except OSError:
                    pass  # an unreadable file counts as missing


def verify() -> dict:
    with tempfile.TemporaryDirectory(prefix="uv-verify-") as directory:
        local = Path(directory) / "submission"
        private_copy(Path(SUBMISSION), local)
        work = Path(directory) / "work"
        work.mkdir()
        return evaluate(local, HERE / "assets", work, visual_judge)


write(verify())
