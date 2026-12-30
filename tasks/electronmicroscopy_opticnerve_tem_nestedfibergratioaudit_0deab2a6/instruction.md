# Optic-nerve TEM nested-fiber reconstruction

Reconstruct all complete myelinated fiber cross-sections in the supplied AxonPath
v1 OpticNerve_Mus_TEM_000 crop P03A_Frame2_roi0_x689_y49. A microscopy analyst will
use your editable contours and per-fiber measurements to compare the axon and
inner cylinder contributions to g-ratio and compact-myelin thickness, including
the angular distribution of the inner tongue.

Work in `/home/user/workspace`. The calibrated grayscale and empty Slicer starter
are `input/em_crop.nrrd` and `input/start.mrb`. The complete delivery schema,
calibration, perimeter guard, identities, formulas, metadata, and rounding rules
are in `/home/user/workspace/OUTPUT_CONTRACT.txt`; follow that contract. Local
usage information and an optional export helper are described in
`/home/user/workspace/START_HERE.txt`. There are no pre-existing final contours.

Select complete profiles with a supported myelinated exterior outside the
specified guard; exclude clipped profiles and unrelated processes. Delineate
each fiber's exclusive Axon, InnerTongue and compact Myelin regions, preserving
the nested inner cylinder and distinct neighboring fibers. An individual fiber
may have no separately resolved InnerTongue. Preserve the supplied pixel lattice
and grayscale. Report both area-equivalent g-ratios, equivalent compact-myelin
thickness, per-role intensities and the twelve axon-centered sector statistics.

Deliver exactly these seven nonempty regular files directly in
`/home/user/workspace/output/`:

- `scene.mrb`: self-contained editable 3D Slicer scene, with the source, empty
  starter, final per-fiber segments and both string-valued tables.
- `final.seg.nrrd`: editable per-fiber Slicer segmentation.
- `final_labels.nii.gz`: calibrated singleton-plane uint16 exchange labels.
- `measurements.csv`: per-fiber counts, areas, ratios, thickness, intensities and guard flags.
- `fiber_sector_audit.csv`: twelve rows of per-role sector counts and inner-cylinder ratio per fiber.
- `qc_report.json`: the complete quantitative summary defined in the contract.
- `provenance.json`: the source identity, software, hashes and factual reconstruction description.

Use `/home/user/workspace/work/` for intermediates. Outputs may not contain
symbolic links, hardlinks, subdirectories or additional entries; copy every
needed file into the self-contained deliverables. Reopen the scene and exchange
files to confirm their calibration, editability, identities and table agreement.

This environment provides native **Linux 3D Slicer 5.12.4** in place of the
source exercise's Windows installation, with the same native file formats and
bundled Python. Launch `Slicer` for the desktop interface. For headless scripts,
use `Slicer --no-splash --no-main-window --disable-settings --ignore-slicerrc
--python-script /absolute/path/to/script.py`; call `slicer.util.exit()` when done.
The available resources are **2 CPU cores, 8 GiB RAM, no GPU**, and 3 hours.
Networking is disabled; required libraries and inputs are already installed.
