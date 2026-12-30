# Nuclear envelope and pore census

Create an auditable census of nuclear pores on a reconstructed nuclear envelope
patch in CellMap mouse liver acinus FIB-SEM case **jrc_mus-liver-zon-2/crop342**.
The research team needs the position and visibility status of each individual
pore, and the pore density over the eligible envelope patch. The editable masks,
landmarks and measurements must open and support review in 3D Slicer.

Your workspace is `/home/user/workspace`. Read `OUTPUT_CONTRACT.txt` there for
the complete required schemas, coordinate conventions, guard, area calculation,
rounding and interoperability requirements. It is part of this instruction.
`START_HERE.txt` explains an optional deterministic export helper; it only
converts masks you supply and is not required. Source data are `input/em_crop.nrrd`
and `input/start.mrb`; the latter contains the scalar volume and empty editable
starter. Keep the native 200 × 200 × 200 grid and original grayscale values.

Inspect the three orthogonal planes and reconstruct the envelope's paired
membranes and enclosed lumen, retaining the visible within-crop structure.
Resolve individual crossing pore profiles using adjacent slices and orthogonal
views, distinguishing them from small gaps, nearby vesicles and one-slice
lookalikes. Keep distinct pores separate, including visible edge fragments.
Review the 3D structure for bridges and accidental holes. Assign every pore's
centroid landmark, three-voxel-guard census status and XLow/XHigh sector.
Keep censored pores in the inventory but not the density numerator. Compute
the mask statistics, eligible union-face area proxy and pore density specified
in the contract, and reconcile the two included-sector totals with the census.

Save exactly these seven nonempty ordinary files directly in
`/home/user/workspace/output/`:

- `scene.mrb`: self-contained editable Slicer scene with the original scalar,
  empty starter, final segmentation and closed surfaces, landmarks and table.
- `final.seg.nrrd`: editable, mutually exclusive envelope and pore segments.
- `final_labels.nii.gz`: original-grid uint16 exchange labels (background 0,
  envelope 1, each canonical pore ordinal plus 1).
- `pore_centers.mrk.json`: standalone Slicer Fiducial landmarks.
- `measurements.csv`: all envelope and pore measurements and census metadata.
- `qc_report.json`: field totals, area and density.
- `provenance.json`: source hashes, actual runtime, methods and coordinates.

Use `/home/user/workspace/work/` for intermediates. Output may not contain
symbolic links, hardlinks, directories, extra entries or zero-byte files.
Copy every needed file into the deliverable bundle; do not link to dependencies.
Reopen the scene, masks and standalone landmarks in Slicer and confirm source
alignment, IDs, positions, census states and measurements. No parent transforms
are allowed for the spatial data. Display settings and reconstruction technique
are your choice; the helper is optional.

The environment uses the official **Linux** build of 3D Slicer rather than the
Windows distribution described in the original source material. See
`ENVIRONMENT.txt` for launch commands and runtime provenance. You have **4 CPU
cores and 16 GiB RAM**, without a GPU. Work offline using the supplied inputs
and installed tools; no download or external service is necessary.
