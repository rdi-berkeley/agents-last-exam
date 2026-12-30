# Metallographic grain-boundary review

Prepare editable grain-cross-section delineations for grain-size review of two real color metallographic fields. Identify distinct complete grains by reviewing weak and interrupted boundaries in the source images.

The six images are in `/home/user/inputs/`:
- `G01_field.png` and `G02_field.png` are the 256 × 256 target fields.
- `G01_context.png` and `G02_context.png` are the larger source views. The target fields start at coordinates (0, 512) and (0, 0), respectively, in these views.
- `G01_draft_edges.png` and `G02_draft_edges.png` are optional automatic boundary suggestions.

Review boundary continuity, surface-texture changes, and boundary junctions. Examine the RGB field and context before revising or discarding the optional draft. Exclude pores and polishing marks as separate grains. Include complete grain cross-sections with area at least 48 pixels that do not touch the target image edges. Use full-resolution target-field pixel coordinates; there is no reliable physical length calibration, so report no physical-unit measurements. Use one independently editable, uniquely named, non-overlapping area ROI per included grain. Names may be chosen freely and need only be unique within each field; ROI ordering and display style are unrestricted. Small local contour differences of 1–2 pixels are acceptable when they preserve grain identity.

Save these four native files in `/home/user/submission/`:
- `G01_rois.zip` and `G02_rois.zip`: ImageJ ROI archives, containing one editable `.roi` area selection per included grain.
- `G01_overlay.tif` and `G02_overlay.tif`: the corresponding original RGB field image with the matching named, editable ROIs stored as an ImageJ overlay. Preserve every original RGB pixel; do not resample, recolor, or flatten drawn outlines into the base image.

Use ImageJ to produce and verify the native outputs. Reopen both ROI archives and both TIFF overlays in ImageJ and verify that each overlay agrees with its archive in names and shapes. Equivalent editable area ROI types are acceptable. Any genuine local solution method yielding these outputs is acceptable; no report, screenshots, or intermediate files are required. Outputs may not contain symbolic links; every needed file must be copied in.

ImageJ and the supplied offline exporter are installed under `/opt/grain-tools/`; launch the GUI with `imagej`. Exporter usage is documented in `/opt/grain-tools/USAGE.md`. Python image-processing libraries and Java are available. The Linux environment has 2 CPUs and 4096 MiB memory.

Use only the supplied files and local tools. Do not use online search, browsing, downloads, source annotations, cached answers, or scoring files. Network access is disabled.
