"""Infrastructure probe, run by verify.py before any replay inside a transient systemd unit
with Delegate=yes, as the replay account: the Kratos runtime the replay uses, the packages the
scorer uses, and a writable delegated cgroup with the cpu and memory controllers that
native_parallel.NativeWorkers needs. Any failure here is the evaluator's, not the submission's.
"""

import importlib.metadata
import json
import os
from pathlib import Path

record = {}
import KratosMultiphysics  # noqa: E402,F401
import KratosMultiphysics.GeoMechanicsApplication  # noqa: E402,F401
import KratosMultiphysics.LinearSolversApplication  # noqa: E402,F401
import KratosMultiphysics.StructuralMechanicsApplication  # noqa: E402,F401
import numpy  # noqa: E402
import PIL  # noqa: E402

record["kratos"] = importlib.metadata.version("KratosMultiphysics")
if record["kratos"] != "10.4.3":
    raise SystemExit(f"Kratos {record['kratos']} installed, the replay needs 10.4.3")
record["numpy"] = numpy.__version__
record["pillow"] = PIL.__version__
relative = Path("/proc/self/cgroup").read_text().strip().split("::", 1)[1]
root = Path("/sys/fs/cgroup") / relative.lstrip("/")
controllers = set((root / "cgroup.controllers").read_text().split())
if not {"cpu", "memory"} <= controllers:
    raise SystemExit(f"Delegated cgroup lacks cpu/memory controllers: {sorted(controllers)}")
leaf = root / "probe-coordinator"
leaf.mkdir()
(leaf / "cgroup.procs").write_text(str(os.getpid()))
(root / "cgroup.subtree_control").write_text("+cpu +memory")
worker = root / "probe-worker"
worker.mkdir()
for name, value in (
    ("memory.max", str(4096 * 1024**2)),
    ("memory.swap.max", "0"),
    ("memory.oom.group", "1"),
    ("cpu.max", "100000 100000"),
):
    (worker / name).write_text(value)
record["worker_cgroup_files"] = sorted(
    name for name in ("memory.events", "memory.peak", "cpu.stat") if (worker / name).exists()
)
if len(record["worker_cgroup_files"]) != 3:
    raise SystemExit("Delegated worker cgroup lacks memory.events, memory.peak or cpu.stat")
worker.rmdir()
record["cgroup"] = str(root)
record["affinity"] = sorted(os.sched_getaffinity(0))
print(json.dumps(record))
