import shutil
from pathlib import Path

from qgis.core import QgsApplication, QgsCoordinateReferenceSystem, QgsProject, QgsVectorLayer


def main():
    destination = Path('/home/user/output')
    destination.mkdir(parents=True, exist_ok=True)
    for filename in ('spoor.gpkg', 'spoor.csv'):
        shutil.copyfile(Path('assets') / filename, destination / filename)
    application = QgsApplication([], False)
    application.initQgis()
    project = QgsProject.instance()
    project.setCrs(QgsCoordinateReferenceSystem('EPSG:28992'))
    layer = QgsVectorLayer(str(destination / 'spoor.gpkg') + '|layername=spoorbanen', 'spoorbanen', 'ogr')
    assert layer.isValid() and layer.startEditing()
    assert layer.rollBack()
    project.addMapLayer(layer)
    project.writeEntry('Paths', '/Absolute', False)
    project.setFileName(str(destination / 'project.qgz'))
    assert project.write()
    project.clear()
    application.exitQgis()


if __name__ == '__main__':
    main()
