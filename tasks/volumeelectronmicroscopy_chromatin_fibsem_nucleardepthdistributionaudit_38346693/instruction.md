# Nuclear chromatin reconstruction and depth audit

Reconstruct heterochromatin and euchromatin in the supplied CellMap FIB-SEM crop
`jrc_ut21-1413-003/crop195`. The microscopy team needs editable masks and their
physical depth distributions to compare peripheral and deeper nuclear material
within this observed field of view.

Your workspace is `/home/user/workspace`. Read `OUTPUT_CONTRACT.txt` there: it is
the complete, binding specification for the seven deliverables, geometry, labels,
statistics, CSV schemas, scene nodes, and JSON metadata. `START_HERE.txt` describes
the supplied export helper. No target-class annotations are provided.

Open `/home/user/workspace/input/start.mrb` in 3D Slicer. Check the raw grayscale,
the fixed NuclearDomain, and the empty StartingTemplate in all three planes;
adjust the display to resolve chromatin texture. Delineate compact
Heterochromatin and dispersed Euchromatin as mutually exclusive masks within the
fixed domain. Retain unclassified nuclear material as zero. Preserve the supplied
raw image, domain, starting template, and original image lattice.

Review boundaries through adjacent sections, across axial/sagittal/coronal planes,
and as native 3D surfaces, including peripheral bands, deeper patches, and crop
cuts. Quantify both classes at physical depth from the observed domain boundary
using the contract's in-crop definition. Review shell occupancy alongside the
grayscale and masks. Reopen the scene and both exchange masks to confirm agreement.

Save exactly these seven nonempty regular files directly in
`/home/user/workspace/output/`:

- `scene.mrb`
- `final.seg.nrrd`
- `final_labels.nii.gz`
- `radial_profile.csv`
- `measurements.csv`
- `qc_report.json`
- `provenance.json`

Use `/home/user/workspace/work/` for intermediate files. Outputs may not contain
symbolic links, hardlinks, or directories; every needed file must be copied in.
The output directory is initially empty. Each CSV or JSON file must be at most
1 MiB; each binary file and an MRB's total uncompressed contents must be at most
1 GiB.
For Slicer-compatible unscaled NIfTI labels, use `scl_inter=0` and either
`scl_slope=0` (disabled scaling) or `scl_slope=1` (identity scaling).

This environment uses the Linux build of the same open-source 3D Slicer 5.12.4
application rather than Windows. Launch `/opt/slicer/Slicer` for the desktop, or
`slicer-headless --python-script /home/user/workspace/work/your_script.py` for its
native Python APIs. Slicer's NumPy, SciPy, VTK, and SimpleITK are bundled. System
Python also provides NumPy, SciPy, nibabel, and pynrrd. You may use the supplied
helper or another local workflow; no particular segmentation algorithm is required.
The machine has 4 CPUs and 12 GiB RAM, no GPU, and no network access. All required
inputs and dependencies are local.
