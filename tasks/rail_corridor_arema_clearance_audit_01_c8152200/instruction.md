# Railway corridor structural clearance audit

Conduct the six-segment Class I freight corridor audit in QGIS using the four read-only files in `/home/user/input/`. The complete project specification, output schemas, vertical conversion, clearance equations, mitigation schedule and numerical tolerances are in `/home/user/input/README.md`. Apply that specification to `SEG-01` through `SEG-06`.

Register the four-band unreferenced inspection image to the official EPSG:32613 baseline using the photo-identifiable survey records. Reconcile the valuation segments' shared boundaries to the physical rail, roadway and greenway alignments while conserving the study perimeter. Delineate net-new permanent enclosed solid-wall buildings, excluding permitted buildings and non-building features. Compute fouling-zone intersections and minimum 3D Cooper E-80 2H:1V surcharge clearances using the supplied bare-earth DTM, exact ftUS-to-meter conversion and corridor GEOID18 value; then calculate the mitigation assessment and corridor status.

Treat the supplied buffer widths, geoid value, foundation depth, clearance thresholds and assessment schedule as the project's governing parameters. This is an audit under that supplied specification, not independent certification of general regulatory requirements.

## Deliverables

Write exactly these two files under `/home/user/output/`:

1. `reconciled_rail_corridor_audit.gpkg`: OGC GeoPackage 1.3 in EPSG:32613 with the `reconciled_segments` and `unauthorized_rail_structures` layers defined in README §5. The first contains exactly six 2D polygons (single-part MultiPolygon is also accepted), with unique TEXT `segment_id`. The second contains 2D Polygon or MultiPolygon building features, with non-null TEXT `segment_id` and non-null REAL `fouling_breach_m2`, rounded to two decimals for each feature's intersection with the fouling-buffer union. Geometries must be valid, finite and within the stated study bounds. Additional attributes and GeoPackage tables are allowed; arbitrary geometry-column names, ring orientation and feature ordering are allowed.
2. `segment_clearance_audit.csv`: UTF-8 without BOM, comma-delimited CSV, with exactly this header and one row per segment:

   `segment_id,reconciled_segment_area_m2,encroachment_footprint_m2,fouling_breach_m2,min_surcharge_clearance_m,mitigation_assessment_usd,corridor_status`

   Follow README §§4–5 for every field's meaning, calculation and tolerances. All five numeric columns must contain finite numbers formatted with a decimal point and exactly two decimal places, without thousands separators or empty values. The only permitted status tokens are `COMPLIANT`, `SURCHARGE_ACTION` and `CLEARANCE_REVIEW`, selected using the specified branching rules. Row order is unrestricted; LF and CRLF line endings and standard CSV quoting are accepted. No duplicate, extra or missing segment rows.

Keep all four original input files unchanged, byte-for-byte, under their original names. Put working copies, intermediate rasters, scripts and optional QGIS projects outside `/home/user/output/`; no intermediate project or registration file is required for delivery. Outputs may not contain symbolic links or hard links: every needed file must be copied in and contain its own data.

## Environment

The Linux desktop provides QGIS, its Python bindings, GDAL, NumPy, Shapely and Rasterio. GUI and scripted GIS workflows are both permitted; deliver compatible GeoPackage and CSV results. `/usr/bin/python3` provides the distro QGIS/GDAL bindings; `python3` provides the scientific Python packages. You have 2 CPUs and 8 GiB RAM. Network access is disabled; all required data and software are local. Use `/home/user/work/` for scratch work and keep the input directory intact.
