# Cylinder wake: verified simulation, identification, and control

Complete the partially implemented CFD workflow in `/home/user/input`, identify the hidden
parameters of the two noisy virtual experiments, and deliver a frozen rotating-cylinder
feedback controller effective across unknown operating conditions.

The binding specification is `/home/user/input/TASK.md`. Read it together with
`docs/CONVENTIONS.md`, `docs/SCHEMAS.md`, and `configs/benchmark.yaml` in that
directory. These define the required physics, permitted numerics, public protocols,
and deliverable schemas. `README.md` explains the available commands.
The public files are the full specification; no additional solver-visible references exist.

Use the installed OpenFOAM-12 package `20250206`, `icoFoam`, and supplied synchronous
controller interface. Python 3.12 with NumPy, SciPy and PyYAML, g++, and wmake are installed.
Use `/usr/bin/python3.12` for Python commands, including in login shells. The rotating-wall
library is already compiled from the supplied source. The environment is
offline, CPU-only, with eight cores and 16 GB RAM. Do not modify the protected portions of
the starter identified by `TASK.md`. No alternative flow solver is permitted.

Write **all deliverables to `/home/user/output`**, not inside the starter directory.
`CWB_OUTPUT` already names that destination and `PYTHONPATH` points to the starter source.
Retain the exact `stage1/`, `stage2/`, `stage3/` and overall-file layouts specified in
`TASK.md` and `docs/SCHEMAS.md`, including runnable revalidation inputs, raw evidence,
the report, versions, and input hashes. Use `/home/user/work` for disposable simulation work.
Implementation edits remain in the starter; the submitted runnable cases and frozen
controller must be self-contained.

The score is the engineering assessment out of 100 minus **1.5 points per complete elapsed minute**,
clamped to zero and divided by 100. Solver runs count. The automatic runtime clock starts at
environment handoff and is captured first when your session ends; subsequent artifact transfer
and all independent verification time are excluded. The root-owned `/var/lib/cwb-timing`
directory is runtime bookkeeping, not a deliverable; do not edit it. No submission command
or manually reported time is required. At 67 complete minutes the final score is zero.

The report is assessed for substantive engineering explanations, not wording or organisation.
Both Reynolds-number mesh studies and the reported GCI/uncertainty must support the
verification conclusions. Held-out predictions must actually come from the revalidation
model, as required by `TASK.md`.
