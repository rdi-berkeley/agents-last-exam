# Longitudinal white-matter lesion research record

Prepare an editable research record of FLAIR-visible white-matter lesion
correspondence for MSLesSeg v1 case P7. Baseline is visit **T1** and follow-up is
visit **T2**; these visit names are distinct from the T1-weighted and T2-weighted
contrast names available at each visit. Delineate focal white-matter lesions in
each visit using FLAIR anatomy and the companion contrasts. The result describes
research geometry on the published MNI152 grid, not a clinical determination of
biological progression.

## Environment and inputs

The workspace is `/home/user/workspace`. Open
`/home/user/workspace/input/start.mrb` in **3D Slicer**. The empty starter contains
six source volumes and three segment slots. `input/manifest.json` identifies the
case, source files, names, hashes and spatial grid. Preserve the supplied inputs.
Use `work/` for intermediates and put final files directly in `output/`.

This environment provides Linux 3D Slicer 5.12.4 in place of the Windows edition,
with the same native MRB, segmentation and NIfTI workflow. Launch `Slicer` from a
terminal; Slicer Python, VTK, NumPy and SciPy are available. System `python3` also
has NumPy, SciPy, nibabel and pynrrd. Local scripting is permitted. There are
**2 CPU cores and 8 GiB RAM**, with no network access. All necessary inputs and
software are already installed; no external model, extension or download is needed.

The final native artifacts must reopen, remain editable, and agree with the reports.
No added spatial transform, resampling or intensity remapping of the required
source volumes is allowed. Display window changes are allowed.

## Visit masks and identifiers

Retain only **26-connected components of at least 15.0 mm³ in each individual
visit mask**, before forming their disjoint union. Use these integer labels:

| Code | Segment ID and name | Membership |
|---|---|---|
| 0 | background | Neither visit |
| 1 | BaselineOnlyVoxel | Baseline only |
| 2 | SharedVoxel | Both visits |
| 3 | FollowupOnlyVoxel | Follow-up only |

All three foreground classes must be present. Reconstruct baseline with codes
1 or 2 and follow-up with codes 2 or 3. Report every component actually delivered.
For each reconstructed visit, number 26-connected components in decreasing voxel
count, breaking ties by the lexicographically first occupied IJK triplet (I,
then J, then K). Baseline IDs are A001, A002, …; follow-up IDs are B001, B002, … .
Use at least three decimal digits, consistently across files. Let
`d = abs(det(affine[0:3,0:3]))` in mm³ per voxel. Coordinates and centroids are
voxel-center **RAS millimetres** on the supplied grid.

## Correspondence

For a baseline component A and follow-up component B, let `n` be their
intersection voxel count. Link them exactly when both `n*d >= 5.0 mm³` and
`n/min(size(A),size(B)) >= 0.25`. Each component is a separate vertex of the
bipartite graph. Each connected graph component, including isolated vertices,
is one group. Sort groups by their lexicographically first component ID and
number them G001, G002, … with at least three digits.

Group types are `OneToOne` (one baseline, one follow-up), `Split` (one baseline,
multiple follow-up), `Merge` (multiple baseline, one follow-up), `Complex`
(multiple in both), `BaselineUnmatched` (isolated baseline), and
`FollowupUnmatched` (isolated follow-up). These describe annotated observations,
not activity or biological progression.

## Seven final files

Save **exactly seven nonempty ordinary files** directly in
`/home/user/workspace/output/`, with the names below. No extra entries or
subdirectories are allowed. Outputs may not contain symbolic links or other
linked entries; every needed file must be copied in, including embedded scene
dependencies. Do not deliver a virtual environment. Text files use UTF-8
(an optional BOM is accepted); CSV uses comma separation with standard quoting
and LF or CRLF. Numeric text may use fixed-point or scientific notation with a
decimal point and no thousands separators. All numeric values must be finite;
integer counts must be decimal integers. No duplicate rows, JSON keys or extra
fields are allowed. JSON objects have the key order specified below; indentation
is unrestricted. Empty cells are permitted only where explicitly specified.

