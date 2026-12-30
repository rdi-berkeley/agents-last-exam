# Endolysosomal compartment census

Prepare a three-dimensional census of endosome, lysosome and small transport vesicle
instances in the supplied COS-7 cell FIB-SEM crop. The lab needs the volume contributed
by each class and a distinction between complete observations and objects cut by a
crop face. Inspect the native grayscale in three planes in 3D Slicer, following
membrane-bounded observations across slices and using three-dimensional shape and
internal texture to decide class and extent. Preserve separate identities where
distinct membranes bound separate bodies. Retain visible portions at crop faces.

Create editable instance segments, an instance labelmap, and recalculated class and
instance tables. Review type assignments and close cross-class neighborhoods. Ensure
the scene, segmentation and labelmap reopen and agree.

## Workspace and tools

- Inputs: `/home/user/workspace/input/em_crop.nrrd` and
  `/home/user/workspace/input/starter_scene.mrb`. Do not modify these originals.
- This environment uses **Linux 3D Slicer**, rather than the Windows installation of
  the originating lab. Run `Slicer` (or `/opt/slicer/Slicer`); its Python console has
  NumPy, SciPy, VTK and SimpleITK. System Python has NumPy, SciPy and nibabel.
- The starter contains the original image and blank template. The optional exporter
  `/home/user/workspace/helper/CensusSlicer.py` accepts your own native-grid ZYX
  integer array using `export_from_array(workspace, labels, methods)`. Import it in
  Slicer's Python console after adding `/home/user/workspace/helper` to `sys.path`.
  It calculates the tables and writes the seven files; it does not find or classify
  objects. You may use other methods that produce the specified deliverables.
- Resources: **4 CPUs, 16 GiB RAM, 90 minutes**. Network access is disabled; the
  required software and inputs are installed locally.
- Use `/home/user/workspace/work` for all scratch files and intermediate results.

## Deliverables

Submit exactly these seven nonempty regular files under
`/home/user/workspace/output`:

1. `scene.mrb`: portable, editable Slicer scene bundle.
2. `final.seg.nrrd`: editable binary instance segmentation.
3. `final_labels.nii.gz`: native-grid integer instance labelmap.
4. `measurements.csv`: class aggregates.
5. `instance_census.csv`: per-instance measurements.
6. `qc_report.json`: derived census and closest cross-class pair.
7. `provenance.json`: input identity, runtime and method descriptions.

No additional entries or directories belong in output. Outputs must not contain
symbolic links or hard links; every needed file must be copied in. Embed all scene
dependencies. An entirely empty target is not a census. An unobserved class is legal:
use no labels in that class and report zero counts and volumes as specified below.

## Geometry and instance identity

Use the unchanged **400 × 400 × 400** crop. Local IJK means XYZ; NumPy arrays use ZYX.
Grayscale is the original stored **uint8**. Voxel spacing is 2 nm on each axis; the
first voxel center is at the local RAS millimeter origin. The native affine is
`diag(0.000002, 0.000002, 0.000002, 1)`. Absolute affine tolerance is `2e-10` mm.
No resampling or physical translation is allowed.

Class IDs and exact names are `1: Endosome`, `2: Lysosome`, `3: Vesicle`.
Background is 0. Each instance uses `1000 * class_id + ordinal`, where the unique
within-class ordinal is an integer from 1 through 999. Ordinals are arbitrary and
do not encode any external identity. Use one code for all visible pieces of the
same instance and distinct codes for separate bodies. Keep instances disjoint.

`final_labels.nii.gz` must be little-endian NIfTI-1 uint16, with millimeter spatial
units, positive qform and sform codes, and the native affine in both forms. Scaling
must be identity; disabled scaling is also permitted. Physical offset is zero.

`final.seg.nrrd` must contain exactly one nonempty editable binary segment per
instance, named `Class_ordinal` with a three-digit zero-padded ordinal (for example
`Endosome_003`, `Lysosome_014`, `Vesicle_009`). Preserve native orientation and
spacing. Cropped storage extents and integer extent shifts are allowed if positive
support maps voxel-for-voxel to the labelmap and never outside the crop. All
representations must agree by label code or corresponding segment name.

## Scene

Embed these nodes in `scene.mrb`:

- `Cell FIB-SEM`: the original uint8 grayscale.
- `StartingTemplate`: the unchanged blank segmentation, containing only the empty
  segment named `Empty`.
