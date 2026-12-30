import csv
import hashlib
import json
import math
import re
import sys
from pathlib import Path
import numpy as np
from PIL import Image

SOFTWARE = Path("/media/user/data/agenthle/engineering/inner_support_elevation_optimization/base/software")
sys.path.insert(0, str(SOFTWARE / "scripts"))
from native_input_adapter import read_family, contains
from native_member_sections import member_sections, on_perimeter
from native_result_adapter import read_native_result, read_stage1_baseline

OUT_DIR = Path("/media/user/data/agenthle/engineering/inner_support_elevation_optimization/base/output")
FAMILY_DIR = OUT_DIR / "model_family_support_position"

# 1. Root files check
required_root = [
    "answer.json",
    "case_summary.csv",
    "pos_0m_output_view.png",
    "pos_2m_output_view.png",
    "pos_4m_output_view.png",
    "settlement_vs_support_position.png",
    "lateral_disp_vs_support_position.png",
    "support_position_engineering_memo.md",
]
for name in required_root:
    p = OUT_DIR / name
    assert p.is_file() and not p.is_symlink(), f"Missing or symlink root file: {name}"

# 2. PNG dimensions check
for name in required_root:
    if name.endswith(".png"):
        with Image.open(OUT_DIR / name) as im:
            w, h = im.size
            assert w >= 320 and h >= 240, f"PNG too small: {name} ({w}x{h})"
            print(f"PNG {name}: {w}x{h} OK")

# 3. answer.json and case_summary.csv check
ans = json.loads((OUT_DIR / "answer.json").read_text())
tmpl = json.loads(Path("/media/user/data/agenthle/engineering/inner_support_elevation_optimization/base/input/answer_template.json").read_text())
assert set(ans.keys()) == set(tmpl.keys()), "answer.json keys mismatch"
for k, v in ans.items():
    assert isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v), f"Invalid value for {k}: {v}"

with (OUT_DIR / "case_summary.csv").open() as f:
    rows = list(csv.DictReader(f))
assert len(rows) == 5, "case_summary.csv must have 5 rows"
assert list(rows[0].keys()) == ["case_label", "support_position_m", "max_settlement_mm", "max_disp_mm"]

# 4. Memo check
memo = (OUT_DIR / "support_position_engineering_memo.md").read_text()
blocks = re.findall(r"```([^\n]*)\n(.*?)```", memo, flags=re.DOTALL)
assert len(blocks) == 1, f"Expected exactly 1 fenced block in memo, found {len(blocks)}"
assert blocks[0][0].strip() == "support-decision", f"Expected support-decision tag, got {blocks[0][0]}"
decision = json.loads(blocks[0][1])
req_dec_keys = {
    "reduction_0m_to_2m_percent",
    "increase_2m_to_4m_percent",
    "best_support_position_for_minimum_settlement_m",
    "best_support_position_for_minimum_disp_m",
    "recommended_position_m",
    "recommendation_reason",
    "assumptions",
    "limitations",
    "installation_tradeoff",
    "rerun_instructions",
}
assert set(decision.keys()) == req_dec_keys, "support-decision keys mismatch"
for str_key in ["recommendation_reason", "assumptions", "limitations", "installation_tradeoff", "rerun_instructions"]:
    val = decision[str_key]
    assert isinstance(val, str) and len(val.strip()) >= 40, f"String too short: {str_key}"
print("Memo support-decision block OK")

# 5. Native family admissibility check
family, benchmark = read_family(FAMILY_DIR)
print("read_family passed! Input hashes:", family["input_hashes"])

# 6. Verify all 5 case native outputs and monitoring tables
for pos in range(5):
    case_dir = FAMILY_DIR / "results" / f"pos_{pos}m"
    mdpa = case_dir / "native_model.mdpa"
    fields = case_dir / "native_nodal_fields.tsv"
    baseline_path = case_dir / "stage_1_k0_equilibrium_hold.npz"
    res = read_native_result(
        mdpa,
        expected_sha256=hashlib.sha256(mdpa.read_bytes()).hexdigest(),
        coordinates_path=fields,
        coordinates_sha256=hashlib.sha256(fields.read_bytes()).hexdigest(),
        precise_translations=True,
    )
    base = read_stage1_baseline(
        baseline_path,
        expected_sha256=hashlib.sha256(baseline_path.read_bytes()).hexdigest(),
        soil_nodes=res.soil_nodes,
    )
    receipt = json.loads((case_dir / "receipt.json").read_text())
    assert receipt["requested_scope_completed"] is True
    assert receipt["stage_9_native_solve_completed"] is True
    assert receipt["support_section_audit"]["passed"] is True
    assert receipt["peak_rss_KiB"] < 4 * 1024 * 1024
    assert (case_dir / "monitoring.csv").is_file()
    assert (case_dir / "independent_monitors.json").is_file()
    # Also check mirrored pos_Nm directory
    mirror_dir = FAMILY_DIR / f"pos_{pos}m"
    assert (mirror_dir / "native_model.mdpa").is_file()
    assert (mirror_dir / "monitoring.csv").is_file()
    print(f"Case pos_{pos}m native audit OK (nodes={len(res.nodes)}, elems={len(res.elements)})")

print("ALL VERIFICATION CHECKS PASSED!")
