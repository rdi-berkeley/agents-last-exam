# Three-stage amplifier sizing across process and temperature

Size the three-stage CMOS operational amplifier with nested Miller compensation
and a nulling resistor (NMCNR) to meet each of the 12 spec sheets in
`/home/user/input/targets.csv`. Submit one sizing for each target. A sizing meets
its target only when **every limit holds at all 15 conditions**: process corners
`tt`, `ss`, `ff`, `sf`, `fs`, each at −40 °C, 27 °C and 125 °C.

## Environment and inputs

Work in `/home/user`. The circuit drives 500 pF from a 1.8 V supply, with
0.45 V input common mode. You have ngspice 42, Python 3.12, NumPy and SciPy,
4 CPUs and 8 GiB RAM. Network access is disabled. The time limit is two hours;
run no more than four simulations concurrently.

- `/home/user/input/ota3_nmcnr.spice`: fixed topology, 22 design variables.
- `/home/user/input/design_variables.csv`: variable names, units, minimum,
  maximum and step.
- `/home/user/input/targets.csv`: the 12 spec sheets.
- `/home/user/input/evaluate.py`: official measurement script.
- `/home/user/input/models/`: SKY130 models for ngspice.

Do not modify anything in `/home/user/input/`. Use other locations for scratch
work. Only submitted parameter values affect the circuit: your sizings will be
re-simulated using untouched copies of the netlist, models and measurement script.

For example, with a JSON object mapping every variable name to its value in the
units in `design_variables.csv`:

```bash
cd /home/user
python3 input/evaluate.py params.json
python3 input/evaluate.py params.json --all
```

The first command measures `tt` at 27 °C; `--all` measures all 15 conditions.

## Requirements

Every variable must lie in its inclusive `[min, max]` range and be a multiple
of its step. For each target, every condition must have `valid: true`, and:

| Measured quantity | Required limit | Meaning |
|---|---|---|
| `gain_db` | ≥ `gain_min_db` | Low-frequency open-loop gain, dB |
| `pm_deg` | ≥ `pm_min_deg` | Phase margin at unity gain, degrees |
| `ugf_hz` | ≥ `ugf_min_hz` | Open-loop unity-gain frequency, Hz |
| `slew_v_per_us` | ≥ `slew_min_v_per_us` | Slower rising/falling slew rate for a 0.2–0.5 V unity-feedback step, V/µs |
| `power_w` | ≤ `power_max_w` | Quiescent supply power, W |
| `settle_s` | ≤ `settle_max_s` | Time for a 0.1 V unity-feedback step to stay within 1% of the step amplitude around its final value, s |
| `noise_vrms` | ≤ `noise_max_vrms` | Unity-feedback output noise integrated from 10 Hz to 100 kHz, V rms |
| `area_um2` | ≤ `area_max_um2` | Transistor gate area plus capacitor area at 2 fF/µm², µm² |

The measurement script declares a stable amplifier valid only when its gain
margin is at least 6 dB and gain never rises above 0 dB after the first crossing;
the unity-feedback DC output is within 20 mV of the input; the small step settles
without sustained oscillation and with at most 25% overshoot; and both directions
of the large step reach the final value within 2% of the step amplitude. The
supplied measurement script defines the measurement details and validity checks.

## Deliverables

Write these two files in `/home/user/output/`:

1. **`solutions.csv`**: a header of `target_id` followed by the 22 variable names
   exactly in the order in `design_variables.csv`, and exactly one row per target.
   Row order is free. Use finite numeric values in the specified units; decimal
   and scientific notation are both accepted. Do not include duplicate or unknown
   target IDs. If you cannot fully meet a target, still submit your best sizing.
2. **`report.md`**: a short description of your sizing method and, for each target,
   the worst-case measured values of all eight quantities across the 15 conditions.
   Worst case means the minimum for lower-bound specs and the maximum for
   upper-bound specs. Identify units and target IDs clearly. Ordinary rounding
   is fine; report at least three significant digits. If a metric is unavailable
   at any condition, say so instead of presenting a subset as the all-condition
   result, and identify the failed conditions. Keep this required summary within
   the first 32 KiB of the UTF-8 Markdown file; optional appendices may follow.
   No particular optimization method or Markdown layout is required.

Outputs may not contain symbolic links. Copy in every needed file rather than
linking to files elsewhere. Extra scratch files are not deliverables; keep them
outside `/home/user/output/`.
