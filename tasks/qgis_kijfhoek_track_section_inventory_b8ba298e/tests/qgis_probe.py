import sqlite3
import tempfile
import zipfile
import zlib
from pathlib import Path
from xml.etree import ElementTree

from osgeo import gdal, ogr, osr
from qgis.core import QgsProject, QgsProviderRegistry, QgsVectorLayer
from qgis.PyQt.QtXml import QDomDocument

from delivery import candidate_database_error
from native_diagnostics import NativeDiagnostics


def native_failure(messages):
    failures = [message for level, code, message in messages if level >= gdal.CE_Failure]
    environmental = [message for level, code, message in messages
                     if level >= gdal.CE_Failure and code in (
                         gdal.CPLE_OutOfMemory, gdal.CPLE_FileIO, gdal.CPLE_NoWriteAccess,
                         gdal.CPLE_UserInterrupt)]
    if environmental:
        raise RuntimeError('Native GeoPackage inspection failed: ' + '; '.join(environmental))
    candidate_errors = ('not a database', 'malformed', 'no such table', 'no such column',
                        'not recognized as a supported file format', 'not a valid geopackage',
                        'missing [', 'unhandled keyword', 'invalid wkt', 'failed to parse')
    if failures and not all(any(fragment in message.lower() for fragment in candidate_errors)
                            for message in failures):
        raise RuntimeError('Native GeoPackage inspection failed: ' + '; '.join(failures))


def probe_layer(gpkg_path):
    if gdal.GetDriverByName('GPKG') is None or QgsProviderRegistry.instance().providerMetadata('ogr') is None:
        raise RuntimeError('Verifier native GeoPackage driver is unavailable')
    with Path(gpkg_path).open('rb') as handle:
        handle.read(16)
    messages = []
    gdal.PushErrorHandler(lambda level, code, message: messages.append((level, code, message)))
    try:
        result = inspect_layer(gpkg_path)
    except RuntimeError as error:
        native_failure(messages)
        if not any(level >= gdal.CE_Failure for level, code, message in messages):
            raise
        return {'ok': False, 'reason': 'Unreadable native GeoPackage: ' + str(error)[:250]}
    finally:
        gdal.PopErrorHandler()
    native_failure(messages)
    return result


def stored_crs_matches(gpkg_path, expected):
    database = sqlite3.connect(Path(gpkg_path).resolve().as_uri() + '?mode=ro', uri=True)
    try:
        columns = {row[1] for row in database.execute('PRAGMA table_info(gpkg_spatial_ref_sys)')}
        names = ['definition'] + (['definition_12_063'] if 'definition_12_063' in columns else [])
        definitions = database.execute(
            'SELECT ' + ','.join('s.' + name for name in names)
            + ' FROM gpkg_spatial_ref_sys s JOIN gpkg_geometry_columns g ON s.srs_id=g.srs_id'
            + " WHERE g.table_name='spoorbanen'").fetchone()
        if definitions is None:
            return False
        for definition in definitions:
            if definition is None or str(definition).strip().lower() == 'undefined':
                continue
            crs = osr.SpatialReference()
            if crs.ImportFromWkt(str(definition)) != 0 or not crs.IsSame(expected):
                return False
        return True
    except sqlite3.DatabaseError as error:
        candidate_database_error(error)
        return False
    finally:
        database.close()


def inspect_layer(gpkg_path):
    dataset = gdal.OpenEx(str(gpkg_path), gdal.OF_VECTOR | gdal.OF_READONLY, allowed_drivers=['GPKG'])
    if dataset is None:
        raise RuntimeError('File cannot be opened by the native GeoPackage driver')
    layer = dataset.GetLayerByName('spoorbanen')
    if layer is None:
        return {'ok': False, 'reason': 'Native GeoPackage spoorbanen layer is missing'}
    expected = osr.SpatialReference()
    if expected.ImportFromEPSG(28992) != 0:
        raise RuntimeError('Verifier EPSG:28992 definition is unavailable')
    actual = layer.GetSpatialRef()
    if actual is None or not actual.IsSame(expected):
        return {'ok': False, 'reason': 'Native GeoPackage CRS is not EPSG:28992'}
    if not stored_crs_matches(gpkg_path, expected):
        return {'ok': False, 'reason': 'Stored GeoPackage CRS definition conflicts with EPSG:28992'}
    native = QgsVectorLayer(str(gpkg_path) + '|layername=spoorbanen', 'standalone-inventory', 'ogr')
    if not native.isValid():
        raise RuntimeError('Standalone GeoPackage layer cannot be opened in QGIS')
    if native.crs().authid() != 'EPSG:28992':
        return {'ok': False, 'reason': 'Standalone QGIS layer CRS is not EPSG:28992'}
    return {'ok': True, 'driver': dataset.GetDriver().ShortName, 'crs': native.crs().authid()}


