# Splenoportal anatomy and pancreatic vessel-interface audit

Prepare an editable splenoportal anatomy map for a pancreatic CT research review. Delineate the pancreas, spleen, and combined portal-vein/splenic-vein territory on the supplied CT. Follow the venous course across the pancreatic bed toward the splenic hilum. Review each target in three planes and the vessel endpoints in 3D. Report image-derived volumes, physical extents, boundary distances, and directed proximity percentages. These are descriptive research measurements, not clinical risk estimates.

Open `/home/user/input/start.mrb` in **3D Slicer 5.12.4**. The original CT, empty segmentation, empty label map and manifest are in `/home/user/input/`; data attribution and licensing are in `/home/user/SOURCES.txt` and `/home/user/LICENSE_DATA.txt`. Preserve these inputs. Use the original CT samples and grid throughout; do not resample or smooth the final raster masks. Where target labels compete, the higher numeric label takes precedence: 3, then 2, then 1.

The environment provides the Linux build of Slicer (rather than Windows), available as `Slicer` or `/opt/slicer/Slicer`, its bundled Python, and system Python with NumPy, SciPy, nibabel and Pillow. The desktop supports interactive Slicer; local scripts may also be used. Work offline: network access is blocked and no remote downloads or retrieval are available. Resources are **4 CPUs and 16 GiB RAM**, with no GPU. Put intermediates in `/home/user/work/`.

## Deliverables

Save exactly these **six nonempty regular files**, directly in `/home/user/output/`. Do not add directories or other entries there. Outputs may not contain symbolic links: every needed file must be copied in or embedded. Reopen the native scene and segmentation to confirm they remain editable and self-contained.

| Label | Segment ID and exact segment name |
|---|---|
| 1 | `pancreas` |
| 2 | `spleen` |
| 3 | `portal_vein_and_splenic_vein` |

All three final masks must be nonempty and mutually disjoint. Background is 0.

1. **`scene.mrb`** — self-contained editable Slicer scene. Include the unchanged scalar volume named `CT`, the unchanged empty `InitialSegmentation`, and your populated `FinalSegmentation`. Both segmentation nodes contain exactly the three IDs and names above. The CT and these segmentations have no parent transforms. Final masks equal the NIfTI masks on the original CT grid. All scene dependencies are embedded. Display colors, window settings and view layout are your choice.
2. **`final.seg.nrrd`** — standalone editable Slicer segmentation, containing exactly those IDs and names and the same final masks in original-grid geometry. Cropped storage extents, lossless storage-axis permutations/flips and lossless compression are allowed when physical voxel-center masks remain identical.
3. **`final_labels.nii.gz`** — integer-valued 3D NIfTI labels 0–3. Preserve the original CT's voxel axis order, shape and IJK-to-RAS affine to an absolute tolerance of **0.0001 mm**. Specify mm spatial units and a valid sform. A qform may be undefined; if defined, it must agree with the CT affine to the same tolerance. Numeric storage dtype is unrestricted provided all voxel values are exactly valid integers.
4. **`measurements.csv`** — UTF-8 comma-delimited CSV with this header in this order:

   `label,segment_id,voxel_count,volume_ml,mean_hu,span_s_mm,centroid_r_mm,centroid_a_mm,centroid_s_mm`

   Exactly one row for each label, in numeric order. `label` and `voxel_count` are integers; `segment_id` is the exact string above. The remaining fields are decimal numbers:
   - `volume_ml`: count × absolute determinant of the CT affine's 3×3 linear part / 1000.
   - `mean_hu`: arithmetic mean of original CT samples within that mask.
   - `span_s_mm`: maximum minus minimum physical S coordinate of foreground voxel centers, in mm.
   - `centroid_r_mm`, `centroid_a_mm`, `centroid_s_mm`: arithmetic mean RAS position of all foreground voxel centers, in mm.

   Counts must be exact. Absolute numerical tolerances are **0.001 mL** for volume, **0.01 HU** for mean, and **0.1 mm** for span and centroid coordinates. For an empty class, count and volume are zero and the remaining numeric cells are blank (although an empty final class is not an acceptable completed map).
5. **`qc_report.json`** — UTF-8 JSON object with exactly four keys:
   - `task_id`: string `MEDSEG-QC-038`.
   - `components_26`: object with exactly the three segment-ID keys, each mapping to the integer number of 26-connected foreground components.
   - `pair_gaps_mm`: object with exactly the two ordered pair keys below, each mapping to the minimum Euclidean distance between the two masks' boundary voxel-center samples in physical RAS mm. Tolerance **0.1 mm**.
   - `near_surface_pct`: object with exactly the same ordered pair keys, each mapping to the percentage (0–100) of the first segment's boundary samples within **3.0 mm**, inclusive, of the nearest second-segment boundary sample. Tolerance **0.01 percentage points**.

   Required pair keys are `portal_vein_and_splenic_vein__pancreas` and `portal_vein_and_splenic_vein__spleen`. A boundary sample is a foreground voxel center with at least one of its six face-neighbors outside its own class; outside the image also counts as background. If either member of a pair is empty, both pair measurements are `null`.
6. **`provenance.json`** — UTF-8 JSON object with exactly `task_id`, `software`, `software_version`, `ct_sha256`, and `method`. All are strings: use `MEDSEG-QC-038`, `3D Slicer`, `5.12.4`, the lowercase SHA-256 of the supplied `/home/user/input/ct.nii.gz` file bytes, and a nonblank description of your actual annotation and measurement approach, respectively.

For both JSON files, numbers must be JSON numbers (not strings or booleans), undefined values must be `null`, and duplicate or extra keys are not allowed. NaN and infinities are prohibited in all reports. UTF-8 BOM, LF or CRLF line endings, ordinary CSV quoting, arbitrary JSON key order/indentation, and equivalent fixed-point or scientific notation are accepted. Textual precision is unrestricted; preserve the stated numerical accuracy.
