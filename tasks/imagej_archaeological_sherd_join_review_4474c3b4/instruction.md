# Archaeological sherd join review plates

A museum needs editable outer-face review plates for three groups of real pottery sherds. Infer physical joins from fracture profiles, wall contours and continuation of surface marks on both photographed faces. Arrange the outer-face photographs at their original pixel scale; use the inner faces for cross-checking. Small visible gaps or limited local overlaps at credible joins are acceptable. Keep every sherd separate so a reviewer can inspect its photograph and mask in ImageJ.

The 24 original PNGs are in `/home/user/case/inputs/`. Each subdirectory is a group: `plate_01` contains S01A–S01E, `plate_02` contains S02A–S02D, and `plate_03` contains S03A–S03C. Filename suffixes identify the outer and inner faces. Source and reuse credits are in `/home/user/case/SOURCE.md`.

## Deliverables

Save the following ten files in `/home/user/output/`:

- `placements.csv`: UTF-8 comma-separated table with header fields `plate,sherd,center_x_px,center_y_px,clockwise_deg`. Give exactly one row for each of the twelve sherds. `plate` is the input subdirectory name and `sherd` is the filename prefix without the face suffix. The three numeric fields are required finite numbers: the position in pixels of the original outer image's alpha-weighted centroid on the common plate coordinate system, and its clockwise rotation in degrees about that centroid. The x axis increases right and the y axis down. Negative coordinates, decimals, scientific notation, equivalent full-turn angles, UTF-8 BOM, LF/CRLF and standard CSV quoting are accepted. Row and column order are free; optional extra columns are ignored. The supplied renderer expects the five columns in the displayed order.
- `plate_01_rgb.tif`, `plate_02_rgb.tif`, `plate_03_rgb.tif`: editable ImageJ RGB24 TIFF stacks, one slice per sherd, with sherd-ID slice labels in alphabetical order.
- `plate_01_alpha.tif`, `plate_02_alpha.tif`, `plate_03_alpha.tif`: matching 8-bit grayscale TIFF mask stacks with exactly the same slice labels and order. Zero is transparent and 255 is opaque; preserve the original alpha samples under the transform.
- `plate_01_preview.png`, `plate_02_preview.png`, `plate_03_preview.png`: transparent composites of those layers, composited in alphabetical order, with later sherds above earlier ones.

Use only translation and rotation, not scaling, mirroring or warping. Use nearest-neighbor resampling to retain native outer-face pixel values. Each plate may have its own coordinate origin and overall rotation. Its RGB stack, mask stack and PNG must use one shared pixel grid and reproduce the relative placements and angles in the CSV. Blank padding, cropping transparent margins and a common whole-plate integer-pixel shift are valid, provided all three files receive the same grid change and no visible sherd content is clipped. RGB samples beneath completely transparent masks are immaterial. All files must open in ImageJ.

Outputs may not contain symbolic links; copy every needed file into the output directory. Extra files are not required and are ignored.

## Local workspace

This is an offline Linux workspace with 4 CPUs and 8 GiB RAM. ImageJ 1.54g (the supplied Java application), Java 17, Python, NumPy, Pillow, tifffile, OpenCV, Shapely and imagecodecs are preinstalled. Local scripts and image-analysis tools are permitted. Complete the entire task here: external search, web browsing, remote APIs and downloads are prohibited.

The supplied renderer is optional:

```sh
python3 /home/user/case/render_plates.py --placements /home/user/output/placements.csv --out /home/user/output
java -Djava.awt.headless=true -cp /home/user/case/tools/ij.jar /home/user/case/tools/OpenPlateStacks.java /home/user/output
```

The renderer accepts the five-column CSV, chooses a padded canvas automatically, and limits its generated canvas to 4096 pixels per dimension. That helper limit does not restrict equivalent blank padding in your deliverables. To launch the desktop application, run `imagej`.
