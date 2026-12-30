# Exit-site lumen reconstruction and continuity audit

Reconstruct **ExitSiteLumen** and **ExitSiteMembrane** in the supplied HeLa
FIB-SEM crop. Deliver an editable 3D Slicer scene and an observed-geometry
continuity audit that lets a microscopy reviewer count openings to the fixed
parent ER lumen and revisit their exact shared voxel faces. Include visible
crop-edge portions and preserve the independently annotated ParentERLumen.

Your workspace is `/home/user/workspace`. Begin with `input/start.mrb`.
The original stored grayscale and fixed landmark are also in `input/`.
The complete, normative output schemas, coordinates, component/patch definitions,
ordering and numerical tolerances are in
`/home/user/workspace/OUTPUT_CONTRACT.txt`; read it before producing outputs.
`ENVIRONMENT.txt` describes the installed tools, and `START_HERE.txt` describes
the optional export helper. Use original stored intensities for measurements.

Write exactly these eight nonempty regular files to `/home/user/workspace/output`:

| File | Format and purpose |
|---|---|
| `scene.mrb` | Self-contained editable Slicer scene, volumes, segmentations and three tables |
| `final.seg.nrrd` | Editable two-segment Slicer segmentation on the native lattice |
| `final_labels.nii.gz` | Gzip NIfTI-1 uint16 map: 0 other, 1 lumen, 2 membrane |
| `measurements.csv` | Native-grid measurements for both classes |
| `continuity_audit.csv` | One row per qualifying lumen component |
| `opening_faces.csv` | Exact oriented shared faces and patch identities |
| `qc_report.json` | Recomputed geometry and continuity summaries |
| `provenance.json` | Case, software, input hashes and reconstruction methods |

Both target classes must be nonempty for a complete reconstruction. Reopen the
MRB, segmentation and NIfTI in a clear Slicer scene to confirm native physical
alignment and matching labels. Record your actual methods in the provenance.
No biological conclusion beyond the observed image geometry is required.

Keep input intact and put intermediate files in `/home/user/workspace/work`.
Outputs may not contain symbolic links, hard links, subdirectories or extra
entries: copy every needed file into the deliverables, embedding scene dependencies.

The environment provides **4 CPUs and 16 GiB memory**, without a GPU or network
access. You have 100 minutes. It runs the official Linux distribution of 3D Slicer
instead of the Windows desktop described in the source package; this is the same
application, not a substitute. Launch `Slicer` from the terminal or desktop.
Slicer includes NumPy, SciPy, VTK and SimpleITK; no extension download is needed.
You may use its GUI, embedded Python, or both. For scripted use, for example:
`Slicer --no-splash --no-main-window --ignore-slicerrc --python-script /home/user/workspace/work/script.py`.
