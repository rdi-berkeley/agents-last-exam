import subprocess
import sys
from pathlib import Path

from osgeo import gdal, ogr
from qgis.core import QgsApplication, QgsRasterLayer, QgsVectorLayer, Qgis


def main():
    application = QgsApplication([], False)
    application.initQgis()
    print("QGIS", Qgis.QGIS_VERSION, "GDAL", gdal.VersionInfo())
    assert Qgis.QGIS_VERSION_INT >= 34400
    subprocess.run(["/opt/gdal/bin/python", "-c", "from osgeo import gdal; assert int(gdal.VersionInfo()) >= 3080000; print('Standalone GDAL', gdal.VersionInfo())"], check=True)
    subprocess.run(["gdalinfo", "--version"], check=True)
    assert gdal.GetDriverByName("GTiff") is not None
    assert ogr.GetDriverByName("GPKG").TestCapability("CreateDataSource")
    if "--outputs" in sys.argv:
        directory = Path("/home/user/output")
        for layer_name in ("reconciled_zones", "unauthorized_row_structures"):
            layer = QgsVectorLayer(str(directory / "reconciled_highway_audit.gpkg") + "|layername=" + layer_name, layer_name, "ogr")
            assert layer.isValid(), layer_name
            assert layer.crs().authid() == "EPSG:32616"
            assert layer.featureCount() > 0
            print(layer_name, layer.featureCount())
    else:
        directory = Path("/home/user/input")
        for filename in ("corridor_recon_frame_raw.tif", "corridor_terrain_dtm_hae_ft.tif"):
            layer = QgsRasterLayer(str(directory / filename), filename)
            assert layer.isValid(), filename
            print(filename, layer.width(), layer.height(), layer.bandCount())
        for layer_name in ("corridor_zones", "permitted_row_structures", "highway_alignment_segments", "corridor_control_monuments"):
            layer = QgsVectorLayer(str(directory / "highway_corridor_baseline.gpkg") + "|layername=" + layer_name, layer_name, "ogr")
            assert layer.isValid(), layer_name
            print(layer_name, layer.featureCount())


if __name__ == "__main__":
    main()
