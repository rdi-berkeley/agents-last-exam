import os
from pathlib import Path
import subprocess

from osgeo import gdal
from qgis.core import Qgis, QgsApplication, QgsVectorLayer

application = QgsApplication([], False)
application.initQgis()
assert Qgis.QGIS_VERSION_INT >= 34400
subprocess.run(["/usr/bin/python3", "/opt/solar-environment-check.py"], check=True)
print("Environment:", Qgis.QGIS_VERSION, "QGIS GDAL binding:", gdal.VersionInfo())
for name in ("solar_corridor_frame_raw.tif", "corridor_terrain_dtm_hae_ft.tif"):
    raster = gdal.Open(str(Path("/home/user/input") / name))
    assert raster is not None
    print(name, raster.RasterXSize, raster.RasterYSize, raster.RasterCount)
    raster = None
for name in ("reconciled_zones", "unauthorized_shading_structures"):
    layer = QgsVectorLayer(f"assets/reconciled_solar_audit.gpkg|layername={name}", name, "ogr")
    assert layer.isValid() and layer.crs().authid() == "EPSG:32613"
    assert all(feature.geometry().isGeosValid() for feature in layer.getFeatures())
    print(name, layer.featureCount())
    del layer
assert not os.access("/home/user/input/README.md", os.W_OK)
application.exitQgis()
