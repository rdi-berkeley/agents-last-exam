#!/usr/bin/env bash
set -euo pipefail
/usr/bin/python3 -c 'from qgis.core import Qgis; from osgeo import gdal; print("QGIS", Qgis.QGIS_VERSION, "GDAL", gdal.VersionInfo())'
ogr2ogr -f GPKG -dsco VERSION=1.3 /home/user/output/reconciled_pipeline_audit.gpkg assets/reconciled_pipeline_audit.gpkg
cp assets/unit_integrity_audit.csv /home/user/output/unit_integrity_audit.csv
