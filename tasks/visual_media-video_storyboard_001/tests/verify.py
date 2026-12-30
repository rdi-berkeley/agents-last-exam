"""Score output/storyboard.docx, the archival shot log / continuity report, against the
frame-checked reference list of the film's events (assets/refevents.json) with the run's LLM
Judge, three samples. storyboard.py describes the rules; the verifier sees only the declared
artifact and its own assets."""

import math
import os
import stat
import sys
import sysconfig
from pathlib import Path

from orbit_verify import judge, write

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import storyboard  # noqa: E402

OUTPUT = Path("/media/user/data/agenthle/visual_media/video_storyboard_001/base/output/storyboard.docx")


def _root_only(path: Path, what: str) -> None:
    info = os.stat(path)
    if info.st_uid != 0 or info.st_mode & 0o002 or (info.st_mode & 0o020 and info.st_gid != 0):
        raise RuntimeError(f"{what} {path} is not root-owned and root-writable only "
                           f"(uid {info.st_uid}, mode {stat.S_IMODE(info.st_mode):o})")


def check_paths() -> None:
    """The scorer imports from this directory and runs on the image's interpreter: both must be
    root's alone, so nothing the agent delivered can stand in for them."""
    HERE.chmod(0o700)
    _root_only(HERE, "the stage directory")
    _root_only(Path(os.path.realpath(sys.executable)), "the interpreter")
    for key in ("stdlib", "purelib", "platlib"):
        _root_only(Path(sysconfig.get_paths()[key]), f"the interpreter's {key}")


def finite(value):
    if isinstance(value, dict):
        return {k: finite(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [finite(v) for v in value]
    if isinstance(value, float) and not math.isfinite(value):
        return str(value)
    return value


def llm(prompt, schema):
    return judge("llm", "shotlog_events", prompt=prompt, output_schema=schema)


check_paths()
result = finite(storyboard.score(OUTPUT, HERE / "assets", llm))
result["reward"] = min(1.0, max(0.0, float(result["reward"])))
write(result)
