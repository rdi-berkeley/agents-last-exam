from __future__ import annotations

import csv
import hashlib
import importlib.util
import io
import math
import sqlite3
import struct
from pathlib import Path

import numpy as np
import rasterio
import shapely
from shapely.geometry import MultiPolygon, Polygon, box

ASSETS = Path(__file__).parent / 'assets'
SPEC = importlib.util.spec_from_file_location('expert_reference', ASSETS / 'expert_grade.py')
EXPERT = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(EXPERT)
ZONES = EXPERT.ZONE_IDS
WEIGHTS = {'B01': 3, 'B02': 3, 'B03': 2}
WEIGHTS.update({f'C{index:02}': 4 if index <= 5 or 11 <= index <= 13 else 5 if index == 14 else 3
                for index in range(1, 15)})
WEIGHTS.update({f'T{index:02}': 4 for index in range(1, 8)})
WEIGHTS.update({'P01': 4, 'P02': 3, 'P03': 3, 'P04': 2})
V2_ITEMS = {f'C{index:02}' for index in range(1, 15)} | {f'T{index:02}' for index in range(4, 8)}
EPSILON = 1e-7


class CandidateError(ValueError):
    pass


class IncompleteCSV(CandidateError):
    """Some usable records, but no complete six-zone report."""


def within(actual, expected, tolerance):
    return actual is not None and expected is not None and math.isfinite(actual) and math.isfinite(expected) and abs(actual - expected) <= tolerance + EPSILON


def band_iou(value):
    return 1.0 if value + EPSILON >= 0.85 else 0.5 if value + EPSILON >= 0.78 else 0.0


