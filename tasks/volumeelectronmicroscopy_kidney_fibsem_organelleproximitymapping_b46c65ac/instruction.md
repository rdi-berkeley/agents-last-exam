# Kidney FIB-SEM organelle proximity map

Prepare a crop-aware map of mitochondrial profiles and their proximity to
endoplasmic reticulum (ER) in the supplied mouse kidney volume. The research team
needs traceable measurements of where ER lies near each mitochondrial profile's
surface, with editable spatial data supporting inspection and repeat calculation
in 3D Slicer. This is sampled-grid geometric proximity, not molecular contact.

Your workspace is `/home/user/workspace`. Read `TASK.txt`, `OUTPUT_CONTRACT.txt`,
`ENVIRONMENT.txt`, and `START_HERE.txt` there. `OUTPUT_CONTRACT.txt` defines the
complete file schemas, coordinate conventions, label identities, precision, and
proximity formula. Begin with `/home/user/workspace/input/start.mrb` and the
unaltered `input/em_crop.nrrd`. Inspect the grayscale in all three orthogonal
views and adjust display contrast as needed; retain native sampling.

Reconstruct the whole visible envelope and contents of each mitochondrial
profile, keeping distinct profiles separate. Reconstruct visible ER sheets and
tubules, including membranes and enclosed lumen. Follow boundaries through
neighboring slices and other planes, and review continuity in 3D. Resolve
crossings without incorrect bridges, filled gaps, or fragmentation. Keep ER and
mitochondria disjoint and separate from other organelles. Preserve only visible
material inside the crop, check all six crop faces, and assign mitochondrial
ordinals by first occupied voxel in native lexicographic (z,y,x) order.

For each mitochondrial profile, identify its six-neighbor boundary, exclude the
outer three voxel layers at each crop face, and map eligible voxel centers within
24 nm of ER foreground centers. Calculate per-profile counts and fractions from
these masks. Review the marked sites in slices and in the native project.

Save exactly these seven nonempty ordinary files directly in
`/home/user/workspace/output`:

- `scene.mrb`: editable, self-contained 3D Slicer scene.
- `final.seg.nrrd`: independent editable segmentation.
- `final_labels.nii.gz`: uint16 native-grid exchange labels.
- `proximal_boundary.nii.gz`: uint16 native-grid mitochondrial ordinal proximity map.
- `measurements.csv`: per-segment morphometry and per-instance proximity measurements.
- `qc_report.json`: recomputable quality-control counts and geometry.
- `provenance.json`: input hashes, software, methods, and coordinate provenance.

Reopen the scene and image deliverables in Slicer and verify their grids, labels,
measurements, and mutual agreement. Use `/home/user/workspace/work` for all
intermediates. Outputs may not contain symbolic links, hardlinks, directories,
or extra entries: every needed file must be copied in, and the MRB must embed
its dependencies. The optional local export helper described in `START_HERE.txt`
packages your own masks; using it is not required.

The workstation is an offline Linux container with 4 CPUs and 8 GiB RAM, no GPU,
and no network downloads. 3D Slicer 5.12.4 with its bundled Python 3.12.10 is
installed at `/opt/Slicer`; launch `/opt/Slicer/Slicer` (or `Slicer`). This is the
same native application as the source workstation, on Linux rather than Windows.
Its Data, Volumes, Segment Editor, Segmentations, and Tables modules, local Python
scripting, NumPy, SciPy, and VTK are available. For noninteractive Slicer scripts,
use `xvfb-run -a /opt/Slicer/Slicer --no-splash --no-main-window --disable-settings
--ignore-slicerrc --python-script /home/user/workspace/work/your_script.py` and
finish the script with `slicer.util.exit(0)`. Keep the environment offline.
