# Native lumbar-disc contour and thickness audit

Delineate the lowest three intervertebral disc envelopes in the supplied 3D T2 SPACE lumbar MRI. Identify the lowest mobile interspace immediately above the sacrum by examining the image. Name the discs **Caudal Disc 1**, **Caudal Disc 2**, and **Caudal Disc 3**, from caudal to cranial. Follow each entire disc on adjacent sagittal slices and confirm it in axial and coronal views. Include annulus and nucleus within the visible disc envelope; separate disc/cartilage from adjacent vertebral bone and the spinal canal. Use these ordinal labels even when conventional L-level numbering is uncertain.

Deliver an editable native-grid workspace and regional thickness audit. Use each submitted disc's center to select its native sagittal plane, calculate anterior/middle/posterior thickness using the convention below, and identify the disc with the smallest middle thickness. These are acquisition-geometry measurements for contour review, not a clinical diagnosis.

## Environment and delivery

Work in `/home/user`. Legal case material is in `/home/user/input/`: `mri.nii.gz`, `initial_labels.nii.gz`, `start.itksnap`, `labels.txt`, and `manifest.json`. Keep intermediates and portable test copies in `/home/user/work/`. This offline Linux environment provides ITK-SNAP 4.4.0 (build 20250909), its `itksnap-wt` workspace tool and Convert3D (`c3d`), plus Python with NumPy, SciPy, NiBabel, SimpleITK, pynrrd, Pillow and Matplotlib. The native Linux release replaces the reference Windows operating environment, not the application. Resources: **2 CPUs, 16 GiB RAM**.

Submit exactly these eight nonempty ordinary files directly in `/home/user/output/`, with no extra entries or subdirectories. Outputs may not contain symbolic links or hard links; copy in every needed file. All text is UTF-8 (a UTF-8 BOM is permitted). JSON must use the ordered schemas below with no duplicate or extra keys. Counts and indices are JSON integers, measurements are finite JSON numbers, and missing values use the specified `null`. Numeric strings, NaN, and Infinity are not numbers. Decimal/scientific notation, whitespace, CSV quoting and LF/CRLF line endings are unrestricted where they preserve the stated values and ordering.

### `final.itksnap`

An editable, relocatable ITK-SNAP native workspace with three ordered, co-located layers: `MainRole` is `mri.nii.gz`; the first `SegmentationRole` is `initial_labels.nii.gz`; the second is `final_labels.nii.gz`. Retain the supplied label names, colors, opacity and visibility, and no transforms. When examining the finished scene, select the final segmentation layer. Verify that the workspace reopens from a disjoint copied folder containing its three image files.

### `mri.nii.gz` and `initial_labels.nii.gz`

Byte-identical copies of the supplied native MRI and supplied all-zero segmentation, respectively. The MRI stores the original MetaImage intensities losslessly on the original voxel lattice. Report mean signal in this source scale, in arbitrary units (AU), applying the NIfTI slope and intercept.

### `final_labels.nii.gz`

A scalar integer 3D labelmap. Value 0 is Clear Label; values 1, 2 and 3 are Caudal Disc 1, 2 and 3. All three classes must be nonempty and disjoint. Preserve the image shape and native IJK ordering without reorientation or resampling. Use mm spatial units and a positive sform code. The sform, any coded qform, and the effective RAS affine must match the original MRI to absolute tolerance **0.0001 per element**.

### `final_labels.nrrd`

A single-file scalar 3D NRRD with embedded voxel data. Preserve the original lattice, discrete values and physical coordinates. Standard ITK export uses LPS space directions; Convert3D read-back into NIfTI RAS must match the original affine to **0.0001 per element** and match all submitted label voxels exactly.

### `measurements.csv`

Comma-delimited, with this exact header and column order:

```text
structure,label,voxel_count,volume_ml,mean_mri_au
```

Exactly three data rows in label order: `caudal_disc_1,1`, `caudal_disc_2,2`, `caudal_disc_3,3`. `voxel_count` is the integer number of foreground voxels for that label. `volume_ml` is `voxel_count * abs(det(affine[:3,:3])) / 1000`. `mean_mri_au` is the arithmetic mean of original MRI signal within that label, accumulated in float64. Absolute tolerances are **0.001 mL** and **0.01 AU**. An empty class has count 0, volume 0, and an empty mean cell.

### `qc_report.json`

An object with exactly these keys in order: `task_id`, `voxel_volume_mm3`, `native_axcodes`, `discs`, `minimum_middle_thickness_level`.

- `task_id`: string `MEDSEG-QC-057`.
- `voxel_volume_mm3`: `abs(det(affine[:3,:3]))`, in mm³.
- `native_axcodes`: three-string array copied from the input manifest.
- `discs`: object with keys `caudal_disc_1`, `caudal_disc_2`, `caudal_disc_3`, in that order.
- Each disc object has exactly these keys in order: `voxel_count`, `components_26`, `centroid_ras_mm`, `sagittal_index`, `span_columns`, `profile_mm`, `columns_per_region`.
- `voxel_count`: integer count; `components_26`: integer count of 26-neighbor connected components.
- `centroid_ras_mm`: three-number RAS array in mm, obtained by applying the original affine to the mean zero-based IJK centers of all foreground voxels of that class.

The native axis codes identify LR, AP and SI axes; here they are P, I, R in IJK order. Select `sagittal_index` by taking the median native LR index across all foreground voxels of the disc and rounding with `floor(median + 0.5)`. In that native sagittal plane enumerate AP columns anterior to posterior: increasing native index for code P, decreasing for A. Use the full inclusive span from first to last occupied AP column; its length is `span_columns`.

For column `c`, zero-based from the anterior endpoint, assign its center to region index `min(2, floor(3*(c+0.5)/span_columns))`, where 0, 1, 2 mean anterior, middle, posterior. Count the longest contiguous foreground run along the native SI voxel axis, and multiply that integer by `norm(affine[:3, si_axis])` in mm. Interior empty columns contribute 0 mm. These are native-axis chords, retaining the native oblique acquisition geometry.

- `profile_mm`: object with keys `anterior`, `middle`, `posterior` in that order, holding the mean thickness of all assigned columns in each region.
- `columns_per_region`: the same ordered keys, with integer column counts including interior empty columns.
- A nonempty disc whose selected plane is empty keeps its `sagittal_index`, has span and regional counts 0, and profile values `null`.
- An empty disc has voxel/component counts and span 0, centroid and sagittal index `null`, regional thicknesses `null`, and regional column counts 0. A region without assigned columns has thickness `null`.
- `minimum_middle_thickness_level`: one of the three disc keys with the smallest defined middle thickness, ties resolved by smaller label ID; `null` only if no middle value is defined.

Recomputed JSON float values have absolute tolerance **0.001**. Empty-class conventions support an honest audit of an incomplete contour, but the requested completed product contains all three discs.

### `provenance.json`

An object with exactly these keys in order: `task_id`, `revision`, `case`, `software`, `software_version`, `build`, `mri_sha256`, `initial_labels_sha256`, `method`, `transforms`.

Copy task ID, revision, case and input SHA-256 strings from the manifest. Use strings `ITK-SNAP`, `4.4.0`, `20250909` for software, version and build. `method` is a nonempty string documenting your actual disc decisions, measurements and export. `transforms` is the empty array `[]`.
