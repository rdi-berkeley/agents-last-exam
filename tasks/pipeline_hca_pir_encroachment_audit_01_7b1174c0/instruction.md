# Pipeline corridor structural-encroachment audit

Complete the six-unit corridor audit (`UNIT-01` through `UNIT-06`) using QGIS
and the available GIS tools. Register the airborne patrol image to the official
EPSG:32614 baseline, reconcile shared audit-unit boundaries to the physical roadway
centerlines while conserving the outer study perimeter, delineate net-new permanent
enclosed solid-wall buildings outside permitted footprints, and calculate dynamic
PIR encroachment, terrain-based footing clearance, remediation assessments and status.

The four original inputs are in `/home/user/input/`:
`pipeline_patrol_frame_raw.tif`, `corridor_terrain_dtm_hae_ft.tif`,
`pipeline_corridor_baseline.gpkg`, and `README.md`. Read
`/home/user/input/README.md` for the engineering equations, input field definitions,
complete output schemas and quantitative acceptance tolerances. Preserve all four
originals byte-for-byte; use working copies outside that directory when needed.

## Delivery

Write exactly these two files in `/home/user/output/`:

1. `reconciled_pipeline_audit.gpkg`: an OGC GeoPackage 1.3 containing both required
   EPSG:32614 feature layers. `reconciled_units` has six Polygon/MultiPolygon
   features with a non-null TEXT `unit_id`, exactly one for each unit.
   `unauthorized_row_structures` contains Polygon/MultiPolygon features with
   non-null TEXT `unit_id` and REAL `pir_breach_m2`, rounded to two decimals. Its
   geometry is solely net-new enclosed building footprints; each unit ID is a
   foreign key to `reconciled_units`. Separate or multipart grouping is allowed.
   Geometry-column names, feature IDs, row order, and additional attributes/layers
   are unrestricted. All required geometries must be valid and remain within the
   README's study bounds; apply its topology and spatial accuracy tolerances.
2. `unit_integrity_audit.csv`: UTF-8 without BOM, comma-separated CSV with this exact
   seven-column header and one data row per unit, no duplicates or missing values:

   `unit_id,reconciled_unit_area_m2,encroachment_footprint_m2,pir_breach_m2,min_cover_clearance_m,remediation_assessment_usd,integrity_status`

   The five numeric fields are respectively reconciled unit area (m²), net-new
   building area (m²), unioned PIR intersection area (m²), minimum project envelope
   clearance (m), and assessment (USD), as defined in README sections 4–5. Use finite
   numeric values rounded to two decimal places and no thousands separators.
   Areas and assessments are nonnegative; clearance may be negative. Status is
   exactly `COMPLIANT` for zero encroachment, `INTEGRITY_ACTION` for positive
   encroachment with a cover deficit or PIR breach, otherwise `CLEARANCE_REVIEW`.
   Row order is free; LF or CRLF and standard CSV quoting are accepted. No extra
   columns or data rows.

Do not submit intermediate rasters, a QGIS project, scripts or a narrative report.
Keep any working files elsewhere. Outputs may not contain symbolic links; every
needed file must be copied in as a regular file holding its own content.

The Linux environment provides QGIS, GDAL and Python GIS libraries, 2 CPUs and
8 GiB memory. Internet access is disabled. GUI and programmatic GIS workflows are
both available; only the delivered audit and preservation of inputs are assessed.
