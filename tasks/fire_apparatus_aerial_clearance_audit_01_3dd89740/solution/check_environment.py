from pathlib import Path

from osgeo import gdal
from qgis.core import QgsApplication, QgsVectorLayer, Qgis


application = QgsApplication([], False)
application.initQgis()
assert Qgis.QGIS_VERSION_INT >= 32800, Qgis.QGIS_VERSION
for layer_name, expected_count in (
    ("reconciled_zones", 6),
    ("unauthorized_fire_access_structures", None),
):
    layer = QgsVectorLayer(
        f"{Path('assets/reconciled_fire_access_audit.gpkg').resolve()}|layername={layer_name}",
        layer_name,
        "ogr",
    )
    assert layer.isValid(), layer_name
    assert layer.crs().authid() == "EPSG:32618"
    assert layer.featureCount() == expected_count if expected_count else layer.featureCount() > 0
    assert all(feature.geometry().isGeosValid() for feature in layer.getFeatures())
    del layer
for name, dimensions in (
    ("fire_access_corridor_frame_raw.tif", (1520, 1320, 4)),
    ("corridor_terrain_dtm_hae_ft.tif", (1080, 960, 1)),
):
    raster = gdal.Open(str(Path('/home/user/input') / name))
    assert raster is not None
    assert (raster.RasterXSize, raster.RasterYSize, raster.RasterCount) == dimensions
    raster = None
print(f"QGIS {Qgis.QGIS_VERSION}: reference polygons and baseline rasters open successfully")
application.exitQgis()
