import shutil
from pathlib import Path

from osgeo import gdal
from qgis.core import Qgis, QgsApplication, QgsVectorLayer


def main():
    application = QgsApplication([], False)
    application.initQgis()
    assert Qgis.QGIS_VERSION_INT >= 34400
    assert int(gdal.VersionInfo()) >= 3080000
    source = Path('assets')
    output = Path('/home/user/output')
    output.mkdir(parents=True, exist_ok=True)
    for layer_name, count in [('reconciled_zones', 6), ('unauthorized_airspace_structures', 7)]:
        layer = QgsVectorLayer(str(source / 'reconciled_airspace_audit.gpkg') + '|layername=' + layer_name, layer_name, 'ogr')
        assert layer.isValid() and layer.featureCount() == count
        assert layer.crs().authid() == 'EPSG:32612'
        for feature in layer.getFeatures():
            assert feature.geometry().isGeosValid()
        del layer
    for filename in ['reconciled_airspace_audit.gpkg', 'zone_obstruction_audit.csv']:
        shutil.copyfile(source / filename, output / filename)
    print('QGIS', Qgis.QGIS_VERSION, 'GDAL', gdal.VersionInfo(), 'opened both delivered layers successfully')
    application.exitQgis()


if __name__ == '__main__':
    main()