- `EndolysosomalInstances`: the final editable segments.
- `Measurements` and `InstanceCensus`: tables with the exact header strings and
  string cells of their CSV counterparts, not re-rounded numeric conversions.

The source volume and both segmentation nodes must have attributes
`TaskID=VEM-SEG-027`, `TaskRevision=v4`, `BenchmarkCase=crop234`. They must have no
parent transforms. Scene appearance, colors and camera settings are unrestricted.

## CSV contract

Both files use UTF-8 without BOM, comma separators, a header, standard CSV quoting,
and LF or CRLF line endings. No extra columns or rows. Integral values are decimal
integers without grouping separators. Numeric values may use fixed-point or
scientific notation with a decimal point and sufficient precision. Nonfinite
values are invalid. Categorical values are case-sensitive.

`measurements.csv` header, in order:

```text
class_id,class_name,voxel_count,volume_um3,volume_ml,mean_stored_intensity,complete_instances,censored_instances
```

Write exactly three rows in class-ID order. For each class, aggregate its positive
voxels. `voxel_count` is the integer count; `volume_um3 = voxel_count * 0.002^3`;
`volume_ml = voxel_count * abs(det(affine[0:3,0:3])) / 1000`. Mean intensity is the
mean of the original stored uint8 intensities over those voxels, blank only for an
empty class. Instance counts are nonnegative integers. Empty classes have zero
counts and volumes. Any contact with a crop face makes an instance censored;
otherwise it is complete.

`instance_census.csv` header, in order:

```text
label_value,segment_name,class_id,class_name,voxel_count,volume_um3,centroid_x_nm,centroid_y_nm,centroid_z_nm,components_26,boundary_faces,status
```

Write one row per nonempty code, sorted numerically by `label_value`. Names and
classes follow the coding rule. Counts and physical volume use the same definitions
as the class table. Centroids are means of occupied native voxel-center XYZ
positions in nm (index times 2). `components_26` is the integer number of
26-connected observed components. List touched crop faces in the order
`X-`, `X+`, `Y-`, `Y+`, `Z-`, `Z+`, separated by `|` with no spaces; use a blank
cell when no face is touched. `status` is `complete` for no face and `censored`
otherwise.

Absolute numeric tolerances: `5.1e-13` µm³, `5e-24` mL, `5.1e-7` stored intensity
units, and `5.1e-7` nm for centroids. Integral and categorical fields are exact.

## JSON contract

Both JSON files use UTF-8 without BOM and an object root. Use exactly the listed
keys, including nested keys, with no duplicates. Key order and whitespace are
unrestricted. Numeric fields are JSON numbers, not strings; counts/IDs are integers,
not booleans. Strings are case-sensitive. No nonfinite numbers.

`qc_report.json` keys:

- `schema_version`: integer `1`.
- `task_id`, `revision`, `dataset`, `crop`: strings `VEM-SEG-027`, `v4`,
  `jrc_cos7-1a`, `crop234`, respectively.
- `shape_xyz`: integer array `[400,400,400]`.
- `spacing_nm_xyz`: numeric array `[2,2,2]`.
- `class_counts`: exactly three objects in class-ID order, each with integer keys
  `class_id`, `complete`, `censored`, using the candidate-label counts.
- `closest_other_class`: `null` if no two different-class instances are within
  40 nm. Otherwise an object with integer `label_a`, integer `label_b` (ascending
  code order), and numeric `distance_nm`, rounded to six decimal places. Select
  the globally closest cross-class pair at or below 40 nm. Distance is minimum
  Euclidean center-to-center distance between their boundary voxels. A boundary
  voxel is missing at least one same-instance 6-neighbor; outside the crop counts
  as absent. Break exact ties by the lexicographically smallest ascending code pair.

`provenance.json` keys:

- `schema_version`, `task_id`, `revision`, `dataset`, `crop`: same identity as QC.
- `software`: an object with string keys `name`, `version`, `revision`, `python`,
  `os`, `architecture`. Use `name: "3D Slicer"`; report the actual installed Slicer
  application version and repository revision, Python version, `os: "Linux"` and
  `architecture: "x86_64"`. Do not report the originating lab's Windows runtime.
- `input_sha256`: an object mapping `em_crop.nrrd` and `starter_scene.mrb` to their
  original file SHA256 hex strings.
- `methods`: a nonempty array of nonempty strings describing concrete actions used
  to create and inspect the deliverables; free wording, no prescribed method.
- `resampling`: string `none`.
- `coordinate_convention`: exact string
  `local RAS mm; source XYZ axes; first voxel center at origin`.
