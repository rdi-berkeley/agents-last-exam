# Reconstruct an earthquake catalogue and select its solver parameters

Work in `/home/user/earthquake`. Your public inputs are in
`/home/user/earthquake/input`, with interface definitions and the numerical Python
wrapper in `/home/user/earthquake/software`.

Complete the attached problem specification at
`/home/user/earthquake/input/problem_spec.md`. Read its referenced data schema,
physical assumptions, mathematical method guides, and admissible parameter ranges
before implementing the pipeline. Those supplied documents
define the scientific work and deliverable schemas. Recording-window identifiers
are provenance, not earthquake labels. Original dates and event identities are
not available and must not be recovered or queried externally.

Write the core algorithms yourself: priority pick deduplication with full original
pick/window provenance; receiver-dependent travel-time/amplitude Bayesian mixture
association; robust absolute location and station corrections with an ADLoc
ablation; and catalogue-time double-difference pairing and iterative relocation.
Execute at least two distinct configurations per stage within the supplied ranges,
document every attempted configuration and its diagnostics, select completed
configurations, and run the final pipeline. Existing seismic solver code and
packages are prohibited as specified in the attached problem specification.

Put every deliverable in `/home/user/earthquake/output`:

- `solver.py`, `source.zip`, `run.sh`, `config.json`, `run_manifest.json`;
- `gamma_events.csv`, `seed_events.csv`, `adloc_events.csv`, `events.csv`;
- `deduplication_map.csv.gz`, `source_window_memberships.csv.gz`;
- `pick_assignments.csv.gz`, `dd_observations.csv.gz`;
- `parameter_selection.json` and `report.md`.

Preserve the attached schemas and include any additional source modules and
diagnostics needed for reproducibility and failure accounting. Only events
actually solved by double-difference inversion belong in `events.csv`.

`run.sh INPUT_DIRECTORY NEW_OUTPUT_DIRECTORY` must reproduce the pipeline and
the declared configuration-trial evidence from public data in a fresh directory,
without prior generated catalogues or machine-specific paths. It may read the
submitted source and configurations, and use the supplied runtime wrapper. All
source needed by the pipeline must be in `source.zip` as specified.

The numerical environment is already installed: Python 3.12, NumPy 1.26.4,
SciPy 1.15.3, pandas 2.2.3, scikit-learn 1.7.0, numba 0.61.2, pyproj 3.6.1,
and matplotlib 3.9.4. Use `software/python.sh`; unlike the original deployment
wrapper, it uses the image's installed Python, so no virtual environment is
needed inside your output. Do not modify the inputs or software files.

You have 3 CPU workers, one numerical-library thread per worker, 10 GiB RAM,
no GPU, no network, and 18,000 seconds. Outputs may not contain symbolic links;
copy in every needed file rather than linking it. The schema's artifact size and
source-archive bounds also apply. Report genuine partial results and limitations
rather than inventing measurements or hidden-catalogue errors.
