"""Score the collected difficulty_element_log.xlsx (tests/verify_outputs.py says how).

A separate verifier reads only the collected workbook and the reference in assets/, which the
agent never sees; v1.1 decrypted its reference archive inside the agent's task directory.
"""

from pathlib import Path

from orbit_verify import write
from verify_outputs import score_output

OUTPUT = Path("/media/user/data/agenthle/other/aerobics_wc2026_portugal_trio_difficulty_scoring"
              "/variant_1/output/difficulty_element_log.xlsx")

report = score_output(OUTPUT, Path("assets/reference.json"))
write({"reward": float(report.pop("score")), **report})
