"""Score the collected silicon GW deliverables with score_silicon_gw.py.

This separate verifier runs in a new Sandbox of the Task's image, which provides the QE pw.x it
runs for its own LDA bands, and sees only the declared artifacts and assets/verifier: the
staged pseudopotential and structure, and its own bare exchange and Vxc at Gamma
(gamma_x_vxc.json). A gate the output fails scores 0 for the components it guards; anything
else that goes wrong is a verifier error.
"""

import math
from pathlib import Path

from orbit_verify import write
from score_silicon_gw import score

OUTPUT = Path("/media/user/data/agenthle/physical_sciences/computational_materials_science/base/output/silicon")


def jsonable(value):
    """JSON-safe copy of the report: plain floats, non-finite numbers as strings."""
    if isinstance(value, dict):
        return {str(key): jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [jsonable(item) for item in value]
    if hasattr(value, "item"):
        value = value.item()
    if isinstance(value, float) and not math.isfinite(value):
        return str(value)
    return value


reward, report = score(OUTPUT, Path("assets/verifier").resolve())
write({"reward": min(1.0, max(0.0, float(reward))), "report": jsonable(report)})
