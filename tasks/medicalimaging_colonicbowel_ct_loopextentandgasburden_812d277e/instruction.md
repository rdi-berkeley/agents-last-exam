# Gastrointestinal compartments and gas burden

Prepare a gastrointestinal compartment and gas-volume set for an abdominal CT reproducibility study in 3D Slicer. Delineate the complete visible large-bowel course represented by **colon**, including its distal bowel extent, and separately delineate **stomach** and **small_bowel**. Here small_bowel covers jejunal and ileal loops; the separately defined duodenal class is outside the requested targets. Follow whole outer organ contours, including enclosed luminal contents, and anatomical continuity in axial, coronal and sagittal views. Review the colonic flexures, pelvic course and adjacent loops in 3D. Measurements are descriptive; no diagnosis or distention category is requested.

## Workspace

Open `/home/user/input/start.mrb`. The supplied CT, empty segmentation template, empty labels and mapping are in `/home/user/input/`; preserve those inputs. Work offline using built-in modules or local scripts. This environment provides the Linux edition of **3D Slicer 5.12.4**, launched with `/opt/slicer/Slicer`, and system Python with NumPy, SciPy and NiBabel. Slicer also has its own Python console and supports `--python-script`. You have **4 CPUs, 16 GiB RAM**, and 150 minutes. Place intermediates under `/home/user/work/`.

The study identifier used in report fields is the string `MEDSEG-QC-045`. Use this exact mapping for both segment IDs and segment names:

| Integer label | Segment ID and name |
|---|---|
| 0 | background (not a segment) |
| 1 | stomach |
| 2 | small_bowel |
| 3 | colon |

Encode final compartments as disjoint original-grid labels. At an overlap, small_bowel takes precedence over stomach, and colon takes precedence over both. All three final compartments must be nonempty. Do not smooth or resample the exported masks away from the original CT grid.

## Deliverables

Save exactly these **six nonempty ordinary files directly under `/home/user/output/`**, with no extra entries. Outputs may not contain symbolic links; copy in every needed file. Export and reopen the native scene and standalone segmentation to ensure that they remain editable and self-contained.

1. **`scene.mrb`** — a self-contained editable Slicer scene with an untransformed scalar volume named `CT`, unchanged from the input CT, the unchanged empty `InitialSegmentation`, and `FinalSegmentation`. Both segmentation nodes must be untransformed and contain exactly the three segment IDs and names above. Final masks must match the NIfTI labels. Display settings, colors and layout are your choice.
2. **`final.seg.nrrd`** — editable Slicer segmentation with the same three nonempty, disjoint original-grid masks as the final NIfTI, using the exact IDs and names above. Cropped storage and separate layers are allowed if they preserve these masks and their original-grid geometry.
3. **`final_labels.nii.gz`** — integer-valued 3D NIfTI labels, with only values 0, 1, 2 and 3. Preserve the CT voxel order, shape and IJK-to-RAS affine within 0.0001, with mm spatial units and a valid sform. If a qform is defined, it must agree with the CT affine. Any numeric storage type representing these integer values is permitted.
4. **`measurements.csv`** — UTF-8 comma-delimited CSV with this exact header and one row for each label 1, 2, 3 in that order:

   `label,segment_id,voxel_count,volume_ml,mean_hu,span_s_mm,centroid_r_mm,centroid_a_mm,centroid_s_mm`

   `label` and `voxel_count` are integers; `segment_id` is the mapped name. Volume is voxel count times the absolute determinant of the CT affine's spatial 3×3 block divided by 1000, in mL. Mean HU uses the original CT samples in the compartment. Span is maximum minus minimum physical S coordinate of all foreground voxel centers, in mm. Centroids are the arithmetic means of those voxel-center RAS positions, in mm. An empty class has count and volume zero and the remaining numeric cells blank.
5. **`qc_report.json`** — a UTF-8 JSON object with exactly `task_id`, `components_26`, `pair_gaps_mm`, and `gas_burden`:
   - `task_id`: `"MEDSEG-QC-045"`.
   - `components_26`: an object with exactly `stomach`, `small_bowel`, `colon`, each mapping to its integer 26-connected component count.
   - `pair_gaps_mm`: an object with exactly `colon__small_bowel` and `colon__stomach`. Each value is the minimum Euclidean distance in RAS mm between the two compartments' boundary voxel-center samples. A boundary sample is a foreground voxel center with at least one of its six face-neighbors outside its own class; the exterior of the image is outside the class. An empty member gives `null`.
   - `gas_burden`: an object with exactly `stomach`, `small_bowel`, `colon`. Each maps to an object with exactly `gas_voxel_count`, `gas_volume_ml`, `gas_fraction_pct`, `mean_gas_hu`. For every compartment, select original CT samples inside its final label with **-1024 ≤ HU ≤ -300**, inclusive. `gas_voxel_count` is the integer selected count; `gas_volume_ml` is count times absolute spatial affine determinant / 1000; `gas_fraction_pct` is 100 times selected count / whole compartment count; `mean_gas_hu` is the arithmetic mean of selected samples. No gas gives count and volume zero, fraction zero for a nonempty organ, and `null` mean. An empty organ gives `null` fraction and mean. This threshold defines reproducible image quantification, not a diagnosis.
6. **`provenance.json`** — a UTF-8 JSON object with exactly `task_id` (`"MEDSEG-QC-045"`), `software` (`"3D Slicer"`), `software_version` (`"5.12.4"`), `ct_sha256` (the lowercase SHA-256 of `/home/user/input/ct.nii.gz` as supplied), and `method` (a nonempty string describing your actual approach).

Use exact IDs and integer counts. Report consistency tolerances are 0.001 mL for volumes, 0.01 HU for means, 0.1 mm for spatial quantities and 0.01 percentage point for gas fractions. Numeric precision and fixed-point or scientific notation are unrestricted within those tolerances. CSV may use LF or CRLF, standard quoting, and an optional UTF-8 BOM. JSON may use an optional UTF-8 BOM and arbitrary key order/whitespace, but no extra or duplicate keys, numeric strings, NaN or infinity. Undefined JSON values must be `null`.
