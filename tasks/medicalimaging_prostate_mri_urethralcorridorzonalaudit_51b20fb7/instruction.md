# Prostate MRI zonal and urethral contour audit

Review the supplied axial T2-weighted prostate MRI. Delineate the peripheral and transition zones across their visible extent. Track the intraprostatic urethral course from apex to base in linked views and draw a standardized nominal 6 mm diameter circular axial corridor centered on that course, ending at the visible intraprostatic endpoints. Keep adjacent anatomy out of the three target labels. The recipient will use your editable workspace, masks and quantitative audit to review the corridor location and coverage in relation to the two zones.

## Environment and inputs

Use the legal files in `/home/user/input/`: `mri.nii.gz`, `initial_labels.nii.gz`, `start.itksnap`, `labels.txt`, and `manifest.json`. Source and rescale information is in `/home/user/input/DATA_NOTES.txt`. The initial segmentation is blank. Put working files and relocation-test copies in `/home/user/work/`.

This environment uses native Linux ITK-SNAP 4.4.0 (build 20250909) instead of the Windows host. `itksnap`, `itksnap-wt`, Convert3D (`c3d`), and Python with NumPy, SciPy, nibabel, pynrrd, SimpleITK and matplotlib are installed. A Linux-path working copy of the starting workspace is `/home/user/work/start.itksnap`. The desktop launcher opens it. Internet access is disabled. You have 4 CPUs, 8 GiB RAM and 120 minutes. All segmentation methods are permitted; the delivered workspace must remain editable in ITK-SNAP.

## Delivery

Deliver exactly these eight nonempty ordinary files directly in `/home/user/output/`, with no additional entries or subdirectories:

1. `final.itksnap`
2. `mri.nii.gz`
3. `final_labels.nii.gz`
4. `final_labels.nrrd`
5. `measurements.csv`
6. `urethra_trace.csv`
7. `qc_report.json`
8. `provenance.json`

Outputs may not contain symbolic or hard links. Copy every needed file into the output directory. Text files must be UTF-8. CSV uses comma delimiters with conventional double-quote escaping; LF or CRLF is accepted. Numeric text may use decimal or scientific notation with a dot decimal separator and no thousands separators; precision is unrestricted provided tolerances are met. All numeric values must be finite. No extra CSV rows/columns, JSON keys, or duplicate JSON keys are allowed. JSON keys have the order specified below; whitespace/indentation is unrestricted. Counts, labels and indices are integers, not booleans or numeric strings in JSON. Other JSON quantities are numbers, not strings. Nullable values are explicitly identified below.

### Editable workspace and original MRI

`final.itksnap` must open in ITK-SNAP with exactly two layers in this order: MainRole `mri.nii.gz`, SegmentationRole `final_labels.nii.gz`. Preserve the three supplied label names and integer identities from `labels.txt`; display colors and opacity may vary. Use direct co-located paths without image transformations. Equivalent same-directory path representations are permitted if the workspace opens after relocation. Verify portability by opening a copy with its two companion files in a fresh directory under `work/`.

`mri.nii.gz` must be a byte-identical copy of the legal axial T2 image. Its values are arbitrary scanner units after documented DICOM rescale; preserve the source samples and native physical geometry.

### Segmentation and exchange

`final_labels.nii.gz` is a scalar three-dimensional integer labelmap on the original MRI IJK grid:

| Value | Name | Extent |
|---|---|---|
| 0 | Clear Label | All tissue outside the target labels |
| 1 | Peripheral Zone | Outer posterolateral gland tissue |
| 2 | Transition Zone | Inner gland around the proximal urethra; exclude visible central zone and anterior fibromuscular stroma |
| 3 | Urethral Corridor | Nominal 6 mm diameter circular axial cross-section centered on the estimated intraprostatic urethral course |