def preflight():
    driver = ogr.GetDriverByName('GPKG')
    if driver is None:
        raise RuntimeError('Verifier native GeoPackage driver is unavailable')
    with tempfile.TemporaryDirectory(prefix='gpkg-toolchain-control-') as temporary:
        path = Path(temporary) / 'control.gpkg'
        dataset = driver.CreateDataSource(str(path))
        if dataset is None:
            raise RuntimeError('Verifier cannot create GeoPackage preflight fixture')
        crs = osr.SpatialReference()
        if crs.ImportFromEPSG(28992) != 0 or dataset.CreateLayer('spoorbanen', crs, ogr.wkbLineString) is None:
            raise RuntimeError('Verifier cannot create native EPSG:28992 layer')
        dataset = None
        result = probe_layer(path)
        if not result['ok']:
            raise RuntimeError('Verifier native GeoPackage preflight failed: ' + result['reason'])
        layer = QgsVectorLayer(str(path) + '|layername=spoorbanen', 'toolchain-control', 'ogr')
        if not layer.isValid() or not layer.startEditing() or not layer.rollBack():
            raise RuntimeError('Verifier native GeoPackage edit/rollback preflight failed')
        del layer


def scalar(value):
    if value is None or isinstance(value, (str, float, int, bool)):
        return value
    if hasattr(value, 'isNull') and value.isNull():
        return None
    return str(value)


def project_document(path):
    try:
        with zipfile.ZipFile(path) as archive:
            documents = [entry for entry in archive.infolist() if entry.filename.lower().endswith('.qgs')]
            for entry in documents:
                if entry.flag_bits & 1:
                    continue
                try:
                    with archive.open(entry) as handle:
                        document = ElementTree.parse(handle).getroot()
                except (ElementTree.ParseError, zipfile.BadZipFile, zlib.error):
                    continue
                if document.tag == 'qgis':
                    return document
    except (zipfile.BadZipFile, zlib.error):
        pass
    return None


def matching_source(source, project, gpkg_path):
    parts = source.split('|')
    resolved = project.pathResolver().readPath(parts[0])
    return Path(resolved).resolve() == Path(gpkg_path).resolve() and 'layername=spoorbanen' in parts[1:]


def subset_count(gpkg_path, subset):
    query = subset.strip().rstrip(';')
    if not query.upper().startswith(('SELECT ', 'SELECT\n', 'WITH ', 'WITH\n')):
        query = 'SELECT * FROM spoorbanen WHERE ' + query
    dataset = gdal.OpenEx(str(gpkg_path), gdal.OF_VECTOR | gdal.OF_READONLY, allowed_drivers=['GPKG'])
    if dataset is None:
        raise RuntimeError('Native subset count cannot open relocated GeoPackage')
    result = dataset.ExecuteSQL('SELECT COUNT(*) FROM (' + query + ')', dialect='SQLITE')
    if result is None:
        return None
    try:
        feature = result.GetNextFeature()
        if feature is None:
            raise RuntimeError('Native subset count did not return its aggregate row')
        count = feature.GetField(0)
        if not isinstance(count, int) or count < 0:
            raise RuntimeError('Native subset count is not a nonnegative integer')
        return count
    finally:
        dataset.ReleaseResultSet(result)


