import csv
import hashlib
import importlib.util
import json
import math
import sqlite3
import struct
import sys
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import rasterio
import shapely
from shapely import Polygon, STRtree
from shapely.errors import GEOSException

from inventory import output_inventory_errors
from spatial import local_boundary_alignment


WEIGHTS = {
    'B01': 3, 'B02': 3, 'B03': 2,
    'C01': 5, 'C02': 5, 'C03': 5, 'C04': 5,
    'C05': 4, 'C06': 4, 'C07': 4, 'C08': 4,
    'C09': 4, 'C10': 4, 'C11': 4, 'C12': 4,
    'T01': 4, 'T02': 4, 'T03': 4, 'T04': 4,
    'T05': 4, 'T06': 4, 'T07': 4,
    'P01': 4, 'P02': 3, 'P03': 3, 'P04': 2,
}
DELIVERY_WEIGHT = 1
AGGREGATE_WEIGHTS = dict(WEIGHTS, delivery_contract=DELIVERY_WEIGHT)
COMPLETION_ITEMS = tuple(name for name in WEIGHTS if name not in ('C01', 'C02', 'C03', 'C04', 'C12'))
ZONES = tuple(f'ZONE-{number:02d}' for number in range(1, 7))
CORE_ZONES = ('ZONE-01', 'ZONE-03', 'ZONE-04', 'ZONE-06')
HEADER = ['zone_id', 'reconciled_zone_area_m2', 'encroachment_footprint_m2',
          'brl_breach_m2', 'min_part77_clearance_m', 'mitigation_assessment_usd', 'airspace_status']
FIELDS = ('zone_area', 'enc_area', 'brl_breach', 'min_clr', 'assess_usd')
LAYERS = ('reconciled_zones', 'unauthorized_airspace_structures')


class CandidateInvalid(ValueError):
    pass


@dataclass
class Feature:
    zone_id: object
    breach: object
    geometry: object


def file_present(path):
    try:
        return path.stat().st_size > 0 and path.is_file()
    except (FileNotFoundError, NotADirectoryError):
        return False


def digest(path):
    hasher = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            hasher.update(block)
    return hasher.hexdigest()


def integrity(directory, expected):
    return {
        name: file_present(directory / name)
        and (directory / name).stat().st_size == size
        and digest(directory / name) == checksum
        for name, (size, checksum) in expected.items()
    }


def quote_identifier(name):
    return '"' + name.replace('"', '""') + '"'


