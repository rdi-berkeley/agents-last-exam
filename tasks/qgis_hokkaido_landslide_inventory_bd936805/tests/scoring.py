import csv
import hashlib
import math
import numbers
from decimal import Decimal, InvalidOperation
from pathlib import Path
import re
import sqlite3
import stat

import fiona
import numpy as np
from pyproj import CRS, Transformer
import rasterio
from rasterio.features import rasterize
from scipy.optimize import linear_sum_assignment
from shapely import get_coordinates, make_valid
from shapely.errors import GEOSException
from shapely.geometry import MultiPolygon, shape
from shapely.ops import transform


LAYER = 'coseismic_landslides'
GRID = rasterio.transform.from_origin(575750, 4731750, 10, 10)
GRID_SHAPE = (150, 150)
MINIMUM_AREA = 10000
REFERENCE_HASHES = {
    'truth.gpkg': '85cdfc54e1ea8fed2465d8729b0a09e770cdc65a3a01af8f7e4fc9b5d8775d72',
    'study_area.gpkg': 'b9fa6bb2966e51ad34fa17270346ebfe253d7996287b20b27bcefd32d402759b',
}
INTEGER_TEXT = re.compile(r'^[+-]?[0-9]+$')


class CandidateUnreadable(ValueError):
    pass


