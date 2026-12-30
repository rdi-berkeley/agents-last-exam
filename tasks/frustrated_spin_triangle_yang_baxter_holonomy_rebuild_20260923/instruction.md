# Constrained quantum control for twelve frustrated spin triangles

Design pulse schedules for the twelve devices S1–S12. Each schedule must implement
the supplied three-qubit target gate while cancelling bond-resolved leakage and
all specified first- and second-order static-noise coefficients.

The complete problem and delivery schema are in `/home/user/input/TASK.md`.
The mathematical model is in `/home/user/input/calculus.md`; laboratory-frame
Hamiltonians and target unitaries are in `/home/user/input/scenarios.json`.
`/home/user/input/check.py` is a standalone forward calculator. Read the task and
calculus before constructing your schedules. Local-frame calibrations and pulse
schedules are not supplied.

For each device choose three shared U3 calibrations, three shared bond-amplitude
magnitudes, and 2–96 chronological pulse segments. Each segment lasts 0.25, selects
one calibrated Pauli frame per spin, and drives at most one bond with zero or the
positive/negative shared magnitude. Magnitudes cannot exceed 0.25. Each bond needs
absolute integrated action at least 0.05. All physical residuals must be at most
`1e-8`, as defined in the calculus. Any feasible schedule is acceptable; no
particular synthesis technique or pulse ordering is required.

Work offline with the provided inputs and preinstalled tools. Python 3.12,
NumPy 1.26.4 and SciPy 1.11.4 are available. You have 3600 seconds. Do not modify
the input files. `/home/user/output` is writable.

Deliver these two required files (additional working files are allowed):
- `/home/user/output/answers.json`: the twelve schedules, following the complete
  schema in `/home/user/input/TASK.md`.
- `/home/user/output/NOTES.md`: a nonempty UTF-8 Markdown working note for human
  context. Your method, assumptions and verification observations are suggested
  topics; there are no prescribed sections or wording.

For a local forward check, run:

```bash
python3 /home/user/input/check.py --answers /home/user/output/answers.json
```
