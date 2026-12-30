import csv
import hashlib
import importlib.util
import io
import json
import math
import re
import sqlite3
import struct
from pathlib import Path

import numpy as np
import rasterio
import shapely
from shapely import GeometryCollection, Polygon, STRtree
from shapely.errors import GEOSException


WEIGHTS = {
    'B01': 3, 'B02': 3, 'B03': 2,
    **{f'C{number:02}': 5 if number <= 4 else 4 for number in range(1, 13)},
    **{f'T{number:02}': 4 for number in range(1, 8)},
    'P01': 4, 'P02': 3, 'P03': 3, 'P04': 2,
}
IDS = tuple(f'SEG-{number:02}' for number in range(1, 7))
BUILDING_IDS = IDS[1:5]
GPKG_NAME = 'reconciled_rail_corridor_audit.gpkg'
CSV_NAME = 'segment_clearance_audit.csv'
FIELDS = ('seg_area', 'enc_area', 'fouling_breach', 'min_clr', 'assess_usd')
TABLES = ('reconciled_segments', 'unauthorized_rail_structures')
BOUNDARY_POSITION_TOLERANCE_M = 0.70
BOUNDARY_SAMPLE_COUNT = 8192
STRUCTURAL_VETO_CRITERIA = tuple(f'C{number:02}' for number in range(1, 13)) + ('T04', 'T05', 'T06', 'T07')


class CandidateError(ValueError):
    pass


def existing_file(path):
    try:
        return path.stat().st_size > 0 and path.is_file()
    except FileNotFoundError:
        return False


def digest(path):
    result = hashlib.sha256()
    with path.open('rb') as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b''):
            result.update(block)
    return result.hexdigest()


def integrity(input_dir, expected):
    return {
        name: existing_file(input_dir / name)
        and (input_dir / name).stat().st_size == size
        and digest(input_dir / name) == checksum
        for name, (size, checksum) in expected.items()
    }


def quoted(identifier):
    return '"' + identifier.replace('"', '""') + '"'