def digest(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def regular_file(path):
    try:
        return stat.S_ISREG(Path(path).stat().st_mode)
    except FileNotFoundError:
        return False


def finite_number(value):
    return isinstance(value, numbers.Real) and not isinstance(value, bool) and math.isfinite(value)


def integer(value):
    if isinstance(value, numbers.Integral) and not isinstance(value, bool):
        return int(value)
    if finite_number(value) and float(value).is_integer():
        return int(value)
    return None


def eligible_object(area, status):
    return status == 'inside' and finite_number(area) and area >= MINIMUM_AREA


def area_agrees(value, expected):
    if not finite_number(expected):
        return False
    if not isinstance(value, Decimal):
        if not finite_number(value):
            return False
        value = Decimal(str(value))
    # Compare decimal bounds inclusively, retaining the full precision of CSV input.
    area = Decimal(str(expected))
    tolerance = max(Decimal(1), abs(area) / 1000)
    return value.is_finite() and area - tolerance <= value <= area + tolerance


def polygon_parts(geometry):
    if geometry is None or geometry.is_empty:
        return []
    if geometry.geom_type == 'Polygon':
        return [geometry]
    if geometry.geom_type in ('MultiPolygon', 'GeometryCollection'):
        return [part for child in geometry.geoms for part in polygon_parts(child)]
    return []


def raster_mask(geometry):
    parts = polygon_parts(geometry)
    if not parts:
        return np.zeros(GRID_SHAPE, dtype=bool)
    return rasterize([(part, 1) for part in parts], out_shape=GRID_SHAPE,
                     transform=GRID, all_touched=False, dtype='uint8').astype(bool)


def reproject(geometry, source, target):
    if source == target:
        return geometry
    return transform(Transformer.from_crs(source, target, always_xy=True).transform, geometry)


def boundary_status(geometry, study):
    if geometry is None or geometry.is_empty:
        return 'invalid'
    if not study.buffer(1.0).contains(geometry):
        return 'out_of_bounds'
    if geometry.boundary.distance(study.boundary) <= 1.0:
        return 'touching_boundary'
    return 'inside'


def load_reference(directory):
    directory = Path(directory)
    for filename, expected in REFERENCE_HASHES.items():
        if digest(directory / filename) != expected:
            raise RuntimeError('Protected reference integrity failure: ' + filename)
    with fiona.open(directory / 'study_area.gpkg', layer='study_area') as collection:
        study = shape(next(iter(collection))['geometry'])
    with fiona.open(directory / 'truth.gpkg', layer='truth') as collection:
        geometries = [shape(feature['geometry']) for feature in collection]
    if len(geometries) != 35 or not all(
            geometry.is_valid and study.contains(geometry)
            and eligible_object(geometry.area, boundary_status(geometry, study))
            for geometry in geometries):
        raise RuntimeError('Protected reference geometry contract failed')
    cache_path = directory / '_truth_masks.npz'
    masks = None
    if regular_file(cache_path):
        with np.load(cache_path, allow_pickle=False) as cache:
            if str(cache['truth_sha256'].item()) == REFERENCE_HASHES['truth.gpkg']:
                cached = cache['masks']
                if cached.shape == (35, *GRID_SHAPE):
                    masks = cached.astype(bool)
    if masks is None:
        masks = np.array([raster_mask(reproject(geometry, CRS.from_epsg(3100), CRS.from_epsg(32654))) for geometry in geometries])
    return study, masks


def overlap_column(reference_masks, candidate_mask):
    intersections = reference_masks[:, candidate_mask].sum(axis=1)
    denominators = np.maximum(reference_masks.sum(axis=(1, 2)), candidate_mask.sum())
    return np.divide(intersections, denominators, out=np.zeros(len(reference_masks)), where=denominators > 0)


def match_overlaps(overlaps):
    if overlaps.size == 0:
        return []
    allowed = overlaps >= 0.5
    costs = np.where(allowed, 1.0 - overlaps, 1e9)
    reference_indices, candidate_indices = linear_sum_assignment(costs)
    return [(int(reference), int(candidate), float(overlaps[reference, candidate]))
            for reference, candidate in zip(reference_indices, candidate_indices)
            if allowed[reference, candidate]]


def object_score(matches, delivered_count, reference_count):
    return 2.0 * matches / (delivered_count + reference_count) if delivered_count + reference_count else 0.0


def diagnose_driver_failure(path, error):
    pending = [error]
    visited = set()
    while pending:
        cause = pending.pop()
        if id(cause) in visited:
            continue
        visited.add(id(cause))
        if isinstance(cause, (OSError, MemoryError)):
            raise error
        pending.extend(parent for parent in (cause.__cause__, cause.__context__) if parent is not None)
    required_columns = {
        'gpkg_spatial_ref_sys': {'srs_name', 'srs_id', 'organization', 'organization_coordsys_id', 'definition'},
        'gpkg_contents': {'table_name', 'data_type', 'identifier', 'description', 'last_change', 'srs_id'},
        'gpkg_geometry_columns': {'table_name', 'column_name', 'geometry_type_name', 'srs_id', 'z', 'm'},
    }
    try:
        connection = sqlite3.connect(Path(path).resolve().as_uri() + '?mode=ro', uri=True)
        try:
            integrity = connection.execute('PRAGMA quick_check(1)').fetchall()
            if integrity != [('ok',)]:
                raise CandidateUnreadable('Candidate SQLite integrity check failed: ' + repr(integrity)) from error
            for table, required in required_columns.items():
                columns = {row[1] for row in connection.execute(f'PRAGMA table_info({table})')}
                if not required.issubset(columns):
                    raise CandidateUnreadable('Candidate lacks GeoPackage metadata: ' + table) from error
        finally:
            connection.close()
    except sqlite3.DatabaseError as diagnostic_error:
        code = getattr(diagnostic_error, 'sqlite_errorcode', 0) & 0xff
        if code in (sqlite3.SQLITE_NOTADB, sqlite3.SQLITE_CORRUPT):
            raise CandidateUnreadable('Candidate SQLite content is corrupt: ' + str(diagnostic_error)) from error
        raise
    raise RuntimeError('OGR inspection failed without confirmed candidate corruption') from error


def inspect_candidate(path, study, reference_masks):
    path = Path(path)
    if not regular_file(path):
        raise CandidateUnreadable('GeoPackage missing or not a regular file')
    with path.open('rb') as stream:
        stream.read(1)
    try:
        layers = fiona.listlayers(path)
        polygon_layers = []
        ordered_layers = [LAYER] + [name for name in layers if name != LAYER] if LAYER in layers else layers
        for name in ordered_layers:
            with fiona.open(path, layer=name) as collection:
                geometry_type = collection.schema['geometry']
                if any(kind in geometry_type for kind in ('Polygon', 'Surface')):
                    polygon_layers.append(name)
                    break
        if not polygon_layers:
            raise CandidateUnreadable('No polygon layer')
        selected = LAYER if LAYER in polygon_layers else polygon_layers[0]
        collection = fiona.open(path, layer=selected)
    except fiona.errors.DriverError as error:
        diagnose_driver_failure(path, error)
    with collection:
        schema = collection.schema['properties']
        fid_type = schema.get('fid', 'int64').split(':')[0]
        area_type = schema.get('area_m2', '').split(':')[0]
        declared = bool(collection.crs) and 'undefined' not in collection.crs_wkt.lower()
        source_crs = CRS.from_user_input(collection.crs) if declared else CRS.from_epsg(32654)
        features = []
        overlaps = []
        for feature in collection:
            properties = feature['properties']
            identifier = integer(properties['fid']) if 'fid' in schema else int(feature.id)
            area_value = properties.get('area_m2')
            geometry = shape(feature['geometry']) if feature['geometry'] is not None else None
            if geometry is not None and not np.isfinite(get_coordinates(geometry)).all():
                geometry = None
            valid = geometry is not None and not geometry.is_empty and geometry.is_valid
            native_area = reproject(geometry, source_crs, CRS.from_epsg(3100)).area if geometry is not None else None
            if geometry is not None and not geometry.is_valid:
                try:
                    geometry = make_valid(geometry)
                except GEOSException:
                    geometry = None
            geometry = MultiPolygon(polygon_parts(geometry)) if geometry is not None else None
            geometry_ref = reproject(geometry, source_crs, CRS.from_epsg(3100)) if geometry is not None else None
            area = geometry_ref.area if geometry_ref is not None and not geometry_ref.is_empty else None
            status = boundary_status(geometry_ref, study)
            if eligible_object(area, status):
                geometry_grid = reproject(geometry, source_crs, CRS.from_epsg(32654))
                overlaps.append(overlap_column(reference_masks, raster_mask(geometry_grid)))
            else:
                overlaps.append(np.zeros(len(reference_masks)))
            features.append({'fid': identifier, 'area': area, 'area_value': area_value,
                             'valid': valid, 'status': status,
                             'area_ok': area_agrees(area_value, native_area)})
        overlap_array = np.column_stack(overlaps) if overlaps else np.zeros((len(reference_masks), 0))
        crs_ok = declared and source_crs.to_epsg() == 3100
        return {'features': features, 'overlaps': overlap_array,
                'selected_layer': selected, 'layer_count': len(layers),
                'crs': source_crs.to_string() if declared else None, 'crs_ok': crs_ok,
                'fid_type_ok': fid_type in ('int', 'int32', 'int64'),
                'area_type_ok': area_type in ('float', 'float64', 'double')}


def delivery_conditions(candidate):
    features = candidate['features']
    identifiers = [feature['fid'] for feature in features]
    return {
        'nonempty': bool(features),
        'layer_name': candidate['selected_layer'] == LAYER,
        'crs': candidate['crs_ok'],
        'integer_unique_fid': bool(features) and candidate['fid_type_ok'] and
                              all(identifier is not None for identifier in identifiers) and
                              len(set(identifiers)) == len(identifiers),
        'real_finite_area': bool(features) and candidate['area_type_ok'] and
                            all(feature['area_ok'] for feature in features),
        'geometry_valid': bool(features) and
                          100 * sum(feature['valid'] for feature in features) >= 99 * len(features),
    }


def csv_consistency(path, features):
    if not regular_file(path):
        return {'ok': False, 'reason': 'CSV missing or not a regular file', 'rows': 0}
    expected = {feature['fid']: feature['area'] for feature in features}
    if not features or len(expected) != len(features) or None in expected or not all(finite_number(area) for area in expected.values()):
        return {'ok': False, 'reason': 'Layer lacks nonempty unique IDs and measurable areas', 'rows': 0}
    actual = {}
    rows = 0
    try:
        with Path(path).open(encoding='utf-8-sig', newline='') as stream:
            reader = csv.reader(stream, strict=True)
            header = next(reader, None)
            if header is None or [value.strip() for value in header] != ['fid', 'area_m2']:
                return {'ok': False, 'reason': 'Wrong CSV header', 'rows': 0}
            for row in reader:
                if not any(value.strip() for value in row):
                    continue
                rows += 1
                if len(row) != 2 or INTEGER_TEXT.fullmatch(row[0].strip()) is None:
                    return {'ok': False, 'reason': 'Malformed CSV row or noninteger fid', 'rows': rows}
                identifier = int(row[0])
                try:
                    area = Decimal(row[1])
                except InvalidOperation:
                    return {'ok': False, 'reason': 'Non-numeric area', 'rows': rows}
                if identifier in actual or not area.is_finite():
                    return {'ok': False, 'reason': 'Duplicate fid or non-finite area', 'rows': rows}
                actual[identifier] = area
    except (UnicodeDecodeError, csv.Error) as error:
        return {'ok': False, 'reason': 'Unreadable CSV content: ' + str(error), 'rows': rows}
    identifiers_ok = actual.keys() == expected.keys()
    areas_ok = identifiers_ok and all(area_agrees(actual[identifier], area) for identifier, area in expected.items())
    return {'ok': areas_ok, 'reason': 'Consistent by fid' if areas_ok else 'Identifier set or areas disagree', 'rows': rows}


def evaluate(output_directory, reference_directory, native_probe):
    study, reference_masks = load_reference(reference_directory)
    output_directory = Path(output_directory)
    try:
        candidate = inspect_candidate(output_directory / 'landslides.gpkg', study, reference_masks)
    except CandidateUnreadable as error:
        return {'scores': {'object_inventory': 0.0, 'native_reopen': 0.0, 'csv_consistency': 0.0},
                'reason': str(error), 'matched': 0, 'delivered': 0, 'reference_count': len(reference_masks)}
    features = candidate['features']
    matches = match_overlaps(candidate['overlaps'])
    conditions = delivery_conditions(candidate)
    native = native_probe(output_directory / 'landslides.gpkg')
    conditions['qgis_opens'] = native['opens']
    conditions['qgis_crs'] = native['crs'] == 'EPSG:3100'
    conditions['qgis_geometry'] = native['count'] > 0 and 100 * native['valid_count'] >= 99 * native['count']
    conditions['qgis_count'] = native['count'] == len(features)
    conditions['qgis_area'] = native['areas_ok']
    summary = csv_consistency(output_directory / 'inventory.csv', features)
    return {
        'scores': {'object_inventory': object_score(len(matches), len(features), len(reference_masks)),
                   'native_reopen': float(all(conditions.values())), 'csv_consistency': float(summary['ok'])},
        'matched': len(matches), 'delivered': len(features), 'reference_count': len(reference_masks),
        'precision': len(matches) / len(features) if features else 0.0,
        'recall': len(matches) / len(reference_masks),
        'matching': [{'reference_index': reference, 'fid': features[candidate_index]['fid'], 'overlap': overlap}
                     for reference, candidate_index, overlap in matches],
        'boundary_counts': {status: sum(feature['status'] == status for feature in features)
                            for status in ('inside', 'touching_boundary', 'out_of_bounds', 'invalid')},
        'subfloor_diagnostic': sum(finite_number(feature['area']) and feature['area'] < MINIMUM_AREA for feature in features),
        'native_conditions': conditions, 'native': native, 'summary': summary,
        'selected_layer': candidate['selected_layer'], 'crs': candidate['crs'],
        'layer_count_diagnostic': candidate['layer_count'],
    }
