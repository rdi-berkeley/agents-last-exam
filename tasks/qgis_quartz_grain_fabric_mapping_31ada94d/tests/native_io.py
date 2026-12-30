from osgeo import gdal, ogr


class NativeInspectionError(RuntimeError):
    def __init__(self, message, diagnostics=()):
        super().__init__(message)
        self.diagnostics = tuple(diagnostics)


def native_call(operation, callback, nonnull=False):
    diagnostics = []

    def capture(error_class, error_number, message):
        diagnostics.append((error_class, error_number, message))

    gdal.ErrorReset()
    gdal.PushErrorHandler(capture)
    try:
        try:
            result = callback()
        except Exception as error:
            raise NativeInspectionError(
                f"{operation} raised {type(error).__name__}: {error}; GDAL/OGR: {diagnostics}",
                diagnostics,
            ) from error
        if any(error_class >= gdal.CE_Failure for error_class, _, _ in diagnostics):
            raise NativeInspectionError(f"{operation} failed; GDAL/OGR: {diagnostics}", diagnostics)
        if nonnull and result is None:
            raise NativeInspectionError(f"{operation} returned no result; GDAL/OGR: {diagnostics}", diagnostics)
        return result
    finally:
        gdal.PopErrorHandler()


def open_vector(path):
    return native_call(f"OGR open {path}", lambda: ogr.Open(str(path), 0), nonnull=True)


def vector_layer(package, name):
    return native_call(f"OGR layer {name}", lambda: package.GetLayerByName(name))


def ogr_features(layer):
    name = layer.GetName()
    expected = native_call(f"OGR count {name}", lambda: layer.GetFeatureCount(1))
    if expected < 0:
        raise NativeInspectionError(f"OGR could not establish the feature count for {name}")
    native_call(f"OGR reset {name}", layer.ResetReading)
    observed = 0
    while True:
        feature = native_call(f"OGR next feature {name}", layer.GetNextFeature)
        if feature is None:
            break
        observed += 1
        yield feature
    if expected >= 0 and observed != expected:
        raise NativeInspectionError(
            f"Incomplete OGR iteration for {name}: expected {expected}, read {observed}"
        )


def open_raster(path):
    return native_call(f"GDAL open {path}", lambda: gdal.Open(str(path)), nonnull=True)


def raster_array(dataset, index):
    band = native_call(f"GDAL band {index}", lambda: dataset.GetRasterBand(index), nonnull=True)
    array = native_call(f"GDAL RasterIO band {index}", band.ReadAsArray, nonnull=True)
    if array.shape != (dataset.RasterYSize, dataset.RasterXSize):
        raise NativeInspectionError(f"Incomplete raster band {index}: shape {array.shape}")
    return array


def qgis_details(subject):
    error = subject.error()
    message = error.message() if hasattr(error, "message") else str(error)
    provider = subject.dataProvider() if hasattr(subject, "dataProvider") else None
    errors = provider.errors() if provider is not None and hasattr(provider, "errors") else []
    return f"QGIS: {message}; provider: {errors}"


def qgis_success(operation, subject, callback):
    result = native_call(operation, callback)
    if not result:
        raise NativeInspectionError(f"{operation} failed; {qgis_details(subject)}")
    return result


def qgis_features(layer):
    provider = layer.dataProvider()
    provider.clearErrors()
    expected = native_call(f"QGIS count {layer.name()}", layer.featureCount)
    if expected < 0:
        raise NativeInspectionError(f"QGIS could not establish the feature count for {layer.name()}")
    iterator = native_call(f"QGIS iterator {layer.name()}", layer.getFeatures, nonnull=True)
    try:
        features = native_call(f"QGIS feature read {layer.name()}", lambda: list(iterator))
    finally:
        iterator.close()
    errors = provider.errors()
    if errors:
        raise NativeInspectionError(f"QGIS feature read failed for {layer.name()}: {errors}")
    if expected >= 0 and len(features) != expected:
        raise NativeInspectionError(
            f"Incomplete QGIS iteration for {layer.name()}: expected {expected}, read {len(features)}"
        )
    return features