def sha256(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def intact_inputs(directory):
    return {name: ((directory / name).is_file()
                   and (directory / name).stat().st_size == size
                   and sha256(directory / name) == digest)
            for name, (size, digest) in EXPERT.EXPECTED_INPUT_SHA256.items()}


def quoted(identifier):
    return '"' + identifier.replace('"', '""') + '"'


def decode_geometry(blob):
    if not isinstance(blob, (bytes, bytearray)) or len(blob) < 8:
        raise CandidateError('Unreadable geometry blob')
    offset = 0
    if blob[:2] == b'GP':
        if blob[3] & 0b10000:
            raise CandidateError('Empty geometry')
        envelope = (blob[3] >> 1) & 7
        if envelope > 4:
            raise CandidateError('Invalid geometry envelope flag')
        endian = '<' if blob[3] & 1 else '>'
        srs = struct.unpack(endian + 'i', blob[4:8])[0]
        if srs != 32617:
            raise CandidateError('Geometry SRS is not EPSG:32617')
        offset = 8 + (0, 4, 6, 6, 8)[envelope] * 8
    try:
        geometry = shapely.from_wkb(bytes(blob[offset:]))
    except (shapely.errors.GEOSException, ValueError) as error:
        raise CandidateError('Unreadable WKB') from error
    return geometry


def read_layer(connection, name):
    metadata = connection.execute(
        'SELECT column_name, geometry_type_name, srs_id FROM gpkg_geometry_columns WHERE table_name=?',
        (name,),
    ).fetchall()
    if len(metadata) != 1:
        raise CandidateError('Missing or duplicate geometry registration: ' + name)
    column, geometry_type, srs = metadata[0]
    if srs != 32617 or not isinstance(geometry_type, str) or geometry_type.upper() not in ('POLYGON', 'MULTIPOLYGON', 'GEOMETRY'):
        raise CandidateError('Required EPSG:32617 polygon layer absent: ' + name)
    cursor = connection.execute('SELECT * FROM ' + quoted(name))
    names = [field[0] for field in cursor.description]
    if column not in names:
        raise CandidateError('Registered geometry column missing')
    rows = []
    for values in cursor:
        row = dict(zip(names, values))
        row['_geometry_error'] = None
        try:
            row['_geometry'] = decode_geometry(row[column])
        except CandidateError as error:
            row['_geometry'] = None
            row['_geometry_error'] = str(error)
        rows.append(row)
    return rows


def read_gpkg(path):
    if not path.is_file() or path.stat().st_size == 0:
        raise CandidateError('Missing or empty GeoPackage')
    try:
        with sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True) as connection:
            connection.execute('PRAGMA query_only=ON')
            if connection.execute('PRAGMA integrity_check').fetchall() != [('ok',)]:
                raise CandidateError('SQLite integrity check failed')
            tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            needed = {'gpkg_spatial_ref_sys', 'gpkg_contents', 'gpkg_geometry_columns',
                      'reconciled_zones', 'unauthorized_acoustic_structures'}
            if not needed <= tables:
                raise CandidateError('Missing required metadata or feature table')
            for name in ('reconciled_zones', 'unauthorized_acoustic_structures'):
                registration = connection.execute(
                    'SELECT srs_id FROM gpkg_contents WHERE table_name=?', (name,)
                ).fetchall()
                if registration != [(32617,)]:
                    raise CandidateError('Invalid gpkg_contents registration: ' + name)
            metadata = {
                'application_id': connection.execute('PRAGMA application_id').fetchone()[0],
                'user_version': connection.execute('PRAGMA user_version').fetchone()[0],
            }
            return read_layer(connection, 'reconciled_zones'), read_layer(connection, 'unauthorized_acoustic_structures'), metadata
    except sqlite3.DatabaseError as error:
        error_code = getattr(error, 'sqlite_errorcode', 0) & 255
        if error_code in (sqlite3.SQLITE_IOERR, sqlite3.SQLITE_CANTOPEN, sqlite3.SQLITE_NOMEM,
                          sqlite3.SQLITE_FULL, sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
            raise
        raise CandidateError('Invalid SQLite/schema: ' + str(error)) from error


def read_csv(path):
    if not path.is_file() or path.stat().st_size == 0:
        raise CandidateError('Missing or empty CSV')
    raw = path.read_bytes()
    if raw.startswith(b'\xef\xbb\xbf'):
        raise CandidateError('CSV has UTF-8 BOM')
    try:
        rows = list(csv.reader(io.StringIO(raw.decode('utf-8'), newline=''), strict=True))
    except (UnicodeDecodeError, csv.Error) as error:
        raise CandidateError('Invalid UTF-8 CSV') from error
    if not rows or rows[0] != EXPERT.REQUIRED_CSV_HEADER:
        raise CandidateError('CSV header mismatch')
    result = {}
    for row in rows[1:]:
        if len(row) != 7 or row[0] not in ZONES or row[0] in result:
            continue
        try:
            numbers = [float(value) for value in row[1:6]]
        except ValueError:
            continue
        if not all(math.isfinite(value) for value in numbers):
            continue
        if row[6] not in ('COMPLIANT', 'ACOUSTIC_REVIEW', 'BARRIER_ACTION'):
            continue
        result[row[0]] = dict(zip(('zone_area', 'enc_area', 'acoustic_breach', 'min_clr', 'assess_usd'), numbers))
        result[row[0]]['status'] = row[6]
    if not result:
        raise CandidateError('No usable CSV zone records')
    if len(rows) != 7 or len(result) != 6:
        raise IncompleteCSV(f'Expected six unique valid zone rows, found {len(result)} among {len(rows) - 1}')
    return result


def polygon_valid(geometry):
    if geometry is None or geometry.is_empty or geometry.geom_type not in ('Polygon', 'MultiPolygon'):
        return False
    if shapely.get_coordinate_dimension(geometry) != 2 or not np.isfinite(shapely.get_coordinates(geometry)).all():
        return False
    if not geometry.is_valid or not box(*EXPERT.STUDY_BOUNDS).covers(geometry):
        return False
    components = list(geometry.geoms) if geometry.geom_type == 'MultiPolygon' else [geometry]
    for component in components:
        shell = Polygon(component.exterior)
        holes = [Polygon(ring) for ring in component.interiors]
        if any(not shell.contains(hole) or shell.boundary.intersects(hole.boundary) for hole in holes):
            return False
        if any(first.intersects(second) for index, first in enumerate(holes) for second in holes[index + 1:]):
            return False
    return True


def overlap_area(geometries):
    if not geometries:
        return 0.0
    tree = shapely.STRtree(geometries)
    total = 0.0
    for index, geometry in enumerate(geometries):
        for other in tree.query(geometry, predicate='intersects'):
            if other > index:
                total += geometry.intersection(geometries[other]).area
    return total


def union(geometries):
    return shapely.union_all(geometries) if geometries else Polygon()


def iou(first, second):
    combined_area = first.union(second).area
    return first.intersection(second).area / combined_area if combined_area else 0.0


def assessment(area, breach, clearance):
    if area == 0:
        return 0.0, 'COMPLIANT'
    deficit = max(0.0, 3.0 - clearance)
    fee = 15 * area + 45 * breach + 6500 * min(2, deficit) + 9500 * max(0, deficit - 2)
    return fee, 'BARRIER_ACTION' if deficit > 0 or breach > 0 else 'ACOUSTIC_REVIEW'


class References:
    def __init__(self, assets=ASSETS):
        self.assets = assets
        if not all(intact_inputs(assets / 'input').values()):
            raise RuntimeError('Evaluator-owned baseline missing or changed')
        self.table = read_csv(assets / 'zone_acoustic_audit.csv')
        zone_rows, structure_rows, _ = read_gpkg(assets / 'reconciled_acoustic_audit.gpkg')
        if not all(polygon_valid(row['_geometry']) for row in zone_rows + structure_rows):
            raise RuntimeError('Evaluator-owned reference geometry is invalid')
        self.zones = {row['zone_id']: row['_geometry'] for row in zone_rows}
        self.structures = {zone: union([row['_geometry'] for row in structure_rows if row['zone_id'] == zone])
                           for zone in ZONES}
        self.outer = Polygon(EXPERT.OUTER_STUDY_RING)
        self.exclusions = {
            'C11': [Polygon(ring) for ring in EXPERT.TRAILER_DOCK_EQUIPMENT_RINGS],
            'C12': [Polygon(ring) for ring in EXPERT.APRON_COURTYARD_PARKING_RINGS],
            'C13': [Polygon(ring) for ring in EXPERT.CAST_SHADOW_RINGS],
        }
        baseline = assets / 'input' / 'acoustic_corridor_baseline.gpkg'
        with sqlite3.connect(baseline.resolve().as_uri() + '?mode=ro', uri=True) as connection:
            connection.row_factory = sqlite3.Row
            self.barriers = [dict(row) for row in connection.execute('SELECT * FROM acoustic_barrier_alignments')]
            column = connection.execute("SELECT column_name FROM gpkg_geometry_columns WHERE table_name='permitted_acoustic_structures'").fetchone()[0]
            self.permitted = union([decode_geometry(row[0]) for row in connection.execute(
                'SELECT ' + quoted(column) + ' FROM permitted_acoustic_structures')])
        with rasterio.open(assets / 'input' / 'corridor_terrain_dtm_hae_ft.tif') as dataset:
            terrain = dataset.read(1).astype(np.float64)
            if dataset.crs.to_epsg() != 32617 or dataset.transform.b or dataset.transform.d:
                raise RuntimeError('Unexpected evaluator terrain coordinate system')
            transform = dataset.transform
            self.east, self.north = np.meshgrid(
                transform.c + (np.arange(dataset.width) + 0.5) * transform.a,
                transform.f + (np.arange(dataset.height) + 0.5) * transform.e,
            )
        envelope = np.full(terrain.shape, np.inf)
        corridors = []
        for barrier in self.barriers:
            start_east, start_north = barrier['start_easting_m'], barrier['start_northing_m']
            delta_east = barrier['end_easting_m'] - start_east
            delta_north = barrier['end_northing_m'] - start_north
            length = math.hypot(delta_east, delta_north)
            tangent_east, tangent_north = delta_east / length, delta_north / length
            width = barrier['base_setback_m'] + 10 ** ((barrier['sound_power_db_a'] - 11 - barrier['zone_noise_limit_db_a']) / 20)
            station_raw = (self.east - start_east) * tangent_east + (self.north - start_north) * tangent_north
            station = np.clip(station_raw, 0, length)
            side = (self.east - start_east) * tangent_north - (self.north - start_north) * tangent_east
            beyond_end = np.maximum(0, np.maximum(-station_raw, station_raw - length))
            beyond_side = np.maximum(0, np.maximum(-side, side - width))
            crest = barrier['start_ground_navd88_m'] + station / length * (barrier['end_ground_navd88_m'] - barrier['start_ground_navd88_m']) + barrier['barrier_height_m']
            slope = (barrier['barrier_height_m'] - barrier['source_height_m']) / barrier['source_setback_m']
            ceiling = crest + slope * np.clip(side, 0, width) + 0.5 * np.hypot(beyond_end, beyond_side)
            envelope = np.minimum(envelope, ceiling)
            end_east, end_north = barrier['end_easting_m'], barrier['end_northing_m']
            corridors.append(Polygon([(start_east, start_north), (end_east, end_north),
                                      (end_east + width * tangent_north, end_north - width * tangent_east),
                                      (start_east + width * tangent_north, start_north - width * tangent_east)]))
        self.corridor = union(corridors)
        self.ground_clearance = envelope - (terrain * (1200 / 3937) + 31.975)
        if not np.isfinite(self.ground_clearance).all():
            raise RuntimeError('Evaluator terrain/envelope has nonfinite values')

    def clearance(self, geometry, roof_height):
        minimum_east, minimum_north, maximum_east, maximum_north = geometry.bounds
        candidates = (self.east >= minimum_east) & (self.east <= maximum_east) & (self.north >= minimum_north) & (self.north <= maximum_north)
        mask = shapely.contains_xy(geometry, self.east[candidates], self.north[candidates])
        return float(self.ground_clearance[candidates][mask].min() - roof_height) if mask.any() else None


def evaluate(output, input_snapshot, references):
    scores = dict.fromkeys(WEIGHTS, 0.0)
    details = {}
    metrics = {}

    def record(name, result, detail):
        scores[name] = float(result)
        details[name] = detail

    inputs = intact_inputs(input_snapshot)
    record('P01', all(inputs.values()), inputs)
    gpkg_path = output / 'reconciled_acoustic_audit.gpkg'
    csv_path = output / 'zone_acoustic_audit.csv'
    expected_files = {gpkg_path.name, csv_path.name}
    inventory_valid = True
    extra_entries = []
    if output.is_dir():
        for entry in output.iterdir():
            if entry.name not in expected_files:
                inventory_valid = False
                extra_entries = sorted(extra_entries + [entry.name])[:10]
    primary_valid = False
    try:
        zone_rows, structure_rows, metadata = read_gpkg(gpkg_path)
        primary_valid = True
        # Version compliance affects B01 only. A readable older package still has assessable content.
        gpkg_13 = metadata['application_id'] == 0x47504B47 and metadata['user_version'] == 10300
        record('B01', inventory_valid and gpkg_13,
               {'container': 'SQLite integrity, required metadata tables and EPSG:32617 polygon registrations pass',
                'exact_inventory': inventory_valid, 'extra_entries_sample': extra_entries,
                'gpkg_1_3': gpkg_13, **metadata})
    except CandidateError as error:
        zone_rows, structure_rows = [], []
        record('B01', False, str(error))
    try:
        table = read_csv(csv_path)
        has_records = True
        record('B02', True, 'Six unique finite-numeric rows; exact UTF-8 CSV schema')
    except CandidateError as error:
        table = {}
        has_records = isinstance(error, IncompleteCSV)
        record('B02', False, str(error))
    if not primary_valid or not has_records:
        return {'scores': dict.fromkeys(WEIGHTS, 0.0), 'details': details, 'metrics': metrics,
                'vetoes': ['V1'], 'points': 0.0, 'passed': False}

    zones = {row.get('zone_id'): row['_geometry'] for row in zone_rows}
    zone_valid = len(zone_rows) == 6 and set(zones) == set(ZONES) and all(polygon_valid(geometry) for geometry in zones.values())
    structure_valid = bool(structure_rows) and all(polygon_valid(row['_geometry']) for row in structure_rows)
    pair_overlap = overlap_area([row['_geometry'] for row in structure_rows]) if structure_valid else None
    geometry_valid = zone_valid and structure_valid and pair_overlap <= 0.05 + EPSILON
    record('B03', geometry_valid, {'zones_valid': zone_valid, 'structures_valid': structure_valid, 'pairwise_overlap_m2': pair_overlap})

    if zone_valid:
        zone_geometries = list(zones.values())
        overlap = overlap_area(zone_geometries)
        zone_union = union(zone_geometries)
        gap = references.outer.difference(zone_union).area
        spill = zone_union.difference(references.outer).area
        zone_ious = {zone: iou(zones[zone], references.zones[zone]) for zone in ZONES}
        record('T01', overlap <= 0.5 + EPSILON, {'pairwise_overlap_m2': overlap})
        record('T02', gap <= 0.5 + EPSILON and spill <= 2 + EPSILON and min(zone_ious.values()) + EPSILON >= 0.985,
               {'gap_m2': gap, 'spill_m2': spill, 'iou': zone_ious})

    means = {'iou': 0.0, 'centroid_m': 1000000.0}
    structures = {}
    attribute_sum = dict.fromkeys(ZONES, 0.0)
    attribute_valid = dict.fromkeys(ZONES, True)
    if geometry_valid:
        all_structures = union([row['_geometry'] for row in structure_rows])
        structures = {zone: union([row['_geometry'] for row in structure_rows if row.get('zone_id') == zone]) for zone in ZONES}
        footprint_areas = {zone: sum(row['_geometry'].area for row in structure_rows if row.get('zone_id') == zone) for zone in ZONES}
        geometry_breach = {zone: structures[zone].intersection(references.corridor).area for zone in ZONES}
        feature_discrepancies = []
        invalid_feature_breaches = 0
        for row in structure_rows:
            zone = row.get('zone_id')
            value = row.get('acoustic_breach_m2')
            finite_value = isinstance(value, (int, float)) and math.isfinite(value)
            if finite_value:
                discrepancy = abs(value - row['_geometry'].intersection(references.corridor).area)
                feature_discrepancies.append(discrepancy)
                invalid_feature_breaches += not within(discrepancy, 0, 0.005)
            else:
                invalid_feature_breaches += 1
            if zone in ZONES:
                if not finite_value:
                    attribute_valid[zone] = False
                else:
                    attribute_sum[zone] += value
        metrics['max_feature_breach_difference_m2'] = max(feature_discrepancies, default=0.0)
        building_ious = {zone: iou(structures[zone], references.structures[zone]) for zone in ZONES[1:]}
        centroid_errors = {zone: structures[zone].centroid.distance(references.structures[zone].centroid) if not structures[zone].is_empty else 1000000.0 for zone in ZONES[1:]}
        means = {'iou': sum(building_ious.values()) / 5, 'centroid_m': sum(centroid_errors.values()) / 5}
        for index, zone in enumerate(ZONES[1:], 1):
            record(f'C{index:02}', band_iou(building_ious[zone]), {'zone': zone, 'iou': building_ious[zone]})
            expected = references.table[zone]['acoustic_breach']
            tolerance = 2 if expected == 0 else max(100, 0.03 * expected)
            record(f'C{index + 5:02}', attribute_valid[zone] and not structures[zone].is_empty
                   and within(attribute_sum[zone], expected, tolerance)
                   and within(attribute_sum[zone], geometry_breach[zone], 1),
                   {'zone': zone, 'attribute_sum': attribute_sum[zone], 'dynamic': geometry_breach[zone], 'reference': expected, 'tolerance': tolerance})
        for criterion, masks in references.exclusions.items():
            overlap = sum(all_structures.intersection(mask).area for mask in masks)
            accepted = overlap <= (8 if criterion == 'C13' else 2) + EPSILON
            evidence = {'excluded_overlap_m2': overlap}
            if criterion == 'C11':
                zone_one = max(footprint_areas['ZONE-01'], all_structures.intersection(references.zones['ZONE-01']).area)
                evidence['zone_one_m2'] = zone_one
                accepted = accepted and zone_one <= 2 + EPSILON
            record(criterion, accepted, evidence)
        record('C14', means['centroid_m'] <= 0.7 + EPSILON, centroid_errors)
        containment = all(row.get('zone_id') in zones and row['_geometry'].intersection(zones[row['zone_id']]).area / row['_geometry'].area >= 0.99 - EPSILON for row in structure_rows)
        permitted_overlap = all_structures.intersection(references.permitted).area
        record('P04', containment and permitted_overlap <= 2.5 + EPSILON,
               {'parent_containment': containment, 'permitted_overlap_m2': permitted_overlap})
        if table:
            consistency = {zone: within(zones[zone].area, table[zone]['zone_area'], 0.5)
                           and within(footprint_areas[zone], table[zone]['enc_area'], 0.5)
                           and attribute_valid[zone] and within(attribute_sum[zone], table[zone]['acoustic_breach'], 0.5)
                           for zone in ZONES}
            record('P03', all(consistency.values()) and invalid_feature_breaches == 0,
                   {'zone_totals': consistency, 'invalid_feature_breaches': invalid_feature_breaches,
                    'max_feature_difference_m2': metrics['max_feature_breach_difference_m2'],
                    'feature_tolerance_m2': 0.005})
            clearances = {zone: references.clearance(structures[zone] if not structures[zone].is_empty else zones[zone],
                                                   14.5 if not structures[zone].is_empty else 0) for zone in ZONES}
            record('T05', all(within(table[zone]['min_clr'], references.table[zone]['min_clr'], 0.45)
                              and within(table[zone]['min_clr'], clearances[zone], 0.05) for zone in ZONES),
                   {'dynamic': clearances, 'reported': {zone: table[zone]['min_clr'] for zone in ZONES}})

    if table:
        record('T03', all(within(table[zone]['zone_area'], references.table[zone]['zone_area'], 450) for zone in ZONES),
               {zone: table[zone]['zone_area'] - references.table[zone]['zone_area'] for zone in ZONES})
        record('T04', all(within(table[zone]['enc_area'], references.table[zone]['enc_area'],
                                1 if references.table[zone]['enc_area'] == 0 else max(120, 0.03 * references.table[zone]['enc_area'])) for zone in ZONES),
               {zone: table[zone]['enc_area'] - references.table[zone]['enc_area'] for zone in ZONES})
        fees = {zone: assessment(table[zone]['enc_area'], table[zone]['acoustic_breach'], table[zone]['min_clr']) for zone in ZONES}
        for criterion, selected_zones in [('T06', ZONES[:3]), ('T07', ZONES[3:])]:
            record(criterion, all(within(table[zone]['assess_usd'], references.table[zone]['assess_usd'],
                                        2 if references.table[zone]['assess_usd'] == 0 else max(5000, 0.03 * references.table[zone]['assess_usd']))
                                  and within(table[zone]['assess_usd'], fees[zone][0], 50) for zone in selected_zones),
                   {zone: {'computed': fees[zone][0], 'reported': table[zone]['assess_usd']} for zone in selected_zones})
        record('P02', all(table[zone]['status'] == references.table[zone]['status'] == fees[zone][1] for zone in ZONES),
               {zone: {'computed': fees[zone][1], 'reported': table[zone]['status']} for zone in ZONES})

    vetoes = []
    if not geometry_valid or means['iou'] + EPSILON < 0.78 or means['centroid_m'] > 1 + EPSILON:
        vetoes.append('V2')
        for criterion in V2_ITEMS:
            scores[criterion] = 0.0
            details[criterion] = {'veto': 'V2', 'evidence': details.get(criterion)}
    metrics.update(means)
    points = sum(WEIGHTS[name] * score for name, score in scores.items())
    return {'scores': scores, 'details': details, 'metrics': metrics, 'vetoes': vetoes,
            'points': points, 'passed': points >= 60 and bool(table) and not vetoes and all(inputs.values())}