def probe(project_path, gpkg_path, expected_count, malformed_rows=frozenset()):
    document = project_document(project_path)
    result = {'read': False, 'crs': '', 'layers': [], 'diagnostics': []}
    if document is None:
        return {**result, 'reason': 'Confirmed corrupt or missing QGIS XML in project archive'}
    project = QgsProject()
    try:
        with NativeDiagnostics('read') as diagnostics:
            read = project.read(str(project_path), QgsProject.FlagDontResolveLayers)
            diagnostics.require(read, project.error() or 'Project read returned false for valid project XML')
        result.update(read=True, crs=project.crs().authid())
        result['diagnostics'].extend(diagnostics.messages)
        expected_layers = [element for element in document.findall('./projectlayers/maplayer')
                           if element.get('type') == 'vector' and element.findtext('provider') == 'ogr'
                           and matching_source(element.findtext('datasource', ''), project, gpkg_path)]
        metadata_layers = [layer for layer in project.mapLayers().values()
                           if isinstance(layer, QgsVectorLayer) and layer.providerType() == 'ogr'
                           and matching_source(layer.source(), project, gpkg_path)]
        if len(metadata_layers) < len(expected_layers):
            raise RuntimeError('Native project inspection omitted a declared inventory layer')
        candidates = []
        for metadata in metadata_layers:
            if metadata.readOnly() or metadata.crs().authid() != 'EPSG:28992':
                continue
            layer_id = metadata.id()
            layer_document = QDomDocument()
            parsed = layer_document.setContent(metadata.originalXmlProperties())
            if not (parsed[0] if isinstance(parsed, tuple) else parsed):
                raise RuntimeError('QGIS failed to preserve layer XML for native resolution')
            subset = (QgsProviderRegistry.instance().decodeUri('ogr', metadata.source()).get('subset', '')
                      or layer_document.documentElement().firstChildElement('subsetstring').text()).strip()
            filtered_count = None
            if subset:
                with NativeDiagnostics('validate subset', subset=True, malformed_rows=malformed_rows) as diagnostics:
                    filtered_count = subset_count(gpkg_path, subset)
                    if not diagnostics.candidate_failure:
                        diagnostics.require(filtered_count is not None, 'Native subset count is unavailable')
                result['diagnostics'] = (result['diagnostics'] + diagnostics.messages)[:32]
                if diagnostics.candidate_failure:
                    continue
            project.removeMapLayer(layer_id)
            with NativeDiagnostics('resolve layer', malformed_rows=malformed_rows) as diagnostics:
                resolved = project.readLayer(layer_document.documentElement())
                layer = project.mapLayers().get(layer_id)
                if layer is not None:
                    diagnostics.inspect_layer(layer)
                diagnostics.require(resolved and layer is not None and layer.isValid(),
                                    'Declared inventory layer could not be resolved')
            result['diagnostics'] = (result['diagnostics'] + diagnostics.messages)[:32]
            with NativeDiagnostics('feature count', malformed_rows=malformed_rows) as diagnostics:
                count = filtered_count if subset else layer.featureCount()
                diagnostics.inspect_layer(layer)
                diagnostics.require(count is not None and count >= 0, 'Native feature count is unavailable')
                diagnostics.require(subset or count == expected_count,
                                    'Unfiltered native feature count differs from independently decoded rows')
            result['diagnostics'] = (result['diagnostics'] + diagnostics.messages)[:32]
            candidates.append((count, layer))
        for count, layer in sorted(candidates, key=lambda candidate: (-candidate[0], candidate[1].id()))[:1]:
            fields = layer.fields().names()
            rows = []
            with NativeDiagnostics('iterate features', malformed_rows=malformed_rows) as diagnostics:
                for feature in layer.getFeatures():
                    native_geometry = feature.geometry()
                    diagnostics.require(not native_geometry.isEmpty() or feature.id() in malformed_rows,
                                        'Native geometry is missing from an independently readable row')
                    rows.append({'fid': feature.id(), 'sid': scalar(feature['sid']) if 'sid' in fields else None,
                                 'len_m': scalar(feature['len_m']) if 'len_m' in fields else None,
                                 'wkb': bytes(native_geometry.asWkb()).hex()})
                diagnostics.inspect_layer(layer)
                diagnostics.require(len(rows) == count and (layer.subsetString() or layer.featureCount() == count),
                                    'Native feature iteration is incomplete or inconsistent')
            result['diagnostics'] = (result['diagnostics'] + diagnostics.messages)[:32]
            with NativeDiagnostics('start edit', malformed_rows=malformed_rows) as diagnostics:
                editable = layer.startEditing()
                diagnostics.inspect_layer(layer)
                diagnostics.require(editable, 'Native edit start failed without a project readonly setting')
            result['diagnostics'] = (result['diagnostics'] + diagnostics.messages)[:32]
            with NativeDiagnostics('rollback', malformed_rows=malformed_rows) as diagnostics:
                rollback = layer.rollBack()
                diagnostics.inspect_layer(layer)
                diagnostics.require(rollback, 'Native no-change rollback failed')
            result['diagnostics'] = (result['diagnostics'] + diagnostics.messages)[:32]
            result['layers'].append({'source': layer.source(), 'provider': layer.providerType(),
                                     'crs': layer.crs().authid(), 'count': count,
                                     'readonly': layer.readOnly(), 'editable': bool(editable),
                                     'rollback': bool(rollback), 'rows': rows})
        return result
    finally:
        project.clear()
