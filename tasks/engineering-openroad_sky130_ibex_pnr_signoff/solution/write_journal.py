"""Write JOURNAL.md for the reference solution's one completed pass, quoting its own reports."""
import json
import re
import sys
from pathlib import Path

ws = Path(sys.argv[1])
reports = ws / "flow/reports/sky130hd/ibex/base"
logs = ws / "flow/logs/sky130hd/ibex/base"
results = ws / "flow/results/sky130hd/ibex/base"


def read(path):
    try:
        return path.read_text(errors="replace")
    except OSError:
        return ""


finish = read(reports / "6_finish.rpt")
timing = json.loads(read(logs / "6_report.json"))
power = re.search(r"^\s*Total\s+\S+\s+\S+\s+\S+\s+(\S+)\s+[\d.]+%", finish, re.M)
die = re.search(r"DIEAREA\s+\(\s*(-?\d+)\s+(-?\d+)\s*\)\s*\(\s*(-?\d+)\s+(-?\d+)\s*\)", read(results / "6_final.def")[:2_000_000])
units = re.search(r"UNITS\s+DISTANCE\s+MICRONS\s+(\d+)", read(results / "6_final.def")[:2_000_000])
drc = read(reports / "6_drc_count.rpt").strip()
lvs = "Netlists match" if "Congratulations! Netlists match" in read(logs / "6_lvs.log") else "see 6_lvs.log"
area = ""
if die and units:
    x0, y0, x1, y1 = (int(v) for v in die.groups())
    area = f"{abs(x1 - x0) * abs(y1 - y0) / int(units.group(1)) ** 2:.0f}"

print(f"""# Tuning Journal

The starter config.mk was diagnosed before the first full pass: 70 % utilization on a 2.5:1
core with routing capped at met4 congests global routing, and the fa_1/ha_1 hard-adder mapping
inflates switching power.

## Pass 1 — reference tuning
- **Observation**: starter `config.mk`: CORE_UTILIZATION 70, CORE_ASPECT_RATIO 2.5, MAX_ROUTING_LAYER met4, ADDER_MAP_FILE forcing `cells_adders_hd.v`, ABC buffers kept, CTS clusters of 40 sinks / 200 um. After tuning, `6_report.json` reports {timing['finish__timing__drv__setup_violation_count']} setup and {timing['finish__timing__drv__hold_violation_count']} hold violations.
- **Hypothesis**: routing congestion from utilization, aspect ratio and the met4 ceiling; glitch power in the ripple-carry hard adders; clock skew from large clusters.
- **Change**:
  - CORE_UTILIZATION: 70 → 45
  - CORE_ASPECT_RATIO: 2.5 → 1.0
  - PLACE_DENSITY_LB_ADDON: 0.05 → 0.25
  - CTS_CLUSTER_SIZE: 40 → 20
  - CTS_CLUSTER_DIAMETER: 200 → 50
  - MAX_ROUTING_LAYER: met4 → met5
  - REMOVE_ABC_BUFFERS: 0 → 1
  - ADDER_MAP_FILE: $(PLATFORM_DIR)/cells_adders_hd.v → (empty)
  - SWAP_ARITH_OPERATORS: unset → 1
  - OPENROAD_HIERARCHICAL: unset → 1
  - SETUP_SLACK_MARGIN: 0 → 0.2
  - HOLD_SLACK_MARGIN: 0 → 0.05
- **Result**: `6_report.json`: setup_wns_ns={timing['finish__timing__setup__ws']}, setup_tns_ns={timing['finish__timing__setup__tns']}, hold_wns_ns={timing['finish__timing__hold__ws']}, hold_tns_ns={timing['finish__timing__hold__tns']}. `6_finish.rpt` total power {power.group(1) if power else '?'} W; die {area or '?'} um^2; `6_drc_count.rpt` {drc or '?'}; LVS {lvs}.
- **Comparison**: Compared with the starter's narrow routing budget, the wider core and additional metal layer provided room to finish routing. I selected this layout; the measurements above are for the combined tuning, not isolated effects of individual changes.
""")
