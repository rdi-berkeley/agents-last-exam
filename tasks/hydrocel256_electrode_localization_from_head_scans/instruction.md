# Localize the 256-channel EEG net

Locate and number all 256 electrodes for each of the eight participants from the
merged coloured head scans in `/home/user/dossier/scans/S1.ply` through `S8.ply`.
Read `/home/user/dossier/README.md` and `participants.tsv` for the input format,
numbering convention. Coordinates are in metres in
each participant's scan frame. Even electrodes in unscanned regions must be reported.

Use only the supplied scans as participant data. The standard HydroCel GSN 256
layout bundled with MNE is available. Do not retrieve original study data, answers,
related repositories or other subject data. Network access is disabled.

## Deliverables

Put all deliverables under `/home/user/output/`:

- `electrodes.csv`: header `participant,electrode,x,y,z`, exactly one finite position
  for each electrode 1–256 for each participant S1–S8. Do not report Cz. Row order
  and column order are immaterial; additional columns are ignored.
- `method.md`: describe how you obtained the locations and electrode numbers,
  how you handled missing scan coverage, and the command to regenerate the CSV.
- `code/`: executable regeneration code and every supporting file it needs.
  Provide `code/run.sh` callable as
  `bash /home/user/output/code/run.sh /home/user/dossier /home/user/output/electrodes.csv`.
  Its first argument is the input dossier directory and its second is the CSV
  destination. It must write that CSV without relying on an existing final CSV,
  network access, or files outside the supplied inputs, preinstalled environment
  and submitted code directory. It must complete within 1,200 seconds on the
  resources below. Regenerated row keys must match, with coordinates agreeing
  within 0.000001 metres. Manual, automatic and hybrid localization are all
  acceptable; include and explain any scan-specific manual annotations needed
  for replay. Generalization to unseen participants is not required.

Outputs may not contain symbolic links. Copy in every needed file rather than
linking to it. You may include extra regular files, but no additional deliverables
are required.

## Environment

Linux, 4 CPU cores, 16 GiB RAM, no GPU, and a five-hour working limit.
Use `/opt/hydrocel/bin/python` for Python 3.13.12 with NumPy 2.5.2, SciPy 1.18.0
and MNE 1.12.1. The same environment includes `plyfile`, `trimesh`, `numba`,
`opencv-python-headless`, `scikit-learn`, `matplotlib`, `pandas` and Pillow.
These packages are preinstalled; PyPI is not reachable during the task.
