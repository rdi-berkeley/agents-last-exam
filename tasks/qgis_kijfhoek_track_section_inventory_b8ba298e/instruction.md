# Visible railway track sections in QGIS

Digitise the ground-level railway track axes visible in the supplied orthophoto, split them at visible junctions, and deliver an editable, portable QGIS project.

## Inputs and scope

The window is x 100100 to 100400, y 427400 to 427700 in **EPSG:28992 (Amersfoort / RD New)**.

- `/home/user/input/inputs/ortho_300m.tif`: PDOK / Beeldmateriaal colour orthophoto, 5714 × 5714 pixels, RGB, 0.0525 m pixel spacing. The service advertises 8 cm imagery; pixel spacing does not establish effective resolution. The exact flight date is not established.
- `/home/user/input/inputs/not_scored_zones.gpkg`: polygon layer `not_scored_zones`. The supplied viaduct and no-image areas are excluded for every track, at every level.
- `/home/user/input/junction_conventions.svg`: schematic illustration, not a map.

Use these inputs without modifying them. Network access is disabled. Local rendering, filtering and image analysis are allowed. No track vectors or object-count target are provided.

## Geometry conventions

One track is one axis midway between its two running rails. Trace separate parallel tracks separately. Rails, sleeper edges, wire shadows and ballast boundaries are not additional track axes.

A section is a maximal axis between visible junctions, physical rail ends or buffer stops, window boundaries, and exclusion boundaries. At a turnout, the common approach and both branch axes share the geometric junction vertex; do not join both branches in a hairpin while a separate approach ends at its interior. Split every incident axis at a visible same-level crossing: this is an inventory of geometric intersections, not permitted train movements. Do not connect ground and elevated tracks.

Do not split at ordinary bends, road crossings, sleepers, gantries, lighting changes or arbitrary database vertices. Across a brief shadow, gantry, retarder or footbridge, continue a track when the same two rails and sleeper band are identifiable on both sides and there is no visible intervening branch. Stop at the supplied exclusion boundaries. There are no additional excluded areas.

After clipping to the window minus exclusions, sections at least **20 m** long are required. Sections from **5 m to under 20 m** are optional for the section inventory but contribute to total track-length coverage. Parts below 5 m are ignored. A junction remains a section boundary when one incident short leg is below 5 m.

## Deliverables

Write these three files in `/home/user/output/`:

1. **`spoor.gpkg`**: a GeoPackage containing editable **LineString** layer **`spoorbanen`**, EPSG:28992, one feature per section. Required fields:
   - `sid`: unique, nonempty, non-null text identifier chosen by you.
   - `len_m`: finite, non-null real number giving the feature's planimetric geometry length in metres.
   Extra fields, including a normal GeoPackage feature ID, are allowed. Feature order, vertex density and line direction are unrestricted.
2. **`spoor.csv`**: UTF-8 comma-separated CSV with exact header **`sid,len_m`**, one matching row per feature, no missing or extra rows. Use the same IDs and numeric lengths as the layer. Row order is unrestricted; an optional UTF-8 BOM, LF or CRLF, ordinary CSV quoting, and decimal or scientific numeric notation are accepted. Use a decimal point and no numeric thousands separators. Empty cells and nonfinite lengths are not allowed.
3. **`project.qgz`**: a QGIS project in EPSG:28992 that loads `spoor.gpkg|layername=spoorbanen` through a **relative path**. After only this project and the GeoPackage are moved together to another directory, the project must reopen in QGIS and expose the same editable geometries, IDs and lengths. Styling and other nonessential project content are unrestricted.

Outputs may not contain symbolic links; copy in every needed file. Additional regular files are not required and do not replace any deliverable.

## Accuracy and consistency

Place axes within **1.5 m** of the visible rail midpoint. Incident section endpoints at the same visible junction must be within **0.5 m** of one another; the common junction position may differ within the **1.5 m** axis tolerance. Missing sections remain missing; do not merge sections across a junction or arbitrarily fragment them.

Keep geometry inside the public window and outside the exclusion polygons. Window tolerance is **0.10 m maximum distance beyond the window**, measured on the original feature before clipping, not accumulated outside line length. A feature exceeding this tolerance is a local section error; its usable in-window geometry still contributes to track-length coverage. Geometry within the supplied exclusion polygons is neutral.

Use actual EPSG:28992 coordinates, not relabelled coordinates from another CRS. Every `len_m` must agree with the feature's planimetric length within **max(0.5 m, 1%)**. CSV lengths must agree with the layer within **0.05 m**. An empty delivery is not sufficient.

Duplicate IDs violate the unique-ID requirement once. CSV and relocated-project correspondence are comparisons of collections of rows, so faithfully copying a duplicate is not an additional correspondence error. An individually invalid or unreadable line is a local section error and does not invalidate independently readable lines. A globally unreadable layer or incorrect layer CRS cannot be treated as valid geometry.

## Available environment

You have **4 CPUs and 8 GiB RAM** on Linux. QGIS, PyQGIS, GDAL, NumPy, SciPy, Shapely and Pillow are installed. The GIS Python interpreter is `/usr/bin/python3`; headless PyQGIS can use `QT_QPA_PLATFORM=offscreen`. The QGIS GUI is also available. All necessary inputs and dependencies are local.