Follow a curved urethral course by inspecting adjacent slices. Stop at the apical exit and basal entry at the bladder neck. Exclude membranous urethra, bladder and extraprostatic tissue. The classes must not overlap: where the corridor meets either zone, assign the voxel to label 3. Both zones and the corridor must be present.

Preserve source shape and orientation, with positive sform code. Match the original RAS affine and sform, and match any coded qform to the source geometry, to absolute tolerance 0.0001 per matrix element. Spatial units must be mm. Use native zero-based axial slice indices K. Do not interpolate label values or resample the source grid.

`final_labels.nrrd` is a single embedded scalar 3D NRRD with exactly the same samples and physical grid as the NIfTI labels. LPS or equivalent RAS direction conventions are permitted. When reopened by Convert3D as NIfTI RAS, labels must agree exactly and the affine must agree to absolute tolerance 0.0001 per matrix element.

### measurements.csv

Exact header:
```text
structure,label,voxel_count,volume_ml,mean_t2_au
```
Exactly three rows in this order: `peripheral_zone,1`, `transition_zone,2`, `urethral_corridor,3`. `voxel_count` is the number of voxels with that label. `volume_ml` = voxel_count × abs(det(affine[:3,:3])) / 1000. `mean_t2_au` is the mean of the original image samples after rescale, accumulated in 64-bit precision. An empty region has zero count and volume and an empty mean cell. Text and integer fields must match exactly. Absolute tolerances: 0.001 mL for volume, 0.01 arbitrary units for mean.

### urethra_trace.csv

Exact header:
```text
k,voxel_count,area_mm2,center_ras_r_mm,center_ras_a_mm,center_ras_s_mm
```
One row for every native slice, including empty slices, in ascending zero-based K order. `voxel_count` counts label-3 voxels in that slice. Area = count × norm(cross(affine[:3,0], affine[:3,1])) in mm². Map the mean IJK voxel-center position with the image affine to obtain the three physical RAS coordinates in mm. Empty slices have zero count/area and three empty center cells. Counts and K are exact; area and coordinates have absolute tolerance 0.001.

### qc_report.json

Object with these exact keys in order:

- `task_id`: string `MEDSEG-QC-059`.
- `voxel_volume_mm3`: abs(det(affine[:3,:3])).
- `nominal_corridor_diameter_mm`: number 6.0.
- `structures`: object with keys `peripheral_zone`, `transition_zone`, `urethral_corridor` in that order. Each value is an object with keys `voxel_count`, `components_26`, `centroid_ras_mm` in that order. Count connected components using 26-neighbor connectivity. Centroid is a three-number RAS-mm array obtained by applying the affine to mean voxel-center IJK. Empty structures have zero counts/components and null centroid.
- `urethra_trace`: object with keys `occupied_slice_count`, `first_k`, `last_k`, `internal_missing_slices`, `adjacent_segment_length_mm`, `max_adjacent_center_offset_mm`, `mean_area_mm2`, `median_area_mm2` in that order. First/last are integer occupied K extremes. Internal missing slices = last − first + 1 − occupied count. Length is the sum of Euclidean distances between centers on consecutive occupied K pairs only; do not bridge gaps. Maximum adjacent offset is the maximum displacement magnitude after subtracting the component along the normalized third affine column. Mean/median area use occupied slices only. Empty traces have zero occupied count, missing count and length, and null extremes, offset, mean and median. With no adjacent occupied pair, use zero length and null maximum offset.

Integers and keys must match exactly; other numbers have absolute tolerance 0.001 in the stated units.

### provenance.json

Object with these exact keys in order: `task_id`, `revision`, `case`, `software`, `software_version`, `build`, `mri_sha256`, `initial_labels_sha256`, `method`, `transforms`.

Use task identity, revision, case and source hashes from `input/manifest.json`. Use string values `ITK-SNAP`, `4.4.0` and `20250909` for software, software_version and build. Record the actual editing and review method in a nonempty string. `transforms` must be the empty array `[]`.
