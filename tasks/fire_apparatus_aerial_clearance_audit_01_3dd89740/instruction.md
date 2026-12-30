# Municipal fire-apparatus aerial-clearance audit

Conduct the six-zone fire-access audit in QGIS using the four read-only baseline files in `/home/user/input/`. The authoritative project specification is `/home/user/input/README.md`, especially sections 3–5: it defines the spatial tolerances, regulated buildings, directed horizontal access corridors, vertical datum conversion, project-defined 3D clearance envelope, mitigation schedule, complete output schema, and status rules. These are municipal screening conventions, not a statutory fire-marshal adjudication.

Register the raw four-band reconnaissance frame to the EPSG:32618 baseline with sub-meter spatial accuracy; reconcile the shared interior audit-zone boundaries to the physical roadways and parcel dividers without changing the outer study perimeter; delineate net-new permanent enclosed solid-wall buildings outside permitted footprints; and calculate the horizontal breaches, terrain-based aerial clearances, mitigation assessments and screening statuses for all six zones. Preserve every original input file byte-for-byte. Work on copies or derived files outside the input directory.

Deliver only these two final files in `/home/user/output/`:

1. **`reconciled_fire_access_audit.gpkg`** — an OGC GeoPackage 1.3 in EPSG:32618 with valid two-dimensional polygon geometry and the layers specified in README section 5:
   - `reconciled_zones`: exactly six features, uniquely identified by non-null TEXT `zone_id` (`ZONE-01` through `ZONE-06`); Polygon or single-part MultiPolygon.
   - `unauthorized_fire_access_structures`: Polygon or MultiPolygon features for the regulated net-new structures, with non-null TEXT `zone_id` identifying the parent zone and non-null finite REAL `access_breach_m2` in square meters. Courtyard holes and structure exclusions follow the specification. Separate features must not duplicate footprint area. A zone without regulated buildings has no structure features.
2. **`zone_fire_access_audit.csv`** — UTF-8 without BOM, comma-delimited RFC 4180 CSV with one header and six unique zone rows. Use this exact column order:

   `zone_id,reconciled_zone_area_m2,encroachment_footprint_m2,access_breach_m2,min_aerial_clearance_m,mitigation_assessment_usd,access_status`

   The five numeric columns are finite, non-null values in square meters, square meters, square meters, meters, and USD respectively. Report to 0.01 precision as specified in the README; numerically equivalent decimal representations are acceptable. `access_status` is exactly `COMPLIANT`, `ACCESS_REVIEW`, or `CLEARANCE_ACTION`, according to README section 4.3. Use zero, not an empty cell, for zero quantities; clearance may be negative. All rows must agree with the submitted geometry and attributes within the specification's tolerances.

Row and feature order, FIDs, geometry-column names, ring orientation and starting vertices are unrestricted. Buildings may be grouped into a MultiPolygon or separated into features within their parent zone. Additional GeoPackage fields or metadata are acceptable, but do not substitute for the required layers and fields. LF or CRLF CSV line endings and ordinary CSV quoting are acceptable. No QGIS project, registered raster, report, or control-point file is required as a final deliverable.

The environment provides QGIS, PyQGIS, GDAL and Python GIS libraries, with **4 CPUs and 8 GiB RAM**. Desktop and scripted GIS workflows are both available; internet access is disabled. Use `/usr/bin/python3` for the system GIS Python libraries. Keep intermediate work outside `/home/user/output/`. Outputs may not contain symbolic links; copy every needed file into the output rather than linking to it.
