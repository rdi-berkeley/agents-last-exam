# Golgi membrane–lumen reconstruction and interface audit

Reconstruct the visible Golgi membrane and lumen in the supplied CellMap FIB-SEM
crop `jrc_fly-mb-1a/crop122`. A microscopy analyst needs two editable compartments
and boundary measurements showing how much observed lumen abuts membrane, faces
unlabeled in-crop material, or stops at the crop boundary.

Your workspace is `/home/user/workspace`. Read `TASK.txt`, `OUTPUT_CONTRACT.txt`,
and `ENVIRONMENT.txt` there; the complete delivery contract in
`/home/user/workspace/OUTPUT_CONTRACT.txt` is part of this instruction.
`START_HERE.txt` describes the optional local exporter, not an annotation tool.

Open `input/start.mrb` in 3D Slicer, inspect the original grayscale and empty
starter in three orthogonal planes, and delineate mutually exclusive
`GolgiMembrane` and `GolgiLumen` compartments. Trace the visible lumen interiors
against membrane, distinguish neighboring membranes and isolated structures,
retain supported portions reaching crop faces, and review slices and 3D for
accidental bridges, intercisternal filling, or swapped labels. Retain apparent
in-crop openings when supported by the image. Assign neither biological stack
polarity nor cisterna identities.

Preserve the original 200 × 200 × 200, 4 nm grid without resampling or parent
transforms. Count the six directed exposed faces of each lumen voxel by
neighboring membrane, in-crop background, or outside-crop position in
`X-,X+,Y-,Y+,Z-,Z+` order. The audit describes the observed crop, not biological
permeability or inferred anatomy beyond it. Report the compartment measurements,
crop contacts, and observed membrane contact area specified by the contract.

Export, reopen, and verify the native scene, both editable compartments, both
exchange masks, native tables, audit, QC, and provenance. Save exactly these seven
nonempty ordinary files directly in `/home/user/workspace/output/`:

- `scene.mrb`
- `final.seg.nrrd`
- `final_labels.nii.gz`
- `interface_audit.json`
- `measurements.csv`
- `qc_report.json`
- `provenance.json`

Use `/home/user/workspace/work/` for intermediates. Output must not contain
symbolic links, hardlinks, subdirectories, or extra entries: copy every needed
file into the deliverable, including all native scene dependencies inside the
MRB. Both foreground classes must be nonempty.

This offline Linux environment provides the same free, open-source 3D Slicer
application as the original Windows workflow, with its bundled Python and the
local exporter. GUI and local scripting workflows are both allowed. Start the
GUI with `Slicer`; `ENVIRONMENT.txt` also documents headless scripting. External
network access is blocked; all required inputs and dependencies are local. Your
resource limits are 4 CPU cores and 8192 MiB RAM, with 100 minutes to work.
