# Torso PET/CT compartment metabolic burden

Review the supplied paired FDG PET and CT for this study-based contour audit. Delineate
the FDG-avid torso foci supported by the image pair. Use the aligned CT to establish
anatomic context, resolve discrete foci, and distinguish target uptake from adjacent
physiological uptake, urinary activity, and image artifacts. Track the full
three-dimensional support of each selected region through linked native PET slices.
Partition the accepted lesion voxels at the supplied inferior T12 reference plane and
deliver an editable ITK-SNAP project with regional metabolic-burden measurements.
This is a software exercise on the supplied study, not clinical patient management.

## Environment and delivery

Use the legal study files in `/home/user/input/`. Their identities, geometry, and
`cut_plane_s_mm` are in `/home/user/input/manifest.json`; source preparation and
attribution are in `/home/user/input/SOURCES.txt`. The starting workspace is
`/home/user/input/start.itksnap`, with an empty segmentation and the supplied label palette.

The workstation runs Linux with ITK-SNAP 4.4.0 (build 20250909), including `itksnap`,
`itksnap-wt`, and Convert3D `c3d`, rather than Windows. Python with NumPy, SciPy,
nibabel, pynrrd, and Pillow is also installed. There are 4 CPUs and 16 GiB RAM.
Network access is disabled; all required inputs and tools are already local.
Image-processing scripts may support contouring and quality checks.

Keep intermediates and relocation-test copies in `/home/user/work/`. Deliver exactly
the eight nonempty ordinary files listed below in `/home/user/output/`, with no extra
entries or subdirectories. Outputs must not contain symbolic or hard links; copy in
every needed file. Use UTF-8 text; an optional BOM and LF or CRLF line endings are accepted.
JSON objects must have the stated keys in the stated order, without duplicates or
extra keys. Numeric JSON values must be finite numbers, not strings or booleans.
CSV numeric values may use decimal or scientific notation, with a decimal point and
no thousands separators. CSV quoting is permitted.

## Files

### `final.itksnap`

An editable, portable workspace that opens in the installed ITK-SNAP. In this order,
use MainRole `suv.nii.gz`, OverlayRole `ct_resampled.nii.gz`, and SegmentationRole
`final_labels.nii.gz`. Keep the supplied label palette, including colors, names,
opacity, and visibility. Use co-located paths, apply no transforms, and verify that
a copy relocated to a fresh folder reopens with these layers and visible labels.
The saved view and cursor position are otherwise free.

### `suv.nii.gz`

A byte-identical copy of the supplied quantitative body-weight-standardised FDG PET
channel. The native PET lattice carries physical millimetres. Use calibrated SUVbw
samples after any NIfTI slope/intercept and preserve the source numerical scale.

### `ct_resampled.nii.gz`

A byte-identical copy of the supplied co-acquired CT overlay. This contains Hounsfield
units sampled onto the PET lattice as documented in `SOURCES.txt`. Use this channel for
the paired CT mean. No further resampling is required.

### `final_labels.nii.gz`

A scalar integer three-dimensional labelmap on the supplied PET voxel lattice:

- 0: Clear Label
- 1: Superior Compartment Lesion
- 2: Inferior Compartment Lesion

Only annotated tumour foreground receives a nonzero code. The classes are disjoint
and each must contain foreground. Assign label 1 when the RAS S-coordinate of the
voxel center is greater than or equal to `cut_plane_s_mm`; assign label 2 otherwise.
Preserve the source IJK shape, ordering, and physical space in mm. Require a positive
sform code. The effective affine, sform, and any coded qform must agree with the
supplied PET to absolute tolerance 0.0001 per matrix element. Do not interpolate,
reorient, or register the labels.

### `final_labels.nrrd`

One embedded scalar three-dimensional NRRD, retaining the same label IDs, voxel
samples, and original geometry. Detached payloads are invalid. Standard ITK export
uses LPS physical directions. On NIfTI RAS read-back, the lattice and labels must
be identical, with absolute affine tolerance 0.0001 per element.

### `measurements.csv`

Use exactly this comma-separated header and column order:

```text
structure,voxel_count,metabolic_tumour_volume_ml,mean_suvbw,max_suvbw,total_lesion_glycolysis_suvbw_ml,mean_ct_hu
```

Provide exactly three rows, in this order: `torso_union`, `superior_compartment`,
`inferior_compartment`. The union is labels 1 and 2 together; each other row measures
its respective class. `structure` is the literal row key. `voxel_count` is the exact
nonnegative integer count. Calculate volume in mL as count times
`abs(det(affine[:3,:3])) / 1000`. Calculate arithmetic means with 64-bit accumulation
from the corresponding original channel. `max_suvbw` is the maximum original SUVbw
over the region. TLG in SUVbw times mL is mean SUVbw times volume in mL.

Absolute tolerance is 0.001 for volume, SUV, and TLG, and 0.01 HU for CT mean.
Counts and keys must be exact. If a region is empty, report zero count, volume,
and TLG; leave its mean SUVbw, maximum SUVbw, and mean CT cells empty. An empty
compartment is not a complete work product.

### `qc_report.json`

Use an object with exact ordered keys `task_id`, `voxel_volume_mm3`,
`cut_plane_s_mm`, `structures`. Set `task_id` to the string `MEDSEG-QC-058`,
`voxel_volume_mm3` to `abs(det(affine[:3,:3]))`, and `cut_plane_s_mm` to the
manifest's S plane. `structures` is an object whose keys are the three CSV row
keys in the same order. Each structure is an object with these ordered keys:

- `voxel_count`: exact nonnegative integer count.
- `components_26`: exact nonnegative integer count of 26-connected components.
- `centroid_ras_mm`: three numeric values `[R, A, S]`, computed from the mean
  foreground voxel-center IJK position and the input affine; `null` if empty.
- `wrong_side_voxels`: nonnegative integer count of voxels assigned to the wrong
  side of the stated plane for each labelled row (zero for a complete result).
  Use `null` for the union.

For an empty region counts are zero and the centroid is `null`. JSON numeric absolute
tolerance is 0.001; integer counts are exact. Undefined values are JSON `null`.

### `provenance.json`

Use exact ordered keys `task_id`, `revision`, `case`, `software`,
`software_version`, `build`, `suv_sha256`, `ct_resampled_sha256`,
`initial_labels_sha256`, `method`, `transforms`.
Take the task ID, revision, case, and input hash strings from the manifest.
Set the software identity strings to `ITK-SNAP`, `4.4.0`, and `20250909`.
`method` is nonempty free text accurately describing your image assessment,
physical partition, and export method. `transforms` must be the empty array `[]`.