def load_tables(path, names, validate_metadata=True):
    with path.open('rb') as handle:
        if handle.read(16) != b'SQLite format 3\x00':
            raise CandidateError('Not a SQLite database')
    try:
        connection = sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True)
        connection.row_factory = sqlite3.Row
        try:
            connection.execute('PRAGMA query_only=ON')
            if connection.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
                raise CandidateError('SQLite integrity check failed')
            table_names = {row['name'] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            required_tables = set(names) | {'gpkg_spatial_ref_sys', 'gpkg_contents', 'gpkg_geometry_columns'}
            if not required_tables.issubset(table_names):
                raise CandidateError('Required GeoPackage metadata or feature table is missing')
            rows = {}
            metadata = {}
            for name in names:
                entry = connection.execute(
                    'SELECT column_name, geometry_type_name, srs_id FROM gpkg_geometry_columns WHERE table_name=?',
                    (name,),
                ).fetchall()
                content = connection.execute(
                    'SELECT data_type, srs_id FROM gpkg_contents WHERE table_name=?', (name,)
                ).fetchall()
                if len(entry) != 1 or len(content) != 1:
                    raise CandidateError(f'Missing or duplicate registration for {name}')
                column, geometry_type, srs_id = entry[0]
                if not isinstance(column, str) or not isinstance(geometry_type, str):
                    raise CandidateError(f'Invalid geometry-column metadata in {name}')
                if srs_id != 32613 or content[0]['srs_id'] != 32613:
                    raise CandidateError(f'Wrong CRS in {name}')
                if not connection.execute('SELECT 1 FROM gpkg_spatial_ref_sys WHERE srs_id=32613').fetchone():
                    raise CandidateError('Missing CRS definition')
                if validate_metadata and (content[0]['data_type'] != 'features' or geometry_type.upper() not in ('POLYGON', 'MULTIPOLYGON', 'GEOMETRY')):
                    raise CandidateError(f'Not a polygon feature layer: {name}')
                rows[name] = [dict(row) for row in connection.execute(f'SELECT * FROM {quoted(name)}')]
                if column not in {row['name'] for row in connection.execute(f'PRAGMA table_info({quoted(name)})')}:
                    raise CandidateError(f'Missing geometry column in {name}')
                metadata[name] = {
                    'column': column,
                    'types': {row['name']: row['type'].upper() for row in connection.execute(f'PRAGMA table_info({quoted(name)})')},
                }
            metadata['version'] = connection.execute('PRAGMA user_version').fetchone()[0]
            metadata['application_id'] = connection.execute('PRAGMA application_id').fetchone()[0]
            return rows, metadata
        finally:
            connection.close()
    except sqlite3.DatabaseError as error:
        code = getattr(error, 'sqlite_errorcode', 0) & 255
        if code in (sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_NOTADB, sqlite3.SQLITE_ERROR):
            raise CandidateError(f'Invalid SQLite/schema: {error}') from error
        raise


def decode_geometry(blob):
    if not isinstance(blob, bytes) or len(blob) < 9 or blob[:2] != b'GP' or blob[2] != 0:
        raise CandidateError('Invalid GeoPackage geometry header')
    flags = blob[3]
    envelope_code = (flags >> 1) & 7
    envelope_sizes = {0: 0, 1: 32, 2: 48, 3: 48, 4: 64}
    if envelope_code not in envelope_sizes or flags & 0b11100000:
        raise CandidateError('Unsupported GeoPackage geometry encoding')
    byte_order = '<' if flags & 1 else '>'
    srs_id = struct.unpack(byte_order + 'i', blob[4:8])[0]
    if srs_id != 32613:
        raise CandidateError('Geometry header CRS is not EPSG:32613')
    try:
        geometry = shapely.from_wkb(blob[8 + envelope_sizes[envelope_code]:])
    except GEOSException as error:
        raise CandidateError(f'Unreadable polygon WKB: {error}') from error
    if geometry.geom_type not in ('Polygon', 'MultiPolygon') or geometry.is_empty:
        raise CandidateError('Geometry must be a nonempty polygon')
    coordinates = shapely.get_coordinates(geometry, include_z=geometry.has_z, include_m=geometry.has_m)
    if not np.isfinite(coordinates).all() or not geometry.is_valid:
        raise CandidateError('Nonfinite or invalid polygon geometry')
    parts = [geometry] if geometry.geom_type == 'Polygon' else geometry.geoms
    for part in parts:
        holes = list(part.interiors)
        if any(not part.exterior.disjoint(hole) for hole in holes):
            raise CandidateError('Hole touches exterior shell')
        if holes:
            hole_index = STRtree(holes)
            for position, hole in enumerate(holes):
                if any(other > position and not hole.disjoint(holes[other]) for other in hole_index.query(hole)):
                    raise CandidateError('Polygon holes are not mutually disjoint')
    return geometry


def parse_features(rows, metadata):
    result = []
    for row in rows:
        geometry = decode_geometry(row[metadata['column']])
        minimum_east, minimum_north, maximum_east, maximum_north = geometry.bounds
        if minimum_east < 502695 or maximum_east > 503680 or minimum_north < 4402168 or maximum_north > 4402965:
            raise CandidateError('Polygon lies outside study bounds')
        result.append((row.get('segment_id'), row.get('fouling_breach_m2'), geometry))
    return result


def union(geometries):
    return shapely.union_all(geometries) if geometries else GeometryCollection()


def overlap_sum(geometries):
    if len(geometries) < 2:
        return 0.0
    index = STRtree(geometries)
    total = 0.0
    for position, geometry in enumerate(geometries):
        for other in index.query(geometry):
            if other > position:
                total += geometry.intersection(geometries[other]).area
    return total


def iou(candidate, expected):
    intersection = candidate.intersection(expected).area
    denominator = candidate.area + expected.area - intersection
    return intersection / denominator if denominator else 0.0


def linear_parts(geometry):
    if geometry.is_empty or geometry.geom_type in ('Point', 'MultiPoint'):
        return []
    if geometry.geom_type in ('LineString', 'LinearRing'):
        return [geometry]
    if geometry.geom_type in ('MultiLineString', 'GeometryCollection'):
        return [part for component in geometry.geoms for part in linear_parts(component)]
    raise RuntimeError(f'Unexpected shared-boundary geometry: {geometry.geom_type}')


def line_edges(geometry):
    coordinates = [shapely.get_coordinates(component)
                   for component in linear_parts(shapely.normalize(shapely.line_merge(geometry)))]
    edges = np.concatenate([np.stack((points[:-1], points[1:]), axis=1) for points in coordinates])
    lengths = np.linalg.norm(edges[:, 1] - edges[:, 0], axis=1)
    return edges[lengths > 0], lengths[lengths > 0]


def mean_line_distance(source, target):
    edges, lengths = line_edges(source)
    cumulative = np.cumsum(lengths)
    stations = (np.arange(BOUNDARY_SAMPLE_COUNT) + 0.5) * cumulative[-1] / BOUNDARY_SAMPLE_COUNT
    indices = np.searchsorted(cumulative, stations)
    offsets = stations - np.concatenate(([0.0], cumulative[:-1]))[indices]
    selected = edges[indices]
    samples = shapely.points(selected[:, 0] + (selected[:, 1] - selected[:, 0]) * (offsets / lengths[indices])[:, None])
    target_edges, _ = line_edges(target)
    index = STRtree(shapely.linestrings(target_edges))
    _, distances = index.query_nearest(samples, all_matches=False, return_distance=True)
    if len(distances) != BOUNDARY_SAMPLE_COUNT or not np.isfinite(distances).all():
        raise RuntimeError('Incomplete or nonfinite shared-boundary distances')
    return float(np.mean(distances))


def nearby_linework(source, target):
    if target.is_empty:
        return GeometryCollection()
    west, south, east, north = target.bounds
    radius = BOUNDARY_POSITION_TOLERANCE_M
    return source.intersection(shapely.box(west - radius, south - radius, east + radius, north + radius))


def shared_boundary_errors(segments, expected):
    boundaries = {segment: geometry.boundary.simplify(1e-7) for segment, geometry in segments.items()}
    errors = {}
    for position, segment in enumerate(IDS):
        for other in IDS[position + 1:]:
            reference = union(linear_parts(expected[segment].boundary.intersection(expected[other].boundary)))
            if reference.is_empty:
                continue
            first, second = boundaries[segment], boundaries[other]
            coincident = first.intersection(second)
            first_unmatched = first.difference(coincident)
            second_unmatched = second.difference(coincident)
            first_nearby = nearby_linework(first_unmatched, second_unmatched)
            second_nearby = nearby_linework(second_unmatched, first_unmatched)
            shared = union(linear_parts(coincident)
                           + linear_parts(first_nearby.intersection(second_nearby.buffer(BOUNDARY_POSITION_TOLERANCE_M)))
                           + linear_parts(second_nearby.intersection(first_nearby.buffer(BOUNDARY_POSITION_TOLERANCE_M))))
            evidence = {'reference_length_m': reference.length, 'candidate_length_m': shared.length,
                        'samples_per_direction': BOUNDARY_SAMPLE_COUNT, 'tolerance_m': BOUNDARY_POSITION_TOLERANCE_M,
                        'candidate_to_reference_mean_m': None, 'reference_to_candidate_mean_m': None, 'aligned': False}
            if not shared.is_empty:
                forward = mean_line_distance(shared, reference)
                reverse = mean_line_distance(reference, shared)
                evidence.update(candidate_to_reference_mean_m=forward, reference_to_candidate_mean_m=reverse,
                                aligned=max(forward, reverse) <= BOUNDARY_POSITION_TOLERANCE_M + 1e-8)
            errors[f'{segment}/{other}'] = evidence
    if not errors:
        raise RuntimeError('Evaluator reference has no shared segment boundaries')
    return errors


def load_csv(path, header):
    raw = path.read_bytes()
    if raw.startswith(b'\xef\xbb\xbf'):
        raise CandidateError('CSV contains BOM')
    try:
        parsed = list(csv.reader(io.StringIO(raw.decode('utf-8'), newline=''), strict=True))
        if len(parsed) != 7 or parsed[0] != header:
            raise CandidateError('CSV header or row count mismatch')
        result = {}
        for row in parsed[1:]:
            if len(row) != 7 or row[0] not in IDS or row[0] in result:
                raise CandidateError('CSV row shape or segment ID invalid')
            if not row[6].strip():
                raise CandidateError('Missing corridor status')
            values = [float(value) for value in row[1:6]]
            if not all(math.isfinite(value) for value in values):
                raise CandidateError('CSV has nonfinite numbers')
            result[row[0]] = dict(zip(FIELDS, values), status=row[6])
        if set(result) != set(IDS):
            raise CandidateError('CSV does not cover six segments')
        formatting = all(re.fullmatch(r'-?\d+\.\d{2}', value) for row in parsed[1:] for value in row[1:6])
        return result, formatting
    except (UnicodeDecodeError, csv.Error, ValueError) as error:
        if isinstance(error, CandidateError):
            raise
        raise CandidateError(f'Invalid CSV: {error}') from error


def assessment(footprint, breach, clearance):
    if footprint == 0:
        return 0.0, 'COMPLIANT'
    deficit = max(0.0, 6.0 - clearance)
    amount = 16.0 * footprint + 48.0 * breach + 6000.0 * min(deficit, 6.0) + 9000.0 * max(0.0, deficit - 6.0)
    return amount, 'SURCHARGE_ACTION' if deficit > 0 or breach > 0 else 'CLEARANCE_REVIEW'


def load_references(assets):
    specification = importlib.util.spec_from_file_location('protected_expert', assets / 'expert_grade.py')
    expert = importlib.util.module_from_spec(specification)
    specification.loader.exec_module(expert)
    checks = integrity(assets / 'input', expert.EXPECTED_INPUT_SHA256)
    if not all(checks.values()):
        raise RuntimeError(f'Evaluator-owned input references missing or changed: {checks}')
    public_input_manifest = json.loads((assets.parent / 'public-inputs.json').read_text())
    reference_rows, reference_meta = load_tables(assets / GPKG_NAME, TABLES)
    expected_segments = {segment: geometry for segment, _, geometry in parse_features(reference_rows[TABLES[0]], reference_meta[TABLES[0]])}
    reference_buildings = parse_features(reference_rows[TABLES[1]], reference_meta[TABLES[1]])
    expected_buildings = {segment: union([geometry for parent, _, geometry in reference_buildings if parent == segment]) for segment in IDS}
    expected_csv, _ = load_csv(assets / CSV_NAME, expert.REQUIRED_CSV_HEADER)
    baseline_rows, baseline_meta = load_tables(
        assets / 'input/rail_corridor_baseline.gpkg',
        ('corridor_segments', 'permitted_rail_structures', 'fouling_zone_buffers'),
    )
    baseline_shapes = {
        name: [decode_geometry(row[baseline_meta[name]['column']]) for row in rows]
        for name, rows in baseline_rows.items()
    }
    with rasterio.open(assets / 'input/corridor_terrain_dtm_hae_ft.tif') as source:
        terrain = source.read(1).astype(np.float64)
        transform = source.transform
        if source.shape != (880, 1040) or source.crs.to_epsg() != 32613 or not np.isfinite(terrain).all():
            raise RuntimeError('Evaluator DTM does not match the supplied reference')
        grid_rows, grid_columns = np.indices(terrain.shape, dtype=np.float64)
        east = transform.c + (grid_columns + 0.5) * transform.a + (grid_rows + 0.5) * transform.b
        north = transform.f + (grid_columns + 0.5) * transform.d + (grid_rows + 0.5) * transform.e
    return {
        'expert': expert, 'public_input_manifest': public_input_manifest,
        'segments': expected_segments, 'buildings': expected_buildings,
        'csv': expected_csv, 'buffers': union(baseline_shapes['fouling_zone_buffers']),
        'permitted': union(baseline_shapes['permitted_rail_structures']),
        'tracks': {row['segment_id']: row for row in baseline_rows['corridor_segments']},
        'height': terrain * (1200.0 / 3937.0) + 17.264,
        'east': east, 'north': north,
    }


def dynamic_clearance(segment, geometry, has_buildings, references):
    track = references['tracks'][segment]
    delta_east = track['track_p1_easting_m'] - track['track_p0_easting_m']
    delta_north = track['track_p1_northing_m'] - track['track_p0_northing_m']
    length = math.hypot(delta_east, delta_north)
    unit_east, unit_north = delta_east / length, delta_north / length
    inside = shapely.contains_xy(geometry, references['east'], references['north'])
    if not inside.any():
        return None
    east_offset = references['east'][inside] - track['track_p0_easting_m']
    north_offset = references['north'][inside] - track['track_p0_northing_m']
    station = east_offset * unit_east + north_offset * unit_north
    lateral = np.abs(east_offset * unit_north - north_offset * unit_east)
    top_rail = track['tor_z0_navd88_m'] + track['track_long_grade'] * station
    surcharge = np.maximum(top_rail - np.maximum(0.0, lateral - 35.0) / 2.0, top_rail - 30.0)
    embedment = 4.5 if has_buildings else 0.0
    return float(np.min(references['height'][inside] - embedment - surcharge))


def evaluate(output_dir, input_dir, assets, references=None):
    references = load_references(assets) if references is None else references
    expert = references['expert']
    scores = dict.fromkeys(WEIGHTS, 0.0)
    details = {}
    metrics = {}
    vetoes = []
    delivery_details = {}
    structural_veto = False

    def record(name, decision, evidence):
        if structural_veto and name in STRUCTURAL_VETO_CRITERIA:
            evidence = {'finding': evidence, 'pre_veto_score': float(decision),
                        'veto': 'V2_INVALID_SPATIAL_GEOMETRY'}
            decision = 0.0
        scores[name] = float(decision)
        details[name] = evidence

    input_checks = integrity(input_dir, references['public_input_manifest'])
    record('P01', all(input_checks.values()), input_checks)
    rows, metadata = {}, {}
    if existing_file(output_dir / GPKG_NAME):
        try:
            rows, metadata = load_tables(output_dir / GPKG_NAME, TABLES)
            record('B01', True, 'SQLite integrity and both EPSG:32613 registrations verified')
        except CandidateError as error:
            details['B01'] = str(error)
    csv_rows, formatted = {}, False
    if existing_file(output_dir / CSV_NAME):
        try:
            csv_rows, formatted = load_csv(output_dir / CSV_NAME, expert.REQUIRED_CSV_HEADER)
            record('B02', True, 'Six numeric-valid segment rows and required UTF-8 CSV schema')
        except CandidateError as error:
            details['B02'] = str(error)
    if not scores['B01'] or not scores['B02']:
        return {
            'scores': dict.fromkeys(WEIGHTS, 0.0), 'details': details, 'delivery_contract': 0.0,
            'delivery_details': {'primary_deliverables': False}, 'metrics': metrics,
            'vetoes': ['V1_MISSING_OR_INVALID_PRIMARY_DELIVERABLES'], 'passed': False,
        }

    segments, features = {}, []
    segments_valid, buildings_valid = False, False
    try:
        parsed_segments = parse_features(rows[TABLES[0]], metadata[TABLES[0]])
        segments = {segment: geometry for segment, _, geometry in parsed_segments}
        segments_valid = len(parsed_segments) == 6 and set(segments) == set(IDS)
        if not segments_valid:
            details['B03'] = 'Need exactly six unique segment IDs'
    except CandidateError as error:
        details['B03'] = str(error)
    try:
        features = parse_features(rows[TABLES[1]], metadata[TABLES[1]])
        encroachment_overlap = overlap_sum([geometry for _, _, geometry in features])
        buildings_valid = bool(features) and encroachment_overlap <= 0.05 + 1e-8
        metrics['encroachment_overlap_m2'] = encroachment_overlap
    except CandidateError as error:
        details['B03'] = str(error)
    geometry_valid = segments_valid and buildings_valid
    record('B03', geometry_valid, details.get('B03', {'segments_valid': segments_valid, 'buildings_valid': buildings_valid}))
    grouped = {segment: [] for segment in IDS}
    breach_attributes = dict.fromkeys(IDS, 0.0)
    null_breach = dict.fromkeys(IDS, False)
    if buildings_valid:
        for segment, breach, geometry in features:
            if segment in grouped:
                grouped[segment].append(geometry)
                if isinstance(breach, (int, float)) and math.isfinite(breach):
                    breach_attributes[segment] += breach
                else:
                    null_breach[segment] = True
    buildings = {segment: union(grouped[segment]) for segment in IDS}
    building_areas = {segment: sum(geometry.area for geometry in grouped[segment]) for segment in IDS}
    all_buildings = union([geometry for _, _, geometry in features]) if buildings_valid else GeometryCollection()
    footprint_ious = {segment: iou(buildings[segment], references['buildings'][segment]) if geometry_valid else 0.0 for segment in BUILDING_IDS}
    centroid_errors = {
        segment: buildings[segment].centroid.distance(references['buildings'][segment].centroid)
        if geometry_valid and not buildings[segment].is_empty else 1e6
        for segment in BUILDING_IDS
    }
    mean_iou = sum(footprint_ious.values()) / 4
    mean_centroid = sum(centroid_errors.values()) / 4
    structural_veto = not geometry_valid
    if structural_veto:
        vetoes.append('V2_INVALID_SPATIAL_GEOMETRY')
    spatial_accuracy = geometry_valid and mean_iou >= 0.78 and mean_centroid <= 0.70
    metrics.update(footprint_ious=footprint_ious, centroid_errors_m=centroid_errors,
                   mean_iou=mean_iou, mean_centroid_m=mean_centroid,
                   spatial_accuracy_met=float(spatial_accuracy))
    dynamic_breach = {segment: buildings[segment].intersection(references['buffers']).area for segment in IDS}
    for number, segment in enumerate(BUILDING_IDS, 1):
        value = footprint_ious[segment]
        record(f'C{number:02}', 1.0 if value >= 0.85 else 0.5 if value >= 0.78 else 0.0, {'segment': segment, 'iou': value})
        tolerance = 2.0 if segment == 'SEG-04' else 35.0
        expected = references['csv'][segment]['fouling_breach']
        observed = breach_attributes[segment]
        record(f'C{number + 4:02}', geometry_valid and bool(grouped[segment]) and not null_breach[segment]
               and abs(observed - expected) <= tolerance and abs(observed - dynamic_breach[segment]) <= 1.0,
               {'attribute': observed, 'geometry': dynamic_breach[segment], 'expected': expected})
    for name, segment, zones in (
        ('C09', 'SEG-01', expert.RAILCAR_CONTAINER_RINGS),
        ('C10', 'SEG-06', expert.TRAILER_VEHICLE_APRON_RINGS),
    ):
        segment_overlap = max(building_areas[segment], all_buildings.intersection(references['segments'][segment]).area)
        zone_overlap = sum(all_buildings.intersection(Polygon(ring)).area for ring in zones)
        record(name, geometry_valid and segment_overlap <= 2.0 and zone_overlap <= 2.0,
               {'segment_overlap_m2': segment_overlap, 'zone_overlap_m2': zone_overlap})
    shadow_overlap = sum(all_buildings.intersection(Polygon(ring)).area for ring in expert.CAST_SHADOW_RINGS)
    record('C11', geometry_valid and shadow_overlap <= 8.0, {'shadow_overlap_m2': shadow_overlap})
    record('C12', mean_centroid <= 0.70, {'mean_centroid_offset_m': mean_centroid})
    if segments_valid:
        segment_overlap = overlap_sum(list(segments.values()))
        outer = Polygon(expert.OUTER_STUDY_RING)
        covered = union(list(segments.values()))
        gap, spill = outer.difference(covered).area, covered.difference(outer).area
        segment_ious = {segment: iou(segments[segment], references['segments'][segment]) for segment in IDS}
        boundary_errors = shared_boundary_errors(segments, references['segments'])
        record('T01', segment_overlap <= 0.50 + 1e-8, {'pairwise_overlap_m2': segment_overlap})
        record('T02', gap <= 0.50 + 1e-8 and spill <= 2.0 + 1e-8 and min(segment_ious.values()) >= 0.985
               and all(evidence['aligned'] for evidence in boundary_errors.values()),
               {'gap_m2': gap, 'spill_m2': spill, 'segment_ious': segment_ious, 'shared_boundaries': boundary_errors})
    if csv_rows:
        area_differences = {segment: abs(csv_rows[segment]['seg_area'] - references['csv'][segment]['seg_area']) for segment in IDS}
        footprint_differences = {segment: abs(csv_rows[segment]['enc_area'] - references['csv'][segment]['enc_area']) for segment in IDS}
        record('T03', all(value <= 450 for value in area_differences.values()), area_differences)
        record('T04', all(footprint_differences[segment] <= (1 if references['csv'][segment]['enc_area'] == 0 else 50) for segment in IDS), footprint_differences)
        terrain_fees = dict.fromkeys(IDS)
        if geometry_valid:
            dynamic = {
                segment: dynamic_clearance(segment, buildings[segment] if building_areas[segment] > 0 else segments[segment], building_areas[segment] > 0, references)
                for segment in IDS
            }
            record('T05', all(dynamic[segment] is not None
                   and abs(csv_rows[segment]['min_clr'] - dynamic[segment]) <= 0.05 for segment in IDS), dynamic)
            # Recalculate the monetary outcome for the delivered geometry. Moving
            # even one roof edge may change which terrain cells set the minimum.
            for segment, clearance in dynamic.items():
                if clearance is not None:
                    terrain_fees[segment] = assessment(round(building_areas[segment], 2),
                                                       round(dynamic_breach[segment], 2), round(clearance, 2))[0]
        assessments = {segment: assessment(csv_rows[segment]['enc_area'], csv_rows[segment]['fouling_breach'], csv_rows[segment]['min_clr']) for segment in IDS}

        def within_tolerance(segment):
            row = csv_rows[segment]
            terrain_fee = terrain_fees[segment]
            if terrain_fee is None:
                return False
            error = abs(row['assess_usd'] - assessments[segment][0])
            terrain_error = abs(row['assess_usd'] - terrain_fee)
            # Two-decimal inputs and integer rates give whole cents. Ignore binary roundoff at the limit.
            if formatted:
                error = round(error, 2)
                terrain_error = round(terrain_error, 2)
            return (error <= (2 if row['enc_area'] == 0 else 50)
                    and terrain_error <= (2 if terrain_fee == 0 else 5000))

        for name, selected in (('T06', IDS[:3]), ('T07', IDS[3:])):
            record(name, all(within_tolerance(segment) for segment in selected),
                   {segment: {'reported': csv_rows[segment]['assess_usd'], 'formula': assessments[segment][0],
                              'terrain_fee': terrain_fees[segment]} for segment in selected})
        record('P02', all(csv_rows[segment]['status'] == references['csv'][segment]['status'] == assessments[segment][1] for segment in IDS),
               {segment: {'reported': csv_rows[segment]['status'], 'formula': assessments[segment][1]} for segment in IDS})
        consistency = {
            segment: {'segment_area_delta': abs(csv_rows[segment]['seg_area'] - segments[segment].area),
                      'building_area_delta': abs(csv_rows[segment]['enc_area'] - building_areas[segment]),
                      'breach_attribute_delta': abs(csv_rows[segment]['fouling_breach'] - breach_attributes[segment])}
            for segment in IDS
        } if geometry_valid else {}
        record('P03', geometry_valid and not any(null_breach.values()) and all(value <= 0.50 for row in consistency.values() for value in row.values()), consistency)
    if geometry_valid:
        containment = [geometry.intersection(segments[parent]).area / geometry.area if parent in segments else 0.0 for parent, _, geometry in features]
        permitted_overlap = sum(geometry.intersection(references['permitted']).area for _, _, geometry in features)
        record('P04', min(containment) >= 0.99 and permitted_overlap <= 2.50,
               {'minimum_containment_fraction': min(containment), 'permitted_overlap_m2': permitted_overlap})
        feature_breaches = all(isinstance(breach, (int, float)) and math.isfinite(breach)
                              and abs(breach - round(breach, 2)) < 1e-7
                              and abs(breach - geometry.intersection(references['buffers']).area) <= 1.0
                              for _, breach, geometry in features)
        delivery_details = {
            'exact_two_files': {path.name for path in output_dir.iterdir()} == {GPKG_NAME, CSV_NAME},
            'csv_two_decimals': bool(formatted),
            'gpkg_1_3': metadata['version'] == 10300 and metadata['application_id'] == 1196444487,
            'required_field_types': all(re.fullmatch(r'TEXT(?:\s*\(\s*\d+\s*\))?', metadata[name]['types'].get('segment_id', '')) is not None for name in TABLES)
                                    and metadata[TABLES[1]]['types'].get('fouling_breach_m2') in ('REAL', 'DOUBLE', 'FLOAT'),
            'two_dimensional': all(not geometry.has_z and not geometry.has_m for geometry in list(segments.values()) + [entry[2] for entry in features]),
            'single_part_segments': all(geometry.geom_type == 'Polygon' or len(geometry.geoms) == 1 for geometry in segments.values()),
            'feature_breaches': feature_breaches,
            'csv_breach_geometry': bool(csv_rows) and all(abs(csv_rows[segment]['fouling_breach'] - dynamic_breach[segment]) <= 1.0 for segment in IDS),
        }
    delivery_compliant = bool(delivery_details) and all(delivery_details.values())
    return {
        'scores': scores, 'details': details, 'metrics': metrics, 'vetoes': vetoes,
        'delivery_contract': float(delivery_compliant),
        'delivery_details': delivery_details,
        'passed': all(value == 1.0 for value in scores.values())
                  and delivery_compliant and spatial_accuracy and not vetoes,
    }
