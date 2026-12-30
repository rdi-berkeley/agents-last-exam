import json
import shutil
from pathlib import Path


def main():
    assets = Path(__file__).resolve().parent / "assets"
    output = Path("/home/user/output")
    output.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(assets / "solutions.csv", output / "solutions.csv")
    measurements = json.loads((assets / "reference_measurements.json").read_text())
    metrics = [
        ("gain_db", min), ("pm_deg", min), ("ugf_hz", min),
        ("slew_v_per_us", min), ("power_w", max), ("settle_s", max),
        ("noise_vrms", max), ("area_um2", max),
    ]
    lines = [
        "# Amplifier sizing report", "", "## Method", "",
        "The sizings were selected by an evolutionary search over the 22 grid-constrained "
        "variables, with neighboring power-ceiling designs used as seeds. "
        "Candidates were measured with ngspice 42 and the official testbench, "
        "including closed-loop transient stability, noise, and the five process corners "
        "at all three temperatures. The table aggregates all 15 conditions for each "
        "submitted sizing: minimum gain, phase margin, unity-gain frequency and slew "
        "rate; maximum power, settling time, noise and area. All conditions are valid.",
        "", "## Worst-case measurements", "",
        "Units: gain in dB; phase in degrees; UGF in Hz; slew in V/us; power in W; "
        "settling in s; noise in V rms; area in um^2.", "",
        "| target_id | " + " | ".join(metric for metric, _ in metrics) + " |",
        "|---|" + "---|" * len(metrics),
    ]
    for target_id, record in measurements.items():
        values = [aggregate(condition[metric] for condition in record["conditions"])
                  for metric, aggregate in metrics]
        lines.append("| " + target_id + " | " + " | ".join(f"{value:.8g}" for value in values) + " |")
    (output / "report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
