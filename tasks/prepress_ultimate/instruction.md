# Harbour & Hearth autumn/winter catalogue

Produce the 12-page catalogue from the 24 delivered CGI product scenes: cut out each
product at its physical outline, correct each setup from its own chart, and place
the finally approved live copy around the silhouette. Deliver the editable Scribus
project and print-ready PDF/X-4.

Your workspace is `/home/user/workspace`. Read `input/brief.md` first, then
`input/delivery_note.md`, `input/page_plan.json`, `input/catalogue_copy.json`,
`input/copy_amendments.md`, `input/chart_reference.json`, and
`input/quality_acceptance.md`, all relative to that workspace. They define the job,
page order, production quality requirements, and approved-copy precedence.
The studio frames are in `input/photos`, with corrections in
`input/masters` and `input/alternates`; chart frames are in `input/charts`.

Keep all requested deliverables, and only those deliverables, in
`/home/user/workspace/output/`:
- `catalogue.sla`: editable Scribus 1.6.4 source, all 12 pages, with relative image
  links into `assets/`.
- `catalogue_press.pdf`: the PDF/X-4 exported from that source, with A4 trim,
  3 mm bleed on every edge, embedded fonts, and ISO Coated v2 300% output intent.
- `assets/`: the placed cut-out masters, PNG or TIFF, with alpha or clipping paths.
- `handoff.json`: the `ultimate-v13` SKU, source-frame, asset, and pixel crop-origin
  handoff specified in the brief.

In that handoff, `source_frame` is relative to `input/`, `asset` is relative to
`output/`, and `crop_origin_px` gives integral master-pixel coordinates `[x, y]`.

For colour reporting, the regional difference is CIEDE2000 between the two mean
D50 Lab colours. The local difference is the 90th percentile of CIEDE2000 between
corresponding 16 × 16 master-pixel block means. These are the region/block-mean
conventions for the colour goals in `input/quality_acceptance.md`, not averages
of individual pixels' colour differences.

Layout, alignment, typography within the specified ranges, asset names, and your
choice of GUI or scripting workflow are free. Follow all cutout, source-pixel,
colour, copy, clearance, and wrap requirements in the supplied brief. Work offline;
Scribus 1.6.4 (`scribus`), GIMP 2.10 (`gimp`), Ghostscript 10.02.1 (`gs`), and Python
with LittleCMS/Pillow, OpenCV, scikit-image and PDF tools are installed. System
Python is 3.12 for this workstation; Scribus uses its bundled scripting Python.
This workstation has four CPU cores and 8 GiB RAM; these local details supersede
the original workstation specifications in `ENVIRONMENT.md`. Use the configured
`DISPLAY` for GUI work rather than assuming a display number.
The supplied Noto Sans fonts and ICC profiles are already installed. Use
`xvfb-run -a scribus -g -ns -py /absolute/path/to/script.py` for headless Scribus
scripting. The client job, product catalogue, and correspondence are simulations.
