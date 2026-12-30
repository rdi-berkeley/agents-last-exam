"""Score the collected output/ against assets/reference.json (see ar_score.py for the rules).

A separate verifier sees only the collected output directory; the reference stays in tests/.
"""

import sys
from pathlib import Path

from orbit_verify import write

sys.path.insert(0, str(Path(__file__).resolve().parent))
from ar_score import load_reference, score

OUTPUT = Path("/media/user/data/agenthle/business_finance/ar_full_300/base/output")

reference = load_reference(Path("assets/reference.json"))
write(score(OUTPUT, reference))
