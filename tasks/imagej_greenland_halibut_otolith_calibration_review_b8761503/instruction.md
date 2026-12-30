# Greenland halibut otolith calibration

Prepare calibration references for readers estimating Greenland halibut age.
For each of the 16 specimens, mark defensible winter-band crossings on the fixed
right-otolith transect and give a full age estimate. Use neighboring arcs to
distinguish growth zones from subsidiary checks, weak near-edge zones, and the
material edge. Retain secure crossing points even when the full age estimate also
considers uncertain bands. The outer material edge alone is not a winter landmark.

## Workspace

The original JPEGs, `specimens.csv`, source task notes, attribution, and ImageJ JAR
are in `/home/user/otolith_inputs/`. Read `task.md` there for the supplied scientific
context and coordinate conventions. The CSV endpoints are ordered nucleus to edge
on the right otolith; images can show both sides. Coordinates are zero-based pixels
from the upper-left corner of the original-size JPEG, not a crop or resized view.

ImageJ is available through `imagej` (or `java -jar
/home/user/otolith_inputs/tools/ij.jar`). OpenJDK, Python, Pillow, NumPy, SciPy, and
Matplotlib are preinstalled. You may work interactively or use local scripts and
ImageJ's Java classes or macros; the delivered ROIs must open and remain editable
in ImageJ. The workspace has 2 CPUs and 4096 MiB RAM.

Complete the entire task offline using supplied files, installed software, and
local dependencies. External search, web browsing, remote APIs, and downloads are
prohibited. External network access is disabled.

## Deliverables

Write both files in `/home/user/output/`:

- `ages.csv`: comma-delimited UTF-8 CSV (optional BOM), with the two required header
  names `specimen,age_years`. Additional columns are ignored. Include one nonempty row per specimen in
  `specimens.csv`, using its exact case-sensitive identifier. `age_years` is a
  nonnegative integer in whole years, written with decimal digits; leading zeros
  are allowed. No duplicate specimen rows. Column order, row order, standard CSV
  quoting, and LF or CRLF line endings are unrestricted. Use the best full age
  estimate; it need not equal the number of retained secure points.
- `winter_zones.zip`: a ZIP archive containing one nonempty native ImageJ
  multipoint ROI for each specimen, with member basename `<specimen>.roi`.
  Each point marks a retained secure winter-band crossing on that specimen's fixed
  transect in original-image coordinates. Preserve subpixel precision if needed.
  Member order, ZIP compression, optional containing folders, internal ROI display
  labels, and point order are unrestricted; each required basename must be unique.
  Do not substitute screenshots, coordinate tables, or other ROI types for the
  native multipoint sets.

Submit all specimens even where interpretation is uncertain. No report or preview
is required; unrelated extra files are ignored. Outputs may not contain symbolic
links, and every needed file must be copied into the output directory.
