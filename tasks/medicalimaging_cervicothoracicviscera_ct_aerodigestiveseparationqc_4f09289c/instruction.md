# Cervicothoracic annotation and spatial QC

Prepare an editable cervicothoracic annotation map for a CT contouring reproducibility study,
case s0407. Open `/home/user/input/start.mrb`, review the targets in three planes, construct
the annotation on the unchanged native CT grid, calculate quantitative and spatial QC,
export the six files below, and reopen the native deliverables. This is a research annotation
exercise, not clinical decision support.

## Case scope

S is the superior coordinate of an axial voxel center in the supplied CT's patient RAS
frame, in mm. All terminal slices stated here are included.

1. **thyroid_gland:** Trace the outer gland contour of both lobes and their isthmus where
   visible, within S = 317.5 to 356.5 mm. Follow gland tissue across adjacent slices; exclude
   neighboring vessels, muscles and airway.
2. **trachea:** Use this existing ID for the air-containing airway lumen from S = 340.0 mm
   inferiorly through the carina and into the proximal left and right main bronchi. Follow
   the inner air-to-wall interface, including the luminal partial-volume edge supported by
   the CT, but exclude wall and cartilage. At the superior cutoff, the annotated course
   tapers into the tracheal air column. Continue through the bifurcation. Follow both main
   bronchial lumens over S = 223.0 down to 205.0 mm. At S = 203.5 mm, include the remaining
   patient-left main bronchial lumen only. The last patient-right slice is S = 205.0 mm.
   Stop at these inclusive case cutoffs; exclude further distal airway branches.
3. **esophagus:** Trace the outer visible esophageal contour along the posterior course,
   including the wall and any enclosed lumen, over S = 94.0 to 338.5 mm. Follow collapsed
   as well as air-containing portions across adjacent slices. Exclude adjacent vessels,
   airway and stomach beyond the lower limit.

All three target masks must be nonempty and mutually disjoint. Inspect their contours and
extents, including the thyroid isthmus, airway bifurcation and posterior esophageal course.
For any gap involving trachea, the airway boundary is the **lumen-mask boundary**.

| Label value | Segment ID and segment name |
|---|---|
| 0 | background (not a segment) |
| 1 | thyroid_gland |
| 2 | trachea |
| 3 | esophagus |

## Deliverables

Save exactly these six nonempty ordinary files directly in `/home/user/output/`. No extra
files or subdirectories belong there. Outputs may not contain symbolic links; copy in every
needed file. The native scene must embed its data rather than depend on external paths.

1. **scene.mrb:** Self-contained editable 3D Slicer scene containing an untransformed scalar
   volume named `CT`, the unchanged empty `InitialSegmentation`, and `FinalSegmentation`.
   Each segmentation must contain exactly the three IDs and names in the table. The final
   segmentation must have the same original-grid masks as the final NIfTI.
2. **final.seg.nrrd:** Standalone editable Slicer segmentation with exactly those IDs/names
   and the same original-grid masks as the final NIfTI. Cropped storage extents are fine
   if they preserve the CT voxel lattice and complete masks. Display settings are your choice.
3. **final_labels.nii.gz:** Integer-valued 3D NIfTI labels with values 0–3 as mapped above.
   Preserve CT voxel order, shape and IJK-to-RAS affine within 0.0001, with mm spatial units
   and a valid sform. If a qform is defined, it must agree. Do not resample the CT.
4. **measurements.csv:** UTF-8, comma-separated CSV with exactly this header and three rows
   in numeric label order:

   `label,segment_id,voxel_count,volume_ml,mean_hu,span_s_mm,centroid_r_mm,centroid_a_mm,centroid_s_mm`

   `label` and `voxel_count` are base-10 integer literals, without a fractional part or
   exponent; `segment_id` uses the table. `volume_ml` is count
   times the absolute determinant of the CT affine's 3×3 linear part, divided by 1000.
   `mean_hu` uses original CT samples inside the mask. `span_s_mm` is maximum minus minimum
   physical S coordinate of foreground voxel centers, not the thickness of the occupied
   slice slab. Centroids are arithmetic means of all foreground voxel-center RAS positions.
   For an empty class, count and volume are zero and all other numeric cells are blank.
5. **qc_report.json:** UTF-8 JSON object with exactly `task_id`, `components_26`, and
   `pair_gaps_mm`. Use the research identifier `MEDSEG-QC-034` for `task_id`.
   `components_26` maps each of the three segment IDs to its integer 26-connected component
   count. `pair_gaps_mm` has exactly `thyroid_gland__trachea` and `esophagus__trachea`.
   Each value is the minimum Euclidean distance in RAS mm between the two classes' boundary
   samples. A boundary sample is a foreground voxel center with at least one of its six
   face-neighbors outside its own class (the outside of the image is background). If either
   member is empty, the gap is `null`.
6. **provenance.json:** UTF-8 JSON object with exactly `task_id`, `software`,
   `software_version`, `ct_sha256`, and `method`. Their values are, respectively,
   `MEDSEG-QC-034`, `3D Slicer`, `5.12.4`, the SHA-256 hash of the original supplied
   `/home/user/input/ct.nii.gz` file, and a nonempty description of your approach. All five
   values are strings.

Reports must agree with the delivered masks: exact IDs and integer counts, with tolerances
of 0.001 mL for volumes, 0.01 HU for attenuation, and 0.1 mm for spatial values. Decimal or
scientific notation is acceptable for these measured quantities; retain enough precision.
JSON component counts are integer numbers, not booleans, strings or floating-point encodings.
JSON numbers must be finite;
use `null` for undefined values, never NaN or infinity. Do not repeat JSON keys or add fields.
JSON key order and indentation, CSV quoting, LF/CRLF endings and an optional UTF-8 BOM are free.

## Environment

The workstation runs the Linux build of 3D Slicer 5.12.4 (same native deliverable formats as
the Windows application). Start it with `Slicer`; its bundled Python is available with
`/opt/slicer/bin/PythonSlicer`. System `python3` includes NumPy, SciPy, nibabel, pynrrd and
Matplotlib. For batch operation without a desktop, `xvfb-run -a Slicer --no-main-window`
provides a display. Built-in modules and local scripts are available; internet access is disabled.
There are 4 CPUs and 12 GiB RAM, no GPU, and two hours for this exercise.

Inputs under `/home/user/input/` are read-only. Use `/home/user/work/` for intermediate files.
The input manifest documents geometry and label mapping; `initial.seg.nrrd` and
`initial_labels.nii.gz` are empty templates. Leave the original CT and templates unchanged.
