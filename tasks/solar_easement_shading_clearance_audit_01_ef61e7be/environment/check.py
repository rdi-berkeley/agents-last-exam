from qgis.core import Qgis, QgsApplication, QgsCoordinateReferenceSystem, QgsCoordinateTransform, QgsCoordinateTransformContext, QgsPointXY
from osgeo import gdal, osr
import os
import subprocess

assert os.getuid() != 0
application = QgsApplication([], False)
application.initQgis()
assert not any("solar-gdal" in path for path in osr.GetPROJSearchPaths())
projected = QgsCoordinateReferenceSystem("EPSG:32613")
geographic = QgsCoordinateReferenceSystem("EPSG:4326")
assert projected.isValid() and geographic.isValid()
transform = QgsCoordinateTransform(geographic, projected, QgsCoordinateTransformContext())
point = transform.transform(QgsPointXY(-105, 40))
assert abs(point.x() - 500000) < 0.001 and 4400000 < point.y() < 4500000
print("QGIS:", Qgis.QGIS_VERSION, "QGIS binding GDAL:", gdal.VersionInfo(), "native CRS transform:", point.x(), point.y(), flush=True)
assert Qgis.QGIS_VERSION_INT >= 34400, f"QGIS too old: {Qgis.QGIS_VERSION}"
subprocess.run(["/opt/solar-gdal/bin/python", "/opt/solar-standalone-check.py"], check=True)
assert not any("solar-gdal" in path for path in osr.GetPROJSearchPaths())
application.exitQgis()
