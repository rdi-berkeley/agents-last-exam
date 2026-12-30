# Observed vimentin reconstruction and neighborhood audit

Reconstruct every eligible observed vimentin intermediate-filament portion in the supplied native FIB-SEM window using 3D Slicer. Maintain distinct observed identities, and deliver editable masks, principal paths, and an auditable persistent co-orientation analysis. This is a real CellMap 2024 COS7 observation, jrc_cos7-1a/recon-1/crop247/window03; the starting segmentation is empty. Results concern observed geometry only, not molecular purity, physical crosslinks, transport direction, or continuation outside the window.

Your workspace is `/home/user/workspace`. Its `input/` contains exactly `em_crop.nrrd`, `starter_scene.mrb`, and `source_provenance.json`. Preserve these inputs and their native uint8 grid. Their SHA256 values are in `/home/user/workspace/INPUT_SHA256.json`.

The complete mandatory output schemas, native affine, instance eligibility, canonical geometry definitions, units, tolerances, undefined-value branches, and node conventions are in `/home/user/workspace/OUTPUT_CONTRACT.txt`. Follow that contract. Public helper code under `/home/user/workspace/helper/` implements the specified generic geometry and optional export from your own segmentation; it does not segment the image. Python/API automation is allowed. Keep intermediates in `/home/user/workspace/work/`.

Deliver exactly these eight nonempty regular files in `/home/user/workspace/output/`, with no extra entries or subdirectories:
- `scene.mrb`: self-contained editable 3D Slicer project with the original source and starting template, final instances, paths, and tables.
- `final.seg.nrrd`: embedded-data editable native-grid instance segmentation.
- `final_labels.nii.gz`: native-grid uint16 NIfTI-1 instance labelmap.
- `measurements.csv`: per-instance native-image and path/neighborhood measurements.
- `fiber_relations.csv`: complete unordered-pair support and relation table.
- `bundle_paths.vtp`: RAS-mm VTK XML principal polylines with the specified point, cell, and field arrays.
- `qc_report.json`: recomputable geometry, censoring, undefined-value and group audit.
- `provenance.json`: actual deployed software, input hashes, methods and coordinate convention. The joined methods text is limited to 131072 UTF-8 bytes, including one LF separator between entries, as defined in `OUTPUT_CONTRACT.txt`.

Outputs may not contain symbolic links, hard links, or other nonregular entries. Every needed file must be copied in; scene dependencies must be embedded. Clear and reopen the scene, and ensure the standalone formats agree with it.

The environment provides 4 CPUs and 16 GiB RAM, with network access disabled. It uses the Linux build of 3D Slicer instead of the source package's Windows build; report actual Linux software details. Launch `Slicer` from the desktop terminal, or use `/opt/slicer/Slicer --no-splash --no-main-window --disable-settings --ignore-slicerrc --python-script SCRIPT.py` for Slicer's Python API. In the Slicer Python console, add `/home/user/workspace/helper` to `sys.path` before importing `VifSlicer`. The geometry packages are already installed; no downloads are needed. `/home/user/workspace/ENVIRONMENT.json` records the installed versions.
