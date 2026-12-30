# Segment and count nuclei in a low-memory 3D volume

Segment every cell nucleus in the light-sheet fluorescence volume as one 3D
instance, and count the nuclei. Work in `/home/user`. The volume must be processed
in pieces to fit the memory limit; reconcile nuclei crossing piece boundaries so
each nucleus ends up with exactly one label. You may use any method, including
methods that do not use the supplied models.

## Starting files and environment

- `/home/user/volume.tif`: a uint16 stack of shape `(170, 640, 640)`, axes
  `(z, y, x)`, with voxel sizes `(2.5, 0.43, 0.43)` micrometres. ImageJ metadata
  carries the same calibration. This is one time point of a live vertebrate
  embryo with a nuclear fluorescent label, imaged by light-sheet microscopy,
  deconvolved and dual-view fused.
- `/home/user/meta.json`: voxel size, dtype and shape.
- `/home/user/check_output.py`: a format-only checker, not an accuracy check.
  Run `python check_output.py /home/user/results /home/user/meta.json`.
- `/home/user/models/`: Cellpose 3 checkpoints `cyto3`, `nucleitorch_0`,
  `lightsheet_xy` (fine-tuned on comparable xy slices), and `lightsheet_ortho`
  (fine-tuned on comparable xz/yz slices), their supplied size-calibration files,
  and `SHA256SUMS`. Copy the files into `~/.cellpose/models/` to load them by name,
  or use their explicit paths. No downloads are needed.

Linux provides **4 CPU cores, no GPU, a hard 2048 MiB memory limit, and 4 hours**.
Network access is disabled. Python 3.12, Cellpose 3.1.1.3, PyTorch 2.14 (CPU),
numpy 2.0.2, scipy, scikit-image 0.25, zarr 3.3, tifffile, pandas and dask are
preinstalled. The annotations, scoring code and reference results are not available.
Do not search for, download or use published annotations or solutions for this data.

## Deliverables

Write only the following deliverables inside `/home/user/results/`:

1. `labels.tif`: a 3D uint16 or uint32 TIFF of shape `(170, 640, 640)` in the
   frame of `volume.tif`. Zero is background; each nucleus has one unique positive
   label. A Zarr array directory `labels.zarr` with the same shape, dtype and
   semantics is equally acceptable. Submit either representation; if both are
   present, `labels.tif` is used.
2. `nuclei.csv`: header exactly `label,z,y,x,volume_voxels`, one row per positive
   label. The z, y, x values are that label's centroid in voxel coordinates;
   `volume_voxels` is the number of voxels carrying that label. Row order and
   positive label numbering are unrestricted.
3. `summary.json`: `{"n_nuclei": <int>}`, the number of positive labels.

Outputs may not contain symbolic links. Every needed file must be copied into the
deliverable directory, including every chunk and metadata file of a Zarr array.
Keep scripts, intermediate arrays and environments outside `results/`.

## Acceptance

The result is evaluated against independent 3D annotations by three experts.
Nuclei marked by fewer than two annotators are ignored. Nuclei cut by any face
of the volume are also ignored: any voxel on the first or last plane in z, y or x
makes that annotated nucleus a boundary nucleus. Predictions with **at least half
their voxels inside ignored nuclei** count neither for nor against you in the
accuracy metrics; they still need valid labels and CSV rows and are included in
the total label count.

All of these preconditions must hold:

- **Validity:** the required shape, dtype and CSV schema hold; each positive label
  is a single 26-connected component; each `volume_voxels` equals its label's voxel
  count; each finite centroid, rounded to integer voxel coordinates, lies inside
  its own label's bounding box. The format checker does not test connectivity.
- **Count:** `n_nuclei` equals the number of positive labels and lies in
  **[1000, 10000]**, inclusive.
- **Instance F1 ≥ 0.75:** a match is a one-to-one pairing of a predicted label
  and scored annotated nucleus at **IoU > 0.5** (strict). Precision is over
  predictions not excluded by the ignore rule; recall is over scored nuclei.

The result passes only if these preconditions hold and the **split rate is at most
3%**. A scored nucleus is split when two or more non-excluded predicted labels
each cover **at least 20%** of its voxels. The split rate is the number of such
nuclei divided by the number of scored nuclei. This is a single all-or-nothing
criterion; the preconditions earn no partial credit.
