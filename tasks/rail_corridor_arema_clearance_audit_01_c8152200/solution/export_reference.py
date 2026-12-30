from pathlib import Path
import shutil

from qgis.core import Qgis, QgsApplication, QgsProject, QgsVectorFileWriter, QgsVectorLayer


def export_layers(destination):
    for index, layer_name in enumerate(('reconciled_segments', 'unauthorized_rail_structures')):
        layer = QgsVectorLayer(f'assets/reconciled_rail_corridor_audit.gpkg|layername={layer_name}', layer_name, 'ogr')
        if not layer.isValid():
            raise RuntimeError(f'Cannot open protected reference layer {layer_name}')
        options = QgsVectorFileWriter.SaveVectorOptions()
        options.driverName = 'GPKG'
        options.layerName = layer_name
        options.fileEncoding = 'UTF-8'
        options.datasourceOptions = ['VERSION=1.3']
        options.actionOnExistingFile = (
            QgsVectorFileWriter.CreateOrOverwriteFile if index == 0
            else QgsVectorFileWriter.CreateOrOverwriteLayer
        )
        result = QgsVectorFileWriter.writeAsVectorFormatV3(
            layer, str(destination), QgsProject.instance().transformContext(), options
        )
        if result[0] != QgsVectorFileWriter.NoError:
            raise RuntimeError(f'QGIS export failed: {result}')
        del layer
        print(f'Exported {layer_name}', flush=True)


def main():
    application = QgsApplication([], False)
    application.initQgis()
    print(f'Initialized QGIS {Qgis.QGIS_VERSION}', flush=True)
    destination = Path('/home/user/output/reconciled_rail_corridor_audit.gpkg')
    destination.parent.mkdir(parents=True, exist_ok=True)
    export_layers(destination)
    shutil.copyfile('assets/segment_clearance_audit.csv', destination.parent / 'segment_clearance_audit.csv')
    application.exitQgis()
    print('QGIS shutdown complete', flush=True)


if __name__ == '__main__':
    main()
