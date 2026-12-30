# Concrete crack–spall reinspection register

Prepare a paired reinspection register for the seven original-size survey photographs in `/case/photos/P01.jpg` through `/case/photos/P07.jpg`. Record genuine linear cracks meeting localized flaking or loss of concrete surface material. Distinguish these pairs from intact construction or tile seams, stains, pits, and unrelated marks. Cracks with visible mineral deposits are still cracks.

Maintain one mark per distinct pair, even when one long crack reaches several different spalls or the same spall touches two distinct cracks.

Record visible contact and credible gaps no greater than 8 native pixels. For otherwise credible gaps greater than 8 and no greater than 24 pixels, either inclusion or omission is acceptable.

## Deliverables

Save the following in `/home/user/output/`:

- `P01.zip`, `P02.zip`, `P03.zip`, `P04.zip`, `P05.zip`, `P06.zip`, and `P07.zip`: editable ImageJ ROI Manager archives, one segmented-line (`POLYLINE`) ROI per accepted pair, stored as native `.roi` members (lowercase suffix, as required by ImageJ). For a photograph with no accepted pairs, provide a valid empty ZIP.
- `reinspection.md`: brief, case-specific reinspection notes in UTF-8 Markdown describing your inclusion/exclusion decisions. A combined short paragraph or per-photo notes is fine; no fixed headings or checklist of topics is required.

Each ROI has exactly three vertices, in this order:

1. A witness on the crack near the junction.
2. The physical meeting location, or the midpoint of the near gap.
3. A witness on the same spall near the junction.

Coordinates are in the original photograph's zero-based pixels: `(0, 0)` is the upper-left, x increases rightward, and y increases downward. Keep vertices inside the image. Each witness must be within 120 pixels of the middle vertex. The middle vertex may deviate up to 35 pixels from the junction; witness positioning allows up to 12 pixels from the corresponding defect. Integer and subpixel coordinates are both acceptable. ROI names, ordering, colors, and line widths are your choice. Do not add duplicate marks for the same pair.

Outputs may not contain symbolic links; copy every needed file into the output directory. Working CSVs, previews, and model results are optional and do not replace the required native archives.

## Offline workspace

The entire task must be completed offline using the supplied photographs, local software, and dependencies. Do not use external search, web browsing, remote APIs, downloads, or network proxies. The workspace has 4 CPU cores and 8192 MiB RAM, with no GPU.

ImageJ is available as `/case/tools/ij.jar`; run `imagej` to open the desktop application. Java, Python, NumPy, SciPy, Pillow, OpenCV, Shapely, and ONNX Runtime are preinstalled. `/case/TOOLS.md` documents the supplied ROI writer and optional crack-probability tool. You may use ImageJ interactively or create your own measurements and native ROI files with local scripts. The probability tool is optional and does not create the paired register.

The source attribution and dataset license are in `/case/ATTRIBUTION.md` and `/case/CDLA-Permissive-2.0.txt`.
