"""Infrastructure probe, run by verify.py before any replay, as the replay account: the Kratos
runtime the replay uses, the packages the scorer uses, and the worker memory cap, which must end
a process that passes it and leave alone one that does not. Any failure here is the evaluator's,
not the submission's.
"""

import importlib.metadata
import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "scripts"))
import KratosMultiphysics  # noqa: E402,F401
import KratosMultiphysics.GeoMechanicsApplication  # noqa: E402,F401
import KratosMultiphysics.LinearSolversApplication  # noqa: E402,F401
import KratosMultiphysics.StructuralMechanicsApplication  # noqa: E402,F401
import numpy  # noqa: E402
import PIL  # noqa: E402
from native_parallel import NativeWorkers  # noqa: E402

record = {
    "kratos": importlib.metadata.version("KratosMultiphysics"),
    "numpy": numpy.__version__,
    "pillow": PIL.__version__,
}
if record["kratos"] != "10.4.3":
    raise SystemExit(f"Kratos {record['kratos']} installed, the replay needs 10.4.3")

CAP_MIB = 256
HOLD = "import sys, time; block = b'x' * (int(sys.argv[1]) << 20); time.sleep(float(sys.argv[2]))"
workers = NativeWorkers(2, memory_mib=CAP_MIB)
with tempfile.TemporaryDirectory() as folder:
    started = [
        workers.start([sys.executable, "-c", HOLD, str(size), str(seconds)], Path(folder) / name, slot)
        for slot, (name, size, seconds) in enumerate((("within", CAP_MIB // 2, 1), ("over", 2 * CAP_MIB, 60)))
    ]
    codes = [worker["process"].wait(timeout=60) for worker in started]
    usage = [workers.finish(worker) for worker in started]
record["memory_cap"] = [{"exit_code": code, **row} for code, row in zip(codes, usage)]
if (
    codes != [0, -9]
    or [row["oom_kills"] for row in usage] != [0, 1]
    or not CAP_MIB // 2 << 20 <= usage[0]["peak_memory_bytes"] <= CAP_MIB << 20
):
    raise SystemExit(f"The worker memory cap does not hold: {record['memory_cap']}")
print(json.dumps(record))
