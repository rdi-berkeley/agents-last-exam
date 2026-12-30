"""Remove the held-out virtual patients (#009 and #010 of each group) from SimGlucose's tables.

SimGlucose 0.2.11 ships 30 virtual patients in params/vpatient_params.csv and
params/Quest.csv; the hidden evaluation uses #009 and #010 of each group, so the agent's
SimGlucose keeps only the public #001-#008. Each row is one line; the other lines stay
byte for byte.
"""

import importlib.util
from pathlib import Path

HELD_OUT = {f"{group}#{n:03d}" for group in ("adolescent", "adult", "child") for n in (9, 10)}
params = Path(importlib.util.find_spec("simglucose").origin).parent / "params"
for name in ("vpatient_params.csv", "Quest.csv"):
    path = params / name
    lines = path.read_bytes().decode("ascii").splitlines(keepends=True)
    kept = [line for line in lines if line.split(",", 1)[0] not in HELD_OUT]
    removed = sorted(line.split(",", 1)[0] for line in lines if line not in kept)
    assert removed == sorted(HELD_OUT), (name, removed)
    assert len(kept) == 1 + 24, (name, len(kept))
    path.write_bytes("".join(kept).encode("ascii"))
    print(name, "kept", len(kept) - 1, "patients, removed", ", ".join(removed))
