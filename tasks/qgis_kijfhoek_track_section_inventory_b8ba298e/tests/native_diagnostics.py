from osgeo import gdal
from qgis.core import Qgis, QgsApplication


class NativeDiagnostics:
    def __init__(self, stage, subset=False, malformed_rows=False):
        self.stage = stage
        self.subset = subset
        self.malformed_rows = malformed_rows
        self.messages = []
        self.failure = None
        self.candidate_failure = False

    def observe(self, source, message, critical=False, environmental=False):
        text = str(message)
        lower = text.lower()
        if len(self.messages) < 32:
            self.messages.append({'source': source, 'message': text[:1000]})
        environmental = environmental or any(fragment in lower for fragment in (
            'out of memory', 'cannot allocate memory', 'disk i/o', 'input/output error',
            'permission denied', 'read-only file system', 'no space left', 'too many open files',
            'database is locked', 'database is busy', 'unable to open database file'))
        candidate_sql = self.subset and any(fragment in lower for fragment in (
            'no such column', 'no such table', 'syntax error'))
        candidate_geometry = self.malformed_rows and (
            'unable to read geometry' in lower or (any(fragment in lower for fragment in (
                'not enough data', 'corrupt', 'malformed', 'invalid wkb')) and any(
                    fragment in lower for fragment in ('geometry', 'wkb', 'deserialize'))))
        if environmental or (critical and not candidate_sql and not candidate_geometry):
            if self.failure is None:
                self.failure = source + ': ' + text[:1500]
        elif critical and candidate_sql:
            self.candidate_failure = True

    def gdal_message(self, level, code, message):
        self.observe('GDAL', message, level >= gdal.CE_Failure,
                     level >= gdal.CE_Failure and code in (
                         gdal.CPLE_OutOfMemory, gdal.CPLE_FileIO, gdal.CPLE_NoWriteAccess,
                         gdal.CPLE_UserInterrupt))

    def qgis_message(self, message, tag, level):
        self.observe('QGIS/' + tag, message, level == Qgis.Critical)

    def inspect_layer(self, layer):
        provider = layer.dataProvider()
        if provider is not None:
            for message in provider.errors():
                self.observe('provider', message, True)
        error = layer.error()
        if not error.isEmpty():
            self.observe('layer', error.message(), True)

    def require(self, success, detail):
        if not success:
            self.observe('status', detail, True)

    def __enter__(self):
        QgsApplication.messageLog().messageReceived.connect(self.qgis_message)
        gdal.PushErrorHandler(self.gdal_message)
        return self

    def __exit__(self, error_type, error, traceback):
        gdal.PopErrorHandler()
        QgsApplication.messageLog().messageReceived.disconnect(self.qgis_message)
        if self.failure is not None:
            raise RuntimeError(f'Native project {self.stage} inspection failed: {self.failure}') from error
        return False
