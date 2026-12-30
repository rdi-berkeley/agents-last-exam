# Hepatobiliary CT anatomy map

Prepare an editable hepatobiliary anatomy map for a CT segmentation reproducibility study, task ID `MEDSEG-QC-043`. Delineate the gallbladder from fundus through body and visible neck using its outer contour, including enclosed contents. Delineate the whole liver outline and the duodenal outer contour, including lumen, from the pyloric transition to the duodenojejunal transition. Follow each structure through all three planes, separate adjacent bowel and liver bed, and inspect the neck and adjacent duodenal course in 3D. Compute quantitative and spatial QC. These are descriptive research measurements, not disease or surgical-risk classifications.

Open `/home/user/input/start.mrb` in 3D Slicer. Original CT, empty annotation templates and the input manifest are in `/home/user/input/`. Preserve these read-only inputs. Construct an editable annotation, export the six files below and reopen the native deliverables. Work offline with installed modules or local scripts; intermediate files belong in `/home/user/work/`, not the delivery folder.

## Environment

The environment provides the Linux edition of **3D Slicer 5.12.4**, with bundled Python, instead of the Windows edition. Start it with `Slicer`; its executable is `/opt/slicer/Slicer`. Slicer supports `--python-script` for local automation. System Python also provides NumPy, SciPy, nibabel and pynrrd. No runtime downloads are available. You have **2 CPU cores, 8 GiB RAM and 120 minutes**; no GPU is required.

## Delivery

Save exactly six nonempty ordinary files directly under `/home/user/output/`, with these names. No extra files or subdirectories. Outputs may not contain symbolic links; every needed file must be copied in. Both native deliverables must open in Slicer without dependencies outside the files delivered.

Label mapping (segment IDs and segment names are identical, case-sensitive): `0` background, `1` **liver**, `2` **duodenum**, `3` **gallbladder**. All three target masks must be nonempty and mutually exclusive. At organ interfaces use duodenum over liver and gallbladder over either, without adding an overlap margin. Preserve the original CT grid.

1. **`scene.mrb`** — self-contained editable Slicer scene with the untransformed scalar volume named `CT`, unchanged empty `InitialSegmentation`, and completed `FinalSegmentation`. Both segmentation nodes contain exactly the three mapped segment IDs/names. CT samples and physical geometry must be unchanged; final masks match the exported NIfTI. Display settings and colors are your choice.
2. **`final.seg.nrrd`** — editable Slicer segmentation containing exactly those IDs/names and the same nonempty, disjoint original-grid masks as the final NIfTI. Lossless native cropping or layer organization is allowed.
3. **`final_labels.nii.gz`** — integer-valued 3D labels with the mapping above. Preserve CT voxel order, shape, and IJK-to-RAS affine within `0.0001`, millimeter units and valid sform. A defined qform must agree. Integer-valued floating-point storage is allowed.
4. **`measurements.csv`** — UTF-8 comma-separated CSV with exactly this header and one row per label, ordered 1, 2, 3:

   `label,segment_id,voxel_count,volume_ml,mean_hu,span_s_mm,centroid_r_mm,centroid_a_mm,centroid_s_mm`

   `label` and `voxel_count` are nonnegative integers (labels 1–3); `segment_id` is the mapped string. `volume_ml` is voxel count times the absolute determinant of the CT affine's spatial 3×3 matrix divided by 1000. `mean_hu` uses original CT samples inside the mask. `span_s_mm` is the maximum minus minimum physical S coordinate of foreground voxel centers. The three centroid fields are the arithmetic mean of all foreground voxel-center RAS positions in mm, not the bounding-box center. For an empty class, count and volume are zero and all other numeric cells are blank. All classes must nevertheless be nonempty for completed work.
5. **`qc_report.json`** — UTF-8 JSON object with exactly these four keys:
   - `task_id`: string `MEDSEG-QC-043`.
   - `components_26`: object with exactly `liver`, `duodenum`, `gallbladder`, each a nonnegative integer 26-connected component count.
   - `pair_gaps_mm`: object with exactly `gallbladder__liver` and `gallbladder__duodenum`. Each value is the minimum Euclidean distance between the two organs' boundary voxel-center samples in physical RAS mm, or `null` if either organ is empty.
   - `near_surface_pct`: object with those same two ordered pair keys. Each value is the percentage (0–100) of the first organ's boundary samples whose nearest second-organ boundary sample is within `3.0 mm`, inclusive, or `null` if either organ is empty.

   A boundary sample is a foreground voxel center with at least one of its six face-neighbors outside its own class; neighbors beyond the image are outside. Use that definition for both distance quantities.
6. **`provenance.json`** — UTF-8 JSON object with exactly `task_id` (`MEDSEG-QC-043`), `software` (`3D Slicer`), `software_version` (`5.12.4`), `ct_sha256` (SHA-256 of `/home/user/input/ct.nii.gz` as supplied), and `method` (a nonempty string describing your approach). All five values are strings.

Report consistency tolerances: exact IDs and integer counts; `0.001 mL` for volume, `0.01 HU` for mean, `0.1 mm` for spatial quantities, and `0.01` percentage point for `near_surface_pct`. Fixed-point or scientific notation and any sufficient decimal precision are allowed. JSON numbers must be numbers, not strings or booleans. No NaN, infinity, duplicate JSON keys or extra fields. JSON key order/indentation, UTF-8 BOM, CSV standard quoting, and LF or CRLF line endings are unrestricted. Undefined JSON quantities are `null`, not omitted keys.
