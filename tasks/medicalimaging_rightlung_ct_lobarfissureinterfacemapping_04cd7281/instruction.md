# Right-lung CT lobar partition and interface mapping

Build a reproducible right-lung partition for CT dataset quality review, case s0481.
Reconstruct the complete imaged upper, middle and lower lobes. Follow the pleural
and diaphragmatic contours, including tissue, intralobar vessels, small airway
contents and focal density changes within each compartment. Exclude external
pleural space, extrapulmonary hilar tissue, main central airways and the left lung.
The horizontal and oblique surfaces are geometric interfaces of your completed
lobe labels for comparing boundaries across repeated annotations.

The offline workspace is `/home/user/workspace`. Use the installed **3D Slicer
5.12.4 for Linux**, rather than the source package's Windows environment. The
machine has **4 CPUs and 16 GiB RAM**, no GPU and no network. Launch `Slicer` for
the GUI; Python scripting inside Slicer is also available. System Python includes
NumPy, SciPy and nibabel. Inputs are in `/home/user/workspace/input`; leave them
intact. Use `/home/user/workspace/work` for intermediates and
`/home/user/workspace/output` for final deliverables.

Open `input/start.mrb`, confirm `input/manifest.json`, inspect all three slice
planes with a lung window, and create the final segmentation on the original CT.
Check both fissural courses in adjacent planes and the three-label junction in 3D.
Save and reopen the MRB, NRRD and NIfTI to confirm their geometry and equivalence.

## Original-grid labels

Use these exact segment IDs and names, in this order:

1. `lung_upper_lobe_right` — code 1
2. `lung_middle_lobe_right` — code 2
3. `lung_lower_lobe_right` — code 3

Code 0 is background. Lobe masks must be disjoint. Preserve the CT voxel order,
IJK lattice and RAS patient affine. Every spatial calculation uses physical
millimetres. The manifest supplies geometry and source hashes.

## Interface construction

Test each positive I, J and K face of each native voxel once against its adjacent
in-volume voxel. The horizontal interface contains shared faces with unordered
label pair {1,2}; the oblique contains {1,3} or {2,3}. Omit background faces,
volume-border faces, diagonal neighbors and invented bridges across gaps.

For lower cell index n and tested axis a, the face center is n + 0.5 e_a. Its four
corners are the other two axes' ±0.5 translations from this center. Map every
corner through the full CT affine to RAS mm. Retain one quadrilateral polygon
per face and the stair-stepped source geometry. Face order, winding and coincident
vertex reuse are free; the four corners of each quad must be in cyclic order.
For transverse axes b,c and affine linear part M, physical face area is
norm(cross(M[:,b], M[:,c])). The interface centroid is the face-area-weighted
mean of RAS face centers.

## Six deliverables

Save **exactly six nonempty ordinary files directly in
`/home/user/workspace/output`**. No extra files, directories, symbolic links or
other special entries are allowed. Every needed file must be copied in; all
native-scene dependencies must be embedded, not linked externally.

1. **`scene.mrb`** — editable Slicer scene bundle. Embed the original untransformed
   scalar node `CT`, unchanged empty `InitialSegmentation`, and `FinalSegmentation`
   with the three exact IDs/names/order above. Include a `vtkMRMLTableNode` named
   `Measurements`, containing the CSV columns and three rows with the same values.
   Include two `vtkMRMLModelNode` nodes named `RightHorizontalFissureInterface`
   and `RightObliqueFissureInterface`. They store only the required quadrilateral
   polygons in RAS mm, with identity parent geometry. Include the named zero-cell
   model even when its face set is empty. Corner tolerance is 0.05 mm Euclidean
   per point.
2. **`final.seg.nrrd`** — editable Slicer segmentation, with the same three IDs,
   names, order and nonoverlapping masks as the scene. Preserve the sampling grid
   and affine correspondence; an integer voxel offset is allowed for a cropped
   extent. Each segment exported on the CT lattice must agree exactly with NIfTI.
3. **`final_labels.nii.gz`** — single 3D integer NIfTI label map, mm units,
   original CT shape and IJK-to-RAS matrix, allowed values {0,1,2,3}. Its sform
   must be coded and match the CT affine within 0.0001 per matrix element. A coded
   qform must also match; an uncoded qform is allowed.
4. **`measurements.csv`** — UTF-8 comma-separated CSV with this exact header and
   one row per label, ordered 1,2,3:

   `label,segment_id,voxel_count,volume_ml,mean_hu,span_s_mm,centroid_r_mm,centroid_a_mm,centroid_s_mm`

   `label` and `voxel_count` are exact integers. `segment_id` is the corresponding
   ID. Volume = count × abs(det(affine[:3,:3])) / 1000 mL. Mean HU uses physical
   source CT values after stored scaling. Span is max minus min S coordinate of
   voxel centers in mm. Centroid is the arithmetic mean of foreground voxel
   centers, in RAS mm. An empty class has count 0, volume 0 and empty cells for
   mean, span and centroid. Volume tolerance is 0.001 mL; all other numeric
   tolerances are 0.05 in their stated units, also for the scene table.
5. **`qc_report.json`** — UTF-8 JSON object with exactly these ordered keys:
   `task_id`, `case_id`, `label_components_26`, `lobar_voxel_fractions`, `interfaces`.
   IDs are `MEDSEG-QC-047` and `s0481`. Components and fractions are objects keyed
   by the three exact segment IDs in label order. Count 26-connected components,
   zero for an empty class. Fractions divide each count by the combined foreground
   count; all three are JSON null if that count is zero.

   `interfaces` is an object ordered `horizontal`, `oblique`. Each value has
   exactly these ordered keys: `face_count`, `face_counts_ijk`, `area_mm2`,
   `areas_ijk_mm2`, `centroid_ras_mm`. Counts are exact nonnegative integers.
   Orientation objects have ordered keys `I`, `J`, `K`. Areas are mm²; centroid
   is a three-number [R,A,S] array in mm. Empty interfaces have zero counts,
   zero areas and a null centroid. Fraction tolerance is 0.000001; area and
   centroid tolerance is 0.05 in stated units.
6. **`provenance.json`** — UTF-8 JSON object with exactly these ordered keys:
   `task_id`, `case_id`, `dataset_release`, `software`, `software_version`,
   `ct_sha256`, `spatial_transform`, `method`. Values respectively are
   `MEDSEG-QC-047`, `s0481`, `TotalSegmentator small v2.0.1`, `3D Slicer`,
   `5.12.4`, actual SHA-256 of `/home/user/workspace/input/ct.nii.gz`, `identity`,
   and a description of your method (at least eight characters after trimming).

JSON numbers must be finite, not quoted strings; duplicate or extra keys are not
allowed. CSV/JSON may use a UTF-8 BOM, LF or CRLF, arbitrary indentation, and
fixed-point or scientific numeric notation with sufficient precision. Use a dot
decimal separator, no thousands separators. Integer fields retain integer semantics.
