# Airport airspace obstruction and land-use audit

Conduct the six-subzone airport compatibility audit in QGIS using the four read-only files in `/home/user/input/`. The complete engineering model, definitions, equations, field meanings, and tolerances are in `/home/user/input/README.md`; follow that specification subject to the serialization clarifications below. This is a project-specific audit: the supplied 450 m envelope, nominal building height, vertical shift, clearance model, and mitigation fee schedule are the adopted project parameters, not universal regulatory requirements.

Register the four-band raw reconnaissance image to the official EPSG:32612 baseline using the photo-identifiable control features. Reconcile the shared boundaries of ZONE-01 through ZONE-06 to the physical arterial centerlines and taxiway/apron edges while conserving the study perimeter. Delineate net-new permanent enclosed solid-wall buildings outside the permitted footprints, and calculate BRL/RPZ breach areas, the specified Part 77 minimum clearances, mitigation assessments, and statuses. Preserve all four original input files byte-for-byte; do not rename, overwrite, or delete them.

## Deliverables

Place these two deliverables in `/home/user/output/`:

1. `reconciled_airspace_audit.gpkg`: OGC GeoPackage 1.3, EPSG:32612, containing:
   - `reconciled_zones`: exactly six valid 2D Polygon or single-part MultiPolygon features; non-null TEXT `zone_id`, unique over `ZONE-01` through `ZONE-06`.
   - `unauthorized_airspace_structures`: valid 2D Polygon or MultiPolygon features for the net-new enclosed buildings. Required non-null fields: TEXT `zone_id` referencing a reconciled zone, and REAL `brl_breach_m2`, the feature's planar intersection area with the supplied `brl_rpz_buffers`, in square meters. Feature grouping is your choice; do not double-count overlapping features. Additional attributes are allowed. Respect the topology, containment, exclusion, study-bound, and alignment requirements in README §§3 and 5.
2. `zone_obstruction_audit.csv`: UTF-8 without BOM, comma-separated RFC 4180 CSV, with this exact header and one row for each of the six zones:

   `zone_id,reconciled_zone_area_m2,encroachment_footprint_m2,brl_breach_m2,min_part77_clearance_m,mitigation_assessment_usd,airspace_status`

   `zone_id` is the zone key. The next three columns are respectively zone area, summed net-new building area, and summed BRL/RPZ intersection area in m². `min_part77_clearance_m` is the minimum NAVD88-meter clearance computed under README §4.2, including the bare-earth fallback for zones without new buildings. `mitigation_assessment_usd` follows README §4.3. `airspace_status` is exactly `COMPLIANT`, `OBSTRUCTION_ACTION`, or `ZONING_REVIEW` as defined there. Numeric cells must be non-null and finite; areas and assessments are nonnegative. Clearance can be negative. Rows may be in any order, with no duplicate or extra zone rows. LF or CRLF line endings and normal CSV quoting are accepted.

Report at least hundredth-unit precision, using a period as the decimal separator and no thousands separators. Two-decimal fixed-point is convenient, but equivalent numeric spellings, scientific notation, and additional accurate digits are accepted; this supersedes any literal two-decimal-format wording in README. Geometry and table values must remain mutually consistent at the specified tolerances. A feature's `brl_breach_m2` must agree with its geometry to within 1.00 m² as well as satisfy the specified zone-sum tolerances.

No registered raster, QGIS project, control-point report, or narrative is required. You may use QGIS Python and GDAL automation; the deliverables, rather than a particular interaction sequence or registration algorithm, define completion. Keep intermediate files outside the output directory. Outputs may not contain symbolic links; copy every needed file into the deliverable rather than linking it.

## Environment

QGIS 3.44, GDAL 3.8, and their native Python bindings are installed. Use `/usr/bin/python3` for `qgis` and `osgeo` imports; NumPy, SciPy, Shapely, Rasterio, and Pillow are also available there. The desktop QGIS application is available. For headless QGIS Python execution, set `QT_QPA_PLATFORM=offscreen`. The sandbox has 4 CPUs and 8192 MiB RAM; internet access is disabled. All required inputs and software are local.
