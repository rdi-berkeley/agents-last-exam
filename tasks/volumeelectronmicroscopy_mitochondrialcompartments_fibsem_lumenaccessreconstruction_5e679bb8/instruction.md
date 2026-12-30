# Mitochondrial compartments and observed lumen access

Reconstruct the source-class mitochondrial membrane, publisher-defined mitochondrial lumen, and putative mitochondrial-ribosomal foci within the supplied immutable mitochondrial domain. Use **3D Slicer** to deliver an editable native project and a calibrated observed-lumen access distance field, so a microscopy reviewer can inspect the reconstructed compartments, reachable regions and detours.

The source is CellMap Segmentation Challenge 2024, jrc_cos7-1b/recon-1/crop255/window03, native 2 nm FIB-SEM. The domain is a supplied legal binary union of publisher mitochondrial instances, not a prediction to revise. The three starting segments are empty. Foci denote putative dark-staining aggregates, not a census of individual ribosomes. Retain the publisher's `mito_lum` terminology without introducing matrix-versus-intracristal labels. Accessibility describes only the observed voxel window, not diffusion, transport, permeability or biological disconnection outside it.

## Workspace and environment

Work in `/home/user/workspace`. Read `/home/user/workspace/OUTPUT_CONTRACT.txt` for the complete required schemas, physical frame, semantic labels, observed-access definitions, null/empty branches and numerical tolerances. Read `/home/user/workspace/START_HERE_EN.txt` for application launch and optional helper usage. The four immutable legal files are in `/home/user/workspace/input/`; their hashes are in `/home/user/workspace/package_manifest.json`. Preserve the original source, domain and blank starting template.

This task uses the official **3D Slicer 5.12.4 Linux build**, replacing the originally described Windows operating system. Record the actual installed software identity from `/opt/vem/runtime.json`, not Windows values. Slicer, its Python scientific dependencies and all inputs are preinstalled. The environment has **8 CPU cores, 24 GiB RAM, no GPU and no network access**. Both GUI and Slicer-Python automation are allowed; reconstruction technique is your choice. The optional `/home/user/workspace/helper/AccessSlicer.py` exports your reconstructed labels and method notes; it performs no segmentation inference. Intermediate files belong in `/home/user/workspace/work/`.

## Final deliverables

Submit exactly these eight nonempty ordinary files in `/home/user/workspace/output/`, with the interfaces defined in `OUTPUT_CONTRACT.txt`:

| File | Format and purpose |
|---|---|
| `scene.mrb` | Self-contained editable Slicer scene with the original source/domain/blank template, final three-class segmentation, access scalar and two tables. |
| `final.seg.nrrd` | Embedded-data Slicer segmentation NRRD with the three exact semantic segment IDs and names. |
| `final_labels.nii.gz` | Native-grid gzip NIfTI-1 uint16 labels: background0, MitoMembrane1, MitoLumen2, RibosomalFoci3. |
| `measurements.csv` | Three-row class table: counts, calibrated mL volumes, original stored-gray means and six-face component counts. |
| `qc_report.json` | Ordered typed QC schema with focus diagnostics, observed access statistics, component accounting and geometry scope. |
| `provenance.json` | Ordered typed provenance schema with actual software identity, four input SHA256 hashes, truthful methods/parameters and coordinate convention. |
| `lumen_access.nii.gz` | Native-grid gzip NIfTI-1 Float32 shortest access distances in nm, with the specified outside/unreachable sentinels. |
| `access_components.csv` | Component audit table with seed/contact identities, crop-face flags, distance and lattice-detour summaries. |

The final masks must be disjoint and exactly partition the unchanged domain on the original lattice. All three classes remain explicit even if one is empty. All fields, native nodes and exports must agree with your own masks and original source. Embedded tables must preserve the CSV cell strings. Preserve editable binary segments and self-contained storage, and ensure the scene and standalone files reopen in Slicer.

For the documented `detour_over_1p20_voxels` count, compare Float32 per-voxel ratios with Float32(1.20), consistently with the supplied helper's reporting convention.

The output directory may contain **no additional entries, subdirectories, symbolic links or hard links**. Every needed file must be copied into the deliverables; do not link to an external dependency. No screenshots or continuous recording are required.