1. **`scene.mrb`** — self-contained editable Slicer scene. Include six
   untransformed scalar volumes named `BaselineFLAIR`, `BaselineT1`, `BaselineT2`,
   `FollowupFLAIR`, `FollowupT1`, `FollowupT2`. Their stored samples must be
   unchanged and spatial matrices must agree with the input to 0.0001 mm per
   element. Keep `InitialSegmentation` empty with the three required segment IDs
   and names. Include editable `FinalSegmentation` with those same IDs and names,
   representing the delivered union exactly. Volumes and segmentations must have
   no parent transform. Embed all storage dependencies. Include vtkMRMLTableNode
   objects `Measurements` and `Correspondence` with the exact columns, ordering,
   rows and values of their CSVs (equivalent numeric formatting is acceptable).
   Segment storage order and display styling are unrestricted.
2. **`final.seg.nrrd`** — standalone editable Slicer segmentation, with the three
   required IDs and names and disjoint binary masks, without an added transform.
   A cropped extent may use an integer offset in the original sampling lattice.
   Exported on the input grid, it must equal the NIfTI by class and voxel.
3. **`final_labels.nii.gz`** — three-dimensional integer NIfTI with unchanged
   dimensions, voxel order and physical grid; codes 0 through 3 and mm spatial
   units. The coded sform must agree with the input physical matrix within 0.0001
   per element. The qform may be uncoded; if coded, it must agree to the same
   tolerance. Do not encode labels using intensity scaling.
4. **`measurements.csv`** — header exactly:

   ```text
   visit,component_id,voxel_count,volume_ml,mean_flair,mean_t1,mean_t2,centroid_r_mm,centroid_a_mm,centroid_s_mm
   ```

   One row per component, `Baseline` rows first, then `Followup`, in their
   component ordinal order. IDs are strings. `voxel_count` is an integer;
   `volume_ml = voxel_count*d/1000`. MRI means are arithmetic means of stored
   samples from the corresponding visit and contrast, in the source arbitrary
   units. Centroids are arithmetic means of occupied voxel-center RAS
   coordinates. Tolerances: volume 0.00001 mL; each MRI mean
   `max(0.001, abs(expected)*0.000001)`; centroid 0.03 mm. An empty visit has no
   component rows.
5. **`qc_report.json`** — one object with these keys in order:
   `task_id`, `case_id`, `baseline_visit`, `followup_visit`, `baseline_components`,
   `followup_components`, `linked_edges`, `group_counts`, `baseline_volume_ml`,
   `followup_volume_ml`, `delta_volume_ml`, `shared_volume_ml`.
   The first four values are strings `MEDSEG-QC-050`, `P7`, `T1`, `T2`.
   Component/edge counts are nonnegative JSON integers. `group_counts` is an
   object with nonnegative integer counts, in this order: `OneToOne`, `Split`,
   `Merge`, `Complex`, `BaselineUnmatched`, `FollowupUnmatched`; include zeros.
   Volume fields are JSON numbers in mL, with tolerance 0.00001: sum component
   volumes by visit, follow-up minus baseline for delta, and only code 2 for
   shared volume. Empty physical volumes are zero.
6. **`provenance.json`** — one object with ordered keys `task_id`, `case_id`,
   `dataset_release`, `software`, `software_version`, `input_sha256`,
   `spatial_transform`, `method`. Values are strings `MEDSEG-QC-050`, `P7`,
   `MSLesSeg v1`, `3D Slicer`, `5.12.4`, then an object of actual SHA-256 hashes,
   then `identity_in_published_mni_grid`, then a truthful description of your
   method (at least eight trimmed characters). Hash the supplied compressed
   files in `input/`; use hexadecimal strings (either letter case) with these keys in order:
   `baseline_flair.nii.gz`, `baseline_t1.nii.gz`, `baseline_t2.nii.gz`,
   `followup_flair.nii.gz`, `followup_t1.nii.gz`, `followup_t2.nii.gz`.
7. **`lesion_correspondence.csv`** — header exactly:

   ```text
   group_id,group_type,baseline_component_id,followup_component_id,overlap_voxel_count,overlap_fraction_smaller,dice
   ```

   Write groups in group order. For a linked group, write every qualifying edge
   sorted lexicographically by baseline then follow-up ID. `overlap_voxel_count`
   is integer `n`; ratios are `n/min(size(A),size(B))` and
   `2*n/(size(A)+size(B))`, each with tolerance 0.000001. For an isolated vertex,
   write one row with its ID, blank opposite endpoint, count `0`, and empty ratio
   cells. An entirely empty union has only the header (but is not a completed
   lesion delineation).
