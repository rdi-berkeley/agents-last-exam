# Lumbar muscle composition audit

Prepare an editable CT annotation for study `MEDSEG-QC-041`. Delineate both iliopsoas and both autochthonous paraspinal muscle territories across their visible extent, and identify L3 as a landmark. Follow the muscle fascia in three planes, separating adjacent fat, bone and other muscles while retaining tissue inside the named muscle envelope. Review laterality and the lumbar landmark in 3D. Calculate whole-volume measurements and per-muscle composition on the L3-centroid slice defined below.

Open `/home/user/input/start.mrb` in 3D Slicer. The unchanged CT, empty segmentation template, empty label volume and label/geometry manifest are also in `/home/user/input/`. Preserve the supplied inputs. Use `/home/user/work/` for intermediates. Construct the final editable annotation, calculate quantitative/spatial QC, export the six files below, and reopen the scene and standalone segmentation.

This environment runs **3D Slicer 5.12.4 on Linux** rather than Windows. Launch it with `Slicer`; its bundled Python and system Python with NumPy, SciPy, NiBabel and pynrrd are available. The environment is offline, with **4 CPU cores, 16 GiB RAM and no GPU**. Built-in modules and local scripts are permitted. Source attribution and the data license are in `/home/user/DATA_SOURCES.txt` and `/home/user/LICENSE_DATA.txt`.

## Deliverables

Save exactly six nonempty ordinary files directly in `/home/user/output/`. Do not put intermediate files or subdirectories there. Outputs must not contain symbolic links: copy in every needed file, including resources embedded in the scene. All five final masks must be nonempty and disjoint. The mapping below is exact: each segmentation's segment ID **and display name** must be the listed string.

| Label | Segment ID and name |
|---|---|
| 0 | background (not a segment) |
| 1 | iliopsoas_left |
| 2 | iliopsoas_right |
| 3 | autochthon_left |
| 4 | autochthon_right |
| 5 | vertebrae_L3 |

1. **`scene.mrb`** — A self-contained editable Slicer scene. Retain the untransformed scalar volume named `CT`, with unchanged original voxel values and geometry. Retain the unchanged empty `InitialSegmentation` and add a nonempty `FinalSegmentation`. Each segmentation contains exactly the five segment IDs/names above. The final masks equal `final_labels.nii.gz` on the original CT grid. Segmentation nodes must be untransformed; embedded storage may be cropped on the original voxel lattice.
2. **`final.seg.nrrd`** — A standalone editable Slicer segmentation containing exactly those five IDs/names, with the same disjoint original-grid masks as the NIfTI and the scene. Cropped storage or multiple layers are permitted if they preserve the original voxel lattice and masks without resampling.
3. **`final_labels.nii.gz`** — A 3D NIfTI with integer-valued labels 0–5. Preserve CT voxel order, shape and IJK-to-RAS affine within `0.0001`, with mm units and a valid nonzero sform. If qform is defined, it must agree with the original CT affine within the same tolerance.
4. **`measurements.csv`** — UTF-8 CSV with this exact header, one row per label 1–5 in numeric order:

   `label,segment_id,voxel_count,volume_ml,mean_hu,span_s_mm,centroid_r_mm,centroid_a_mm,centroid_s_mm`

   `label` and `voxel_count` are integers; `segment_id` is the exact string above. Volume is voxel count times the absolute determinant of the original affine's 3×3 spatial block divided by 1000, in mL. Mean HU uses original CT samples within the mask. Span is the maximum minus minimum physical S coordinate of voxel centers, in mm. Centroids are the arithmetic means of all voxel-center RAS positions, in mm. If a class is empty, count and volume are zero and the remaining numeric cells are blank.
5. **`qc_report.json`** — UTF-8 JSON object with exactly these keys:
   - `task_id`: string `MEDSEG-QC-041`.
   - `components_26`: object mapping each of the five segment IDs to its integer 26-connected component count.
   - `pair_gaps_mm`: object with exactly `iliopsoas_left__autochthon_left` and `iliopsoas_right__autochthon_right`. Each value is the minimum Euclidean distance in RAS mm between the two classes' boundary samples. A boundary sample is a foreground voxel center having at least one of its six face-neighbors outside its own class; the exterior of the image is outside. Use `null` if either class is empty.
   - `landmark_slice`: object with exactly `k` and `muscles`, as defined below.
6. **`provenance.json`** — UTF-8 JSON object with exactly `task_id` (`MEDSEG-QC-041`), `software` (`3D Slicer`), `software_version` (`5.12.4`), `ct_sha256` (SHA-256 hex digest of `/home/user/input/ct.nii.gz` as supplied), and `method` (a nonempty string describing your approach).

## Landmark slice and precision

Calculate the zero-based original IJK slice index `k` as `floor(mean(k coordinates of all vertebrae_L3 voxel centers) + 0.5)`. This is an integer, not a rounded RAS coordinate. If L3 is empty, use `null` for `k` and `{}` for `muscles`.

Otherwise, `muscles` maps each of `iliopsoas_left`, `iliopsoas_right`, `autochthon_left`, `autochthon_right` to an object with exactly:
- `area_mm2`: its labeled voxel count on slice `k` times the norm of the cross product of the original affine's spatial columns 0 and 1.
- `mean_hu`: the mean of all original CT samples in that slice mask, or `null` if the slice mask is empty.
- `muscle_density_area_mm2`: the area contributed only by slice-mask samples in the **inclusive interval [-29, 150] HU**.

An empty slice mask has zero for both areas. Areas use mm²; attenuation uses HU. Landmark areas and means must be accurate within `0.01 mm²` and `0.01 HU`; `k` must be exact. Other report values use exact integer counts, `0.001 mL` volume, `0.01 HU` mean, and `0.1 mm` spatial tolerances.

Use actual JSON numbers (integers for component counts and `k`), not numeric strings or booleans. Use `null` for undefined JSON values, never NaN or infinity. JSON keys may be in any order but must not be duplicated or supplemented. CSV is comma-delimited with ordinary CSV quoting; LF or CRLF and an optional UTF-8 BOM are acceptable. Numeric precision and fixed-point/scientific notation are unrestricted provided these tolerances hold. JSON whitespace and an optional UTF-8 BOM are likewise unrestricted.
