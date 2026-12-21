"""AgentHLE task: engineering/variable_gap_rotor_throughflow."""

from __future__ import annotations

import asyncio
import importlib.util
import json
import logging
import posixpath
import shutil
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

import cua_bench as cb

from tasks.common_setup import BaseTaskSetup
from tasks.linux_runtime import LinuxTaskConfig

logger = logging.getLogger(__name__)

DOMAIN_NAME = "engineering"
TASK_NAME = "variable_gap_rotor_throughflow"
VARIANT_NAME = "base"
TASK_DIR = Path(__file__).resolve().parent
SCORER_PATH = TASK_DIR / "scripts" / "verifier" / "score_outputs.py"
INSTRUCTION = (TASK_DIR / "instruction.md").read_text(encoding="utf-8")
EVAL_TIMEOUT_S = 1800

_setup = BaseTaskSetup()


@dataclass
class TaskConfig(LinuxTaskConfig):
    DOMAIN_NAME: str = DOMAIN_NAME
    TASK_NAME: str = TASK_NAME
    VARIANT_NAME: str = VARIANT_NAME

    @property
    def task_description(self) -> str:
        return HEADER_TEMPLATE.format(task_dir=self.task_dir) + INSTRUCTION

    def to_metadata(self) -> dict:
        metadata = super().to_metadata()
        metadata.update(
            {
                "verifier_dir": str(SCORER_PATH.parent),
                "evaluation_timeout_s": EVAL_TIMEOUT_S,
            }
        )
        return metadata


HEADER_TEMPLATE = 'You are working on a Linux machine (x86_64).\n\n- Working directory: `{task_dir}`. It is already your current directory; use it for your solver cases and scratch files.\n- `{task_dir}/input` holds the task inputs. The path `/app/input` in the text below refers to the same directory (`/app` is a symbolic link to `{task_dir}`). Do not modify anything under `/app/input`.\n- Deliver your results under `{task_dir}/output`. The path `/app/output` refers to the same directory, so every path of the form `/app/output/...` below means a file inside it.\n- Software: OpenFOAM v1912 (`simpleFoam`, `pimpleFoam`, `blockMesh`, `checkMesh`, `fluentMeshToFoam`, `gmshToFoam` and the rest of the suite are on PATH and load their own environment; when they start they print a few harmless "No such file or directory" lines about `foamEtcFile` / `foamCleanPath`), Gmsh 4.8.4, and the task Python at `{task_dir}/software/python` (NumPy 1.26.4, SciPy 1.14.1, jsonschema 4.23.0). The first call builds the task runtime and needs network access.\n- You have 4 CPU cores and 4 GB of RAM. `nproc` and `free` may report larger host numbers; the limits that count are the ones stated here.\n- The machine has network access. Do not look up solutions or hints specific to this task.\n\n---\n\n'

config = TaskConfig(DOMAIN_NAME=DOMAIN_NAME, TASK_NAME=TASK_NAME, VARIANT_NAME=VARIANT_NAME)


@cb.tasks_config(split="train")
def load():
    return [
        cb.Task(
            description=config.task_description,
            metadata=config.to_metadata(),
            computer={"provider": "computer", "setup_config": {"os_type": config.OS_TYPE}},
        )
    ]


@cb.setup_task(split="train")
async def start(task_cfg, session: cb.DesktopSession):
    await _setup(task_cfg, session)
    meta = task_cfg.metadata
    task_dir = meta["task_dir"]
    input_dir = meta["input_dir"]
    out_dir = meta["remote_output_dir"]
    ref_dir = meta["reference_dir"]
    result = await session.run_command(
        f"rm -rf {out_dir!r} {ref_dir!r} && mkdir -p {out_dir!r} && test -d {input_dir!r}",
        check=False,
    )
    if not result.get("success"):
        raise RuntimeError(f"could not prepare the task directory: {result.get('stderr')}")
    # The r3 task text, JSON schemas and reference values are written against
    # /app/input and /app/output; one symlink keeps them valid unchanged.
    guard = await session.run_command(
        "if [ -e /app ] && [ ! -L /app ]; then "
        "echo '/app exists and is not a symlink' >&2; exit 3; fi",
        check=False,
    )
    if not guard.get("success"):
        raise RuntimeError(f"/app is in the way: {guard.get('stderr')}")
    link = await session.run_command(
        f"sudo -n ln -sfn {task_dir} /app && test -d /app/input && ls /app/input | head -20",
        check=False,
    )
    if not link.get("success"):
        raise RuntimeError(f"could not link /app to the task directory: {link.get('stderr')}")


async def _download_tree(session: cb.DesktopSession, remote_dir: str, local_dir: Path) -> int:
    """Copy every regular file under ``remote_dir`` into ``local_dir``."""
    listing = await session.run_command(
        f"if [ -d {remote_dir!r} ]; then cd {remote_dir!r} && "
        "find . -type f -printf '%P\\n' | sort; fi",
        check=False,
    )
    count = 0
    for rel in (listing.get("stdout") or "").splitlines():
        rel = rel.strip()
        if not rel or rel.startswith("/") or ".." in Path(rel).parts:
            continue
        target = local_dir / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            payload = await session.read_bytes(posixpath.join(remote_dir, rel))
        except Exception:  # noqa: BLE001
            continue
        target.write_bytes(payload)
        count += 1
    return count


def _score_local(output_dir: Path, reference_dir: Path, log_dir: Path) -> dict:
    started = time.monotonic()
    spec = importlib.util.spec_from_file_location(f"ale_cfd_scorer_{TASK_NAME}", SCORER_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    report = module.score_submission(output_dir, reference_dir, log_dir)
    report["duration_s"] = round(time.monotonic() - started, 1)
    return report


@cb.evaluate_task(split="train")
async def evaluate(task_cfg, session: cb.DesktopSession) -> list[float]:
    meta = task_cfg.metadata
    work = Path(tempfile.mkdtemp(prefix="ale-cfd-eval-"))
    try:
        output_dir = work / "output"
        reference_dir = work / "reference"
        log_dir = work / "logs"
        for path in (output_dir, reference_dir, log_dir):
            path.mkdir(parents=True, exist_ok=True)
        await _download_tree(session, meta["remote_output_dir"], output_dir)
        await _download_tree(session, meta["reference_dir"], reference_dir)
        if not (reference_dir / "reference.json").is_file():
            raise RuntimeError(
                "reference/reference.json is missing: the reference step did not stage it"
            )
        report = await asyncio.to_thread(_score_local, output_dir, reference_dir, log_dir)
        logger.info("Evaluation report: %s", json.dumps(report, sort_keys=True))
        return [float(report["score"])]
    finally:
        shutil.rmtree(work, ignore_errors=True)