def read_package(path, layers=LAYERS):
    if not file_present(path):
        raise CandidateInvalid('GeoPackage absent or empty')
    try:
        with sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True) as database:
            database.execute('PRAGMA query_only=ON')
            database.execute('PRAGMA trusted_schema=OFF')
            if database.execute('PRAGMA integrity_check').fetchone() != ('ok',):
                raise CandidateInvalid('SQLite integrity_check failed')
            if database.execute('PRAGMA application_id').fetchone()[0] != 0x47504B47:
                raise CandidateInvalid('Not a GeoPackage application ID')
            if database.execute('PRAGMA user_version').fetchone()[0] != 10300:
                raise CandidateInvalid('GeoPackage must declare version 1.3')
            tables = {row[0] for row in database.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if not {'gpkg_contents', 'gpkg_geometry_columns', 'gpkg_spatial_ref_sys'}.issubset(tables):
                raise CandidateInvalid('Missing standard GeoPackage metadata')
            packages = {}
            srs_fields = {row[1] for row in database.execute('PRAGMA table_info(gpkg_spatial_ref_sys)')}
            # A defined WKT2 takes precedence under the optional GeoPackage CRS WKT extension.
            wkt = ("COALESCE(NULLIF(definition_12_063, 'undefined'), definition)"
                   if 'definition_12_063' in srs_fields else "definition")
            for layer in layers:
                content = database.execute('SELECT data_type,srs_id FROM gpkg_contents WHERE table_name=?', (layer,)).fetchall()
                registration = database.execute('SELECT column_name,geometry_type_name,srs_id,z,m FROM gpkg_geometry_columns WHERE table_name=?', (layer,)).fetchall()
                if layer not in tables or len(content) != 1 or content[0][0] != 'features':
                    raise CandidateInvalid('Missing or incorrect feature registration: ' + layer)
                if len(registration) != 1:
                    raise CandidateInvalid('Missing geometry registration: ' + layer)
                column, kind, srid, z_flag, m_flag = registration[0]
                # GeoPackage 1.3 §1.1.2. The local key need not equal the EPSG code.
                if srid in (-1, 0, 4326) or srid != content[0][1]:
                    raise CandidateInvalid('Incorrect or inconsistent feature SRS: ' + layer)
                records = database.execute(
                    f'SELECT organization, organization_coordsys_id, {wkt} '
                    'FROM gpkg_spatial_ref_sys WHERE srs_id=?', (srid,)).fetchall()
                if len(records) != 1 or str(records[0][0]).upper() != 'EPSG' or records[0][1] != 32612:
                    raise CandidateInvalid('Missing EPSG:32612 spatial reference')
                try:
                    definition = rasterio.crs.CRS.from_wkt(records[0][2])
                except (TypeError, ValueError, rasterio.errors.CRSError) as error:
                    raise CandidateInvalid('Invalid coordinate system definition') from error
                if definition != rasterio.crs.CRS.from_epsg(32612):
                    raise CandidateInvalid('Coordinate system definition differs from EPSG:32612')
                if not isinstance(kind, str) or kind.upper() not in ('POLYGON', 'MULTIPOLYGON', 'GEOMETRY'):
                    raise CandidateInvalid('Required polygon layer CRS/type incorrect: ' + layer)
                schema = {row[1]: row[2].upper() for row in database.execute('PRAGMA table_info(' + quote_identifier(layer) + ')')}
                if column not in schema:
                    raise CandidateInvalid('Geometry column absent: ' + layer)
                selected = [quote_identifier(column)]
                selected += [quote_identifier(field) if field in schema else 'NULL' for field in ('zone_id', 'brl_breach_m2')]
                rows = database.execute('SELECT ' + ','.join(selected) + ' FROM ' + quote_identifier(layer)).fetchall()
                packages[layer] = {'rows': rows, 'schema': schema, 'srs_id': srid, 'z': z_flag, 'm': m_flag, 'kind': kind.upper()}
            return packages
    except sqlite3.DatabaseError as error:
        primary_code = getattr(error, 'sqlite_errorcode', -1) & 255
        if primary_code in (sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_NOTADB, sqlite3.SQLITE_ERROR, sqlite3.SQLITE_SCHEMA):
            raise CandidateInvalid('Invalid candidate SQLite/GeoPackage: ' + str(error)) from error
        raise


def decode_geometry(blob, srs_id=32612):
    if not isinstance(blob, bytes) or len(blob) < 9 or blob[:2] != b'GP' or blob[2] != 0:
        raise CandidateInvalid('Invalid GeoPackage geometry header')
    flags = blob[3]
    envelope = (flags >> 1) & 7
    if envelope > 4 or flags & 0b11110000:
        raise CandidateInvalid('Empty, extended, reserved, or invalid geometry encoding')
    endian = '<' if flags & 1 else '>'
    if struct.unpack_from(endian + 'i', blob, 4)[0] != srs_id:
        raise CandidateInvalid('Geometry SRS differs from its layer')
    offset = 8 + (0, 32, 48, 48, 64)[envelope]
    if len(blob) <= offset:
        raise CandidateInvalid('Truncated geometry')
    try:
        geometry = shapely.from_wkb(blob[offset:])
    except GEOSException as error:
        raise CandidateInvalid('Unreadable WKB: ' + str(error)) from error
    if geometry.geom_type not in ('Polygon', 'MultiPolygon') or geometry.is_empty:
        raise CandidateInvalid('Nonpolygon or empty geometry')
    coordinates = shapely.get_coordinates(geometry, include_z=bool(shapely.has_z(geometry)), include_m=bool(shapely.has_m(geometry)))
    if not np.isfinite(coordinates).all() or not geometry.is_valid:
        raise CandidateInvalid('Invalid polygon: ' + shapely.is_valid_reason(geometry))
    components = [geometry] if geometry.geom_type == 'Polygon' else geometry.geoms
    for component in components:
        holes = [Polygon(ring) for ring in component.interiors]
        if holes:
            shell = Polygon(component.exterior)
            if not all(shapely.contains_properly(shell, hole) for hole in holes):
                raise CandidateInvalid('Holes must lie strictly inside their exterior shell')
            tree = STRtree(holes)
            if any(any(other > index for other in tree.query(hole, predicate='intersects')) for index, hole in enumerate(holes)):
                raise CandidateInvalid('Holes must be mutually disjoint')
    return geometry


def finite_number(value):
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (ValueError, TypeError):
        return None
    return number if math.isfinite(number) else None


def parse_features(package, bounds=True):
    parsed = {}
    for layer, data in package.items():
        features = []
        for blob, zone_id, breach in data['rows']:
            geometry = decode_geometry(blob, data['srs_id'])
            if bounds:
                west, south, east, north = geometry.bounds
                if west < 414540 or east > 415210 or south < 3719560 or north > 3720275:
                    raise CandidateInvalid('Geometry outside study bounds')
            features.append(Feature(zone_id, breach, geometry))
        parsed[layer] = features
    return parsed


def read_csv(path):
    if not file_present(path):
        raise CandidateInvalid('CSV absent or empty')
    csv.field_size_limit(sys.maxsize)
    try:
        with path.open('r', encoding='utf-8', newline='') as stream:
            reader = csv.reader(stream, strict=True)
            if next(reader, None) != HEADER:
                raise CandidateInvalid('CSV header/encoding mismatch')
            result = {}
            for row in reader:
                if not row:
                    continue
                if len(row) != 7 or row[0] not in ZONES or row[0] in result:
                    raise CandidateInvalid('Invalid/duplicate CSV zone or column count')
                numbers = [finite_number(value) for value in row[1:6]]
                if any(value is None for value in numbers):
                    raise CandidateInvalid('Nonfinite or nonnumeric CSV field')
                if any(numbers[index] < 0 for index in (0, 1, 2, 4)):
                    raise CandidateInvalid('CSV area/assessment must be nonnegative')
                if row[6] not in ('COMPLIANT', 'OBSTRUCTION_ACTION', 'ZONING_REVIEW'):
                    raise CandidateInvalid('Invalid CSV airspace_status token')
                result[row[0]] = dict(zip(FIELDS, numbers)) | {'status': row[6]}
            if set(result) != set(ZONES):
                raise CandidateInvalid('CSV must contain all six zones')
            return result
    except (UnicodeDecodeError, csv.Error) as error:
        raise CandidateInvalid('Malformed UTF-8 CSV: ' + str(error)) from error


def combined(geometries):
    return shapely.union_all(list(geometries))


def pair_overlap(geometries):
    if len(geometries) < 2:
        return 0.0
    tree = STRtree(geometries)
    total = 0.0
    for index, geometry in enumerate(geometries):
        neighbors = tree.query(geometry, predicate='intersects')
        total += sum(geometry.intersection(geometries[int(other)]).area for other in neighbors if other > index)
    return float(total)


def iou(candidate, expected):
    if candidate.is_empty:
        return 0.0
    intersection = candidate.intersection(expected).area
    ratio = float(intersection / (candidate.area + expected.area - intersection))
    # Equivalent boundaries can overshoot 1 by a few floating-point units.
    return 1.0 if 1.0 < ratio <= 1.0 + 1e-10 else ratio


def checked_score(value):
    score = float(value)
    if not math.isfinite(score) or not 0.0 <= score <= 1.0:
        raise ValueError(f'Invalid verifier score: {value!r}')
    return score


def error_score(error, full_credit, zero_credit=None):
    zero_credit = 2.0 * full_credit if zero_credit is None else zero_credit
    if not all(math.isfinite(value) for value in (error, full_credit, zero_credit)):
        raise ValueError('Nonfinite verifier error or scoring boundary')
    if error < 0 or not 0 <= full_credit < zero_credit:
        raise ValueError('Invalid verifier error or scoring boundary')
    if error <= full_credit:
        return 1.0
    if error >= zero_credit:
        return 0.0
    return checked_score((zero_credit - error) / (zero_credit - full_credit))


def agreement_score(value, expected, tolerance):
    if not math.isfinite(value) or not math.isfinite(expected):
        raise ValueError('Nonfinite verifier comparison operand')
    error = abs(value - expected)
    if math.isinf(error):
        return error_score(sys.float_info.max, tolerance)
    return error_score(error, tolerance)


def mean_score(values):
    scores = [checked_score(value) for value in values]
    if not scores:
        raise ValueError('Cannot average empty verifier scores')
    return checked_score(math.fsum(scores) / len(scores))


def delineation_score(value):
    checked_score(value)
    return error_score(1.0 - value, 0.15 + 1e-10, 0.29)


def spatial_quality_ok(mean_iou, mean_offset):
    return mean_iou >= 0.78 - 1e-10 and mean_offset <= 1.00 + 1e-8


def completion_checks(satisfied, delivery, vetoes):
    return {
        **{name: satisfied[name] for name in COMPLETION_ITEMS},
        'delivery_contract': bool(delivery),
        'primary_valid': 'V1' not in vetoes,
        'spatial_quality': not vetoes,
    }


def part77(easting, northing):
    direction_east, direction_north = 184.0, 200.4
    length = math.hypot(direction_east, direction_north)
    unit_east, unit_north = direction_east / length, direction_north / length
    relative_east, relative_north = easting - 414658.2, northing - 3719816.8
    forward = relative_east * unit_east + relative_north * unit_north
    lateral = np.abs(relative_east * unit_north - relative_north * unit_east)
    primary = 440.50 + 0.0110 * forward + np.maximum(0.0, lateral - 152.40) / 7.0
    approach = 440.50 - forward / 34.0 + np.maximum(0.0, lateral - (152.40 - 0.15 * forward)) / 7.0
    return np.minimum(np.where(forward >= 0.0, primary, approach), 486.22)


def assessment(area, breach, clearance):
    if area <= 0:
        return 0.0, 'COMPLIANT'
    deficit = max(0.0, 10.0 - clearance)
    fee = 18.0 * area + 45.0 * breach + 12000.0 * min(5.0, deficit) + 22000.0 * max(0.0, deficit - 5.0)
    return finite_number(fee), 'OBSTRUCTION_ACTION' if deficit > 0 or breach > 0 else 'ZONING_REVIEW'


class Reference:
    def __init__(self, assets):
        assets = Path(assets)
        specification = importlib.util.spec_from_file_location('expert_reference', assets / 'expert_grade.py')
        expert = importlib.util.module_from_spec(specification)
        specification.loader.exec_module(expert)
        self.hashes = dict(expert.EXPECTED_INPUT_SHA256)
        staged_readme = json.loads((assets / 'staged_readme_integrity.json').read_text())
        self.hashes['README.md'] = (staged_readme['size'], staged_readme['sha256'])
        if not all(integrity(assets / 'input', self.hashes).values()):
            raise RuntimeError('Protected baseline missing or modified')
        self.table = read_csv(assets / 'zone_obstruction_audit.csv')
        reference = parse_features(read_package(assets / 'reconciled_airspace_audit.gpkg'))
        self.zones = {feature.zone_id: feature.geometry for feature in reference[LAYERS[0]]}
        self.structures = {
            zone: combined(feature.geometry for feature in reference[LAYERS[1]] if feature.zone_id == zone)
            for zone in ZONES
        }
        for zone in ZONES:
            if self.table[zone] != expert.EXPECTED_ZONE_TABLE[zone]:
                raise RuntimeError('Supplied CSV and expert table differ: ' + zone)
            if not self.zones[zone].equals(Polygon(expert.EXPECTED_ZONE_RINGS[zone])):
                raise RuntimeError('Supplied reference zone and expert geometry differ: ' + zone)
        self.outer = Polygon(expert.OUTER_STUDY_RING)
        self.canopies = [Polygon(ring) for ring in expert.SHADE_CANOPY_RINGS]
        self.aprons = [Polygon(ring) for ring in expert.APRON_AND_PAD_RINGS]
        self.shadows = [Polygon(ring) for ring in expert.EAST_SHADOW_RINGS]
        for geometry in self.canopies + self.aprons + self.shadows + [self.outer]:
            if not geometry.is_valid:
                raise RuntimeError('Protected mask is invalid')
        baseline = parse_features(read_package(assets / 'input/airport_airspace_baseline.gpkg', ('permitted_airport_structures', 'brl_rpz_buffers')), bounds=False)
        self.permitted = combined(feature.geometry for feature in baseline['permitted_airport_structures'])
        self.brl = combined(feature.geometry for feature in baseline['brl_rpz_buffers'])
        with rasterio.open(assets / 'input/airspace_terrain_dtm_ngvd29_ft.tif') as dataset:
            if dataset.crs.to_epsg() != 32612 or dataset.shape != (840, 960):
                raise RuntimeError('Unexpected protected DTM grid')
            elevation = dataset.read(1).astype(np.float64)
            rows, columns = np.indices(elevation.shape)
            self.easting, self.northing = dataset.transform * (columns + 0.5, rows + 0.5)
            if not np.isfinite(elevation).all():
                raise RuntimeError('Protected DTM contains missing elevations')
            self.ground_clearance = part77(self.easting, self.northing) - (elevation * (1200.0 / 3937.0) + 0.67)

    def clearance(self, geometry, height):
        if geometry.is_empty:
            return None
        selected = shapely.contains_xy(geometry, self.easting, self.northing)
        if not selected.any():
            return None
        return float(self.ground_clearance[selected].min() - height)


def evaluate(output, input_directory, reference):
    output, input_directory = Path(output), Path(input_directory)
    inventory_errors = output_inventory_errors(output)
    scores = {name: 0.0 for name in WEIGHTS}
    satisfied = {name: False for name in WEIGHTS}
    details = {}

    def record(name, decision, evidence, acceptable=None):
        if acceptable is None:
            if not isinstance(decision, bool):
                raise ValueError('Numeric reward needs a separate acceptance predicate: ' + name)
            acceptable = decision
        if not isinstance(acceptable, bool):
            raise ValueError('Acceptance predicate must be boolean: ' + name)
        scores[name] = checked_score(decision)
        satisfied[name] = acceptable
        details[name] = evidence

    preserved = integrity(input_directory, reference.hashes)
    record('P01', all(preserved.values()), preserved)
    package = None
    try:
        package = read_package(output / 'reconciled_airspace_audit.gpkg')
        record('B01', True, 'GeoPackage 1.3, integrity, metadata, EPSG:32612 polygon layers')
    except CandidateInvalid as error:
        record('B01', False, str(error))
    table = None
    try:
        table = read_csv(output / 'zone_obstruction_audit.csv')
        record('B02', True, 'Six unique zones, exact header, finite numeric fields, UTF-8 CSV')
    except CandidateInvalid as error:
        record('B02', False, str(error))
    zones = {}
    structures = []
    geometry_ok = False
    zones_ok = False
    if package is not None:
        try:
            zone_features = parse_features({LAYERS[0]: package[LAYERS[0]]})[LAYERS[0]]
            if len(zone_features) != 6 or {feature.zone_id for feature in zone_features} != set(ZONES):
                raise CandidateInvalid('Expected six unique zones')
            zones = {feature.zone_id: feature.geometry for feature in zone_features}
            zones_ok = True
            structures = parse_features({LAYERS[1]: package[LAYERS[1]]})[LAYERS[1]]
            if not structures:
                raise CandidateInvalid('No structure features')
            overlap = pair_overlap([feature.geometry for feature in structures])
            if overlap > 0.05 + 1e-8:
                raise CandidateInvalid(f'Structure pairwise overlap {overlap:.6f} exceeds 0.05 m2')
            geometry_ok = True
            record('B03', True, {'structure_overlap_m2': overlap, 'features': len(structures)})
        except CandidateInvalid as error:
            record('B03', False, str(error))
    else:
        record('B03', False, 'No valid GeoPackage metadata')
    grouped = {zone: [] for zone in ZONES}
    for feature in structures:
        if feature.zone_id in grouped:
            grouped[feature.zone_id].append(feature)
    building_unions = {zone: combined(feature.geometry for feature in grouped[zone]) for zone in ZONES} if geometry_ok else {}
    ious = {zone: iou(building_unions[zone], reference.structures[zone]) if geometry_ok else 0.0 for zone in CORE_ZONES}
    offsets = {
        zone: float(building_unions[zone].centroid.distance(reference.structures[zone].centroid))
        if geometry_ok and not building_unions[zone].is_empty else 1000000.0
        for zone in CORE_ZONES
    }
    mean_iou = sum(ious.values()) / 4
    mean_offset = sum(offsets.values()) / 4
    building_alignment = {
        zone: local_boundary_alignment(building_unions[zone], reference.structures[zone]) for zone in CORE_ZONES
    } if geometry_ok else {}
    veto1 = package is None or table is None or not geometry_ok
    veto2 = (not geometry_ok or not spatial_quality_ok(mean_iou, mean_offset)
             or not all(values['aligned'] for values in building_alignment.values()))
    for index, zone in enumerate(CORE_ZONES, start=1):
        value = ious[zone]
        record(f'C{index:02d}', delineation_score(value), {'zone': zone, 'iou': value}, value >= 0.85 - 1e-10)
    breach_sums = {}
    null_breaches = {}
    dynamic_breach = {}
    feature_breaches_ok = {}
    feature_breach_scores = {}
    for zone in ZONES:
        numbers = [finite_number(feature.breach) for feature in grouped[zone]]
        null_breaches[zone] = any(number is None for number in numbers)
        breach_sums[zone] = finite_number(sum(number for number in numbers if number is not None))
        null_breaches[zone] = null_breaches[zone] or breach_sums[zone] is None
        dynamic_breach[zone] = float(sum(feature.geometry.intersection(reference.brl).area for feature in grouped[zone])) if geometry_ok else None
        feature_breaches_ok[zone] = geometry_ok and all(
            number is not None and number >= 0
            and abs(number - feature.geometry.intersection(reference.brl).area) <= 1.0 + 1e-8
            for feature, number in zip(grouped[zone], numbers)
        )
        feature_breach_scores[zone] = min((
            agreement_score(number, feature.geometry.intersection(reference.brl).area, 1.0 + 1e-8)
            if number is not None and number >= 0 else 0.0
            for feature, number in zip(grouped[zone], numbers)
        ), default=1.0) if geometry_ok else 0.0
    for index, zone in enumerate(CORE_ZONES, start=5):
        tolerance = 2.0 if reference.table[zone]['brl_breach'] == 0 else 35.0
        valid = geometry_ok and bool(grouped[zone]) and not null_breaches[zone]
        valid = valid and abs(breach_sums[zone] - reference.table[zone]['brl_breach']) <= tolerance
        valid = valid and abs(breach_sums[zone] - dynamic_breach[zone]) <= 1.0 + 1e-8
        valid = valid and feature_breaches_ok[zone]
        quality = min(
            agreement_score(breach_sums[zone], reference.table[zone]['brl_breach'], tolerance),
            agreement_score(breach_sums[zone], dynamic_breach[zone], 1.0 + 1e-8),
            feature_breach_scores[zone],
        ) if geometry_ok and grouped[zone] and not null_breaches[zone] else 0.0
        record(f'C{index:02d}', quality, {'zone': zone, 'reported_sum': breach_sums[zone], 'geometry_sum': dynamic_breach[zone], 'null': null_breaches[zone], 'per_feature_ok': feature_breaches_ok[zone]}, valid)
    all_buildings = combined(feature.geometry for feature in structures) if geometry_ok else None
    if geometry_ok:
        canopy = sum(all_buildings.intersection(mask).area for mask in reference.canopies)
        excluded = combined(reference.aprons + [reference.zones['ZONE-02'], reference.zones['ZONE-05']])
        apron = all_buildings.intersection(excluded).area
        shadow = sum(all_buildings.intersection(mask).area for mask in reference.shadows)
        record('C09', error_score(canopy, 2.0), {'canopy_overlap_m2': canopy}, canopy <= 2.0)
        record('C10', error_score(apron, 2.0), {'excluded_infrastructure_overlap_m2': apron}, apron <= 2.0)
        record('C11', error_score(shadow, 8.0), {'wall_shadow_overlap_m2': shadow}, shadow <= 8.0)
    local_quality = min(values['score'] for values in building_alignment.values()) if geometry_ok else 0.0
    record('C12', min(error_score(mean_offset, 0.70 + 1e-8, 1.30), local_quality) if geometry_ok else 0.0,
           {'mean_centroid_offset_m': mean_offset, 'by_zone': offsets, 'local_boundary_alignment': building_alignment},
           geometry_ok and mean_offset <= 0.70 + 1e-8 and all(values['aligned'] for values in building_alignment.values()))
    if zones_ok:
        overlap = pair_overlap(list(zones.values()))
        zone_union = combined(zones.values())
        gap = reference.outer.difference(zone_union).area
        spill = zone_union.difference(reference.outer).area
        zone_ious = {zone: iou(zones[zone], reference.zones[zone]) for zone in ZONES}
        zone_alignment = {zone: local_boundary_alignment(zones[zone], reference.zones[zone]) for zone in ZONES}
        record('T01', error_score(overlap, 0.50 + 1e-8), {'pairwise_zone_overlap_m2': overlap}, overlap <= 0.50 + 1e-8)
        quality = min(error_score(gap, 0.50 + 1e-8), error_score(spill, 2.0 + 1e-8),
                      error_score(1.0 - min(zone_ious.values()), 1.0 - 0.985))
        record('T02', min(quality, min(values['score'] for values in zone_alignment.values())),
               {'gap_m2': gap, 'spill_m2': spill, 'zone_ious': zone_ious, 'local_boundary_alignment': zone_alignment},
               gap <= 0.50 + 1e-8 and spill <= 2.0 + 1e-8 and min(zone_ious.values()) >= 0.985
               and all(values['aligned'] for values in zone_alignment.values()))
    if table is not None:
        record('T03', mean_score(agreement_score(table[zone]['zone_area'], reference.table[zone]['zone_area'], 450) for zone in ZONES),
               {zone: table[zone]['zone_area'] for zone in ZONES},
               all(abs(table[zone]['zone_area'] - reference.table[zone]['zone_area']) <= 450 for zone in ZONES))
        record('T04', mean_score(agreement_score(table[zone]['enc_area'], reference.table[zone]['enc_area'],
                                               1 if reference.table[zone]['enc_area'] == 0 else 50) for zone in ZONES),
               {zone: table[zone]['enc_area'] for zone in ZONES},
               all(abs(table[zone]['enc_area'] - reference.table[zone]['enc_area']) <= (1 if reference.table[zone]['enc_area'] == 0 else 50) for zone in ZONES))
    dynamic_clearances = {}
    if geometry_ok:
        for zone in ZONES:
            geometry = building_unions[zone] if grouped[zone] else zones[zone]
            dynamic_clearances[zone] = reference.clearance(geometry, 10.50 if grouped[zone] else 0.0)
    clearance_ok = table is not None and geometry_ok and all(
        dynamic_clearances[zone] is not None
        and abs(table[zone]['min_clr'] - reference.table[zone]['min_clr']) <= 0.35 + 1e-8
        and abs(table[zone]['min_clr'] - dynamic_clearances[zone]) <= 0.05 + 1e-8
        for zone in ZONES
    )
    clearance_quality = mean_score(min(
        agreement_score(table[zone]['min_clr'], reference.table[zone]['min_clr'], 0.35 + 1e-8),
        agreement_score(table[zone]['min_clr'], dynamic_clearances[zone], 0.05 + 1e-8),
    ) if dynamic_clearances[zone] is not None else 0.0 for zone in ZONES) if table is not None and geometry_ok else 0.0
    record('T05', clearance_quality, {'dynamic_clearances_m': dynamic_clearances}, clearance_ok)
    if table is not None:
        computed = {zone: assessment(table[zone]['enc_area'], table[zone]['brl_breach'], table[zone]['min_clr']) for zone in ZONES}
        for name, selected in [('T06', ZONES[:3]), ('T07', ZONES[3:])]:
            acceptable = all(
                computed[zone][0] is not None
                and abs(table[zone]['assess_usd'] - reference.table[zone]['assess_usd']) <= (2 if reference.table[zone]['assess_usd'] == 0 else 5000)
                and abs(table[zone]['assess_usd'] - computed[zone][0]) <= 15
                for zone in selected
            )
            quality = mean_score(min(
                agreement_score(table[zone]['assess_usd'], reference.table[zone]['assess_usd'],
                                2 if reference.table[zone]['assess_usd'] == 0 else 5000),
                agreement_score(table[zone]['assess_usd'], computed[zone][0], 15),
            ) if computed[zone][0] is not None else 0.0 for zone in selected)
            record(name, quality, {zone: {'reported': table[zone]['assess_usd'], 'formula': computed[zone][0]} for zone in selected}, acceptable)
        record('P02', all(table[zone]['status'] == reference.table[zone]['status'] == computed[zone][1] for zone in ZONES),
               {zone: {'reported': table[zone]['status'], 'formula': computed[zone][1]} for zone in ZONES})
    if geometry_ok and table is not None:
        actual = {
            zone: {'zone_area': float(zones[zone].area), 'enc_area': float(sum(feature.geometry.area for feature in grouped[zone])), 'brl_breach': dynamic_breach[zone], 'brl_attribute_sum': breach_sums[zone]}
            for zone in ZONES
        }
        consistent = all(
            not null_breaches[zone]
            and all(abs(actual[zone][field] - table[zone][field]) <= 0.50 + 1e-8 for field in ('zone_area', 'enc_area'))
            and abs(dynamic_breach[zone] - table[zone]['brl_breach']) <= 1.0 + 1e-8
            and abs(dynamic_breach[zone] - breach_sums[zone]) <= 1.0 + 1e-8
            for zone in ZONES
        )
        quality = mean_score(min(
            agreement_score(actual[zone]['zone_area'], table[zone]['zone_area'], 0.50 + 1e-8),
            agreement_score(actual[zone]['enc_area'], table[zone]['enc_area'], 0.50 + 1e-8),
            agreement_score(dynamic_breach[zone], table[zone]['brl_breach'], 1.0 + 1e-8),
            agreement_score(dynamic_breach[zone], breach_sums[zone], 1.0 + 1e-8),
        ) if not null_breaches[zone] else 0.0 for zone in ZONES)
        record('P03', quality, actual, consistent)
    if geometry_ok:
        containment = [min(1.0, feature.geometry.intersection(zones[feature.zone_id]).area / feature.geometry.area)
                       if feature.zone_id in zones else 0.0 for feature in structures]
        contained = min(containment) >= 0.99
        permitted = all_buildings.intersection(reference.permitted).area
        quality = min(error_score(1.0 - min(containment), 1.0 - 0.99), error_score(permitted, 2.50))
        record('P04', quality, {'foreign_key_containment': contained, 'minimum_containment': min(containment),
                              'permitted_overlap_m2': permitted}, contained and permitted <= 2.50)
    delivery = geometry_ok and table is not None
    delivery_errors = list(inventory_errors)
    structural_errors = []
    if delivery:
        for layer in LAYERS:
            schema = package[layer]['schema']
            if not schema.get('zone_id', '').startswith(('TEXT', 'VARCHAR', 'CHAR')):
                structural_errors.append(layer + ': zone_id must be text')
            layer_geometries = list(zones.values()) if layer == LAYERS[0] else [feature.geometry for feature in structures]
            declared_kind = package[layer]['kind']
            if declared_kind != 'GEOMETRY' and any(geometry.geom_type.upper() != declared_kind for geometry in layer_geometries):
                structural_errors.append(layer + ': actual geometry type differs from metadata')
            if package[layer]['z'] not in (0, 2) or package[layer]['m'] not in (0, 2):
                structural_errors.append(layer + ': metadata requires non-2D coordinates')
        if package[LAYERS[1]]['schema'].get('brl_breach_m2') not in ('REAL', 'DOUBLE', 'DOUBLE PRECISION', 'FLOAT'):
            structural_errors.append('brl_breach_m2 must have a real-valued type')
        if any(geometry.geom_type == 'MultiPolygon' and len(geometry.geoms) != 1 for geometry in zones.values()):
            structural_errors.append('Zone geometries must be single-part')
        geometries = list(zones.values()) + [feature.geometry for feature in structures]
        if any(shapely.get_coordinate_dimension(geometry) != 2 for geometry in geometries):
            structural_errors.append('Geometries must be 2D')
        for feature in structures:
            value = finite_number(feature.breach)
            if feature.zone_id not in ZONES or not isinstance(feature.zone_id, str):
                structural_errors.append('Structure zone_id is not a valid text foreign key')
            if value is None or value < 0:
                structural_errors.append('Per-feature BRL value must be finite and nonnegative')
        for zone in ZONES:
            if not feature_breaches_ok[zone]:
                delivery_errors.append(zone + ': per-feature BRL intersection value incorrect')
            if null_breaches[zone] or abs(breach_sums[zone] - dynamic_breach[zone]) > 1.0 + 1e-8:
                delivery_errors.append(zone + ': BRL attribute sum differs from geometry')
        delivery_errors.extend(structural_errors)
        delivery = not delivery_errors
    else:
        delivery_errors.append('Required deliverable failed parsing or geometry validation')
    veto1 = veto1 or bool(structural_errors)
    vetoes = ['V1'] if veto1 else (['V2'] if veto2 else [])
    delivery_score = min(
        min(feature_breach_scores.values()),
        min(agreement_score(breach_sums[zone], dynamic_breach[zone], 1.0 + 1e-8)
            if not null_breaches[zone] else 0.0 for zone in ZONES),
    ) if geometry_ok and table is not None and not structural_errors and not inventory_errors else 0.0
    if veto1:
        scores = {name: 0.0 for name in WEIGHTS}
        satisfied = {name: False for name in WEIGHTS}
        delivery = False
        delivery_score = 0.0
    expert_total = sum(scores[name] * WEIGHTS[name] for name in WEIGHTS)
    total = expert_total + checked_score(delivery_score) * DELIVERY_WEIGHT
    for name in WEIGHTS:
        details.setdefault(name, 'Required candidate evidence unavailable or invalid')
    completion = completion_checks(satisfied, delivery, vetoes)
    return {
        'scores': scores,
        'details': details,
        'overall': total / sum(AGGREGATE_WEIGHTS.values()),
        'expert_total': expert_total,
        'delivery_contract': delivery_score,
        'delivery_errors': sorted(set(delivery_errors)),
        'passed': all(completion.values()),
        'completion_checks': completion,
        'input_integrity': preserved,
        'vetoes': vetoes,
        'mean_encroachment_iou': mean_iou,
        'mean_centroid_offset_m': mean_offset,
    }
