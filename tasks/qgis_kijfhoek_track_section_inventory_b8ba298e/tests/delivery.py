import csv
import math
import shutil
import sqlite3
import struct
import tempfile
from collections import defaultdict
from pathlib import Path

from shapely import wkb
from shapely.errors import ShapelyError

from geometry import EPSILON


def candidate_database_error(error):
    message = str(error).lower()
    if any(fragment in message for fragment in ('not a database', 'malformed', 'no such table', 'no such column', 'no such function')):
        return {'ok': False, 'reason': 'Unreadable GeoPackage schema: ' + str(error)[:250]}
    raise error


def read_layer(path):
    path = Path(path)
    if not path.is_file():
        return [], {'ok': False, 'reason': 'Missing spoor.gpkg'}
    database = sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True)
    try:
        metadata = database.execute(
            "SELECT column_name,geometry_type_name,srs_id FROM gpkg_geometry_columns WHERE table_name='spoorbanen'"
        ).fetchone()
        if metadata is None:
            return [], {'ok': False, 'reason': 'Missing spoorbanen geometry layer'}
        geometry_column, geometry_type, spatial_id = metadata
        registration = database.execute(
            "SELECT data_type,srs_id FROM gpkg_contents WHERE table_name='spoorbanen'"
        ).fetchall()
        if registration != [('features', spatial_id)]:
            return [], {'ok': False, 'reason': 'Missing or inconsistent GeoPackage feature registration'}
        columns = database.execute('PRAGMA table_info(spoorbanen)').fetchall()
        field_types = {column[1]: column[2].upper().strip() for column in columns}
        if geometry_column not in field_types:
            return [], {'ok': False, 'reason': 'Missing declared geometry column'}
        primary_key = next((column[1] for column in columns if column[5]), None)
        authority = database.execute(
            'SELECT organization,organization_coordsys_id FROM gpkg_spatial_ref_sys WHERE srs_id=?', (spatial_id,)
        ).fetchone()
        epsg = str(authority[1]) if authority and str(authority[0]).upper() == 'EPSG' else None
        cursor = database.execute('SELECT * FROM spoorbanen')
        names = [description[0] for description in cursor.description]
        features, invalid_rows = [], []
        for row_index, record in enumerate(cursor):
            properties = dict(zip(names, record))
            raw_geometry = properties.pop(geometry_column)
            try:
                if not isinstance(raw_geometry, (bytes, bytearray, memoryview)):
                    raise ValueError('Geometry is not a binary GeoPackage value')
                binary = bytes(raw_geometry)
                if len(binary) < 8 or binary[:2] != b'GP' or binary[2] != 0:
                    raise ValueError('Invalid GeoPackage geometry header')
                flags = binary[3]
                envelope = (flags >> 1) & 7
                if envelope not in (0, 1, 2, 3, 4):
                    raise ValueError('Invalid geometry envelope')
                byte_order = '<' if flags & 1 else '>'
                if struct.unpack(byte_order + 'i', binary[4:8])[0] != spatial_id:
                    raise ValueError('Geometry SRID differs from layer')
                offset = 8 + {0: 0, 1: 32, 2: 48, 3: 48, 4: 64}[envelope]
                geometry = wkb.loads(binary[offset:])
                if (geometry.geom_type not in ('LineString', 'MultiLineString') or geometry.is_empty
                        or not geometry.is_valid or not math.isfinite(geometry.length)):
                    raise ValueError('Invalid line geometry')
                features.append((properties, geometry))
            except (ValueError, TypeError, struct.error, ShapelyError) as error:
                invalid_rows.append({'row': row_index, 'fid': properties.get(primary_key),
                                     'properties': properties, 'reason': str(error)[:250]})
        return features, {'ok': True, 'epsg': epsg, 'geomtype': geometry_type,
                          'field_types': field_types, 'invalid_rows': invalid_rows,
                          'actual_geometry_types': sorted({geometry.geom_type for _, geometry in features})}
    except sqlite3.DatabaseError as error:
        return [], candidate_database_error(error)
    finally:
        database.close()


def finite_number(value):
    try:
        number = float(value)
        return number if math.isfinite(number) else None
    except (ValueError, TypeError, OverflowError):
        return None


def schema_check(info):
    field_types = info['field_types']
    identifier_type = field_types.get('sid', '')
    length_type = field_types.get('len_m', '')
    return (info['geomtype'].upper() == 'LINESTRING' and info['epsg'] == '28992'
            and all(kind == 'LineString' for kind in info['actual_geometry_types'])
            and any(kind in identifier_type for kind in ('CHAR', 'TEXT', 'CLOB'))
            and any(kind in length_type for kind in ('REAL', 'FLOA', 'DOUB')))


def attribute_check(features, invalid_rows):
    seen, failures = set(), 0
    records = [(properties, geometry.length) for properties, geometry in features]
    records.extend((record['properties'], None) for record in invalid_rows)
    for properties, length in records:
        identifier = properties.get('sid')
        reported_length = finite_number(properties.get('len_m'))
        valid = isinstance(identifier, str) and bool(identifier.strip()) and identifier not in seen
        if isinstance(identifier, str):
            seen.add(identifier)
        valid = valid and reported_length is not None
        if valid and length is not None:
            valid = abs(reported_length - length) <= max(0.5, 0.01 * length) + EPSILON
        failures += not valid
    return bool(records) and not failures, failures


def row_correspondence(actual, expected, tolerance):
    if len(actual) != len(expected):
        return False
    actual_groups, expected_groups = defaultdict(list), defaultdict(list)
    for rows, groups in ((actual, actual_groups), (expected, expected_groups)):
        for identifier, value in rows:
            number = finite_number(value)
            if number is None:
                return False
            groups[identifier].append(number)
    if actual_groups.keys() != expected_groups.keys():
        return False
    for identifier, expected_values in expected_groups.items():
        actual_values = actual_groups[identifier]
        if len(actual_values) != len(expected_values):
            return False
        if any(abs(first - second) > tolerance + EPSILON
               for first, second in zip(sorted(actual_values), sorted(expected_values))):
            return False
    return True


def csv_check(path, features, invalid_rows):
    expected = [(str(properties.get('sid')), properties.get('len_m')) for properties, _ in features]
    expected.extend((str(record['properties'].get('sid')), record['properties'].get('len_m')) for record in invalid_rows)
    if not Path(path).is_file():
        return False, 'Missing spoor.csv'
    try:
        with Path(path).open(encoding='utf-8-sig', newline='') as handle:
            rows = list(csv.reader(handle, strict=True))
    except (UnicodeError, csv.Error) as error:
        return False, 'Unreadable CSV: ' + str(error)[:250]
    if not rows or rows[0] != ['sid', 'len_m'] or any(len(row) != 2 for row in rows[1:]):
        return False, 'CSV header or row schema differs'
    matched = bool(expected) and row_correspondence(rows[1:], expected, 0.05)
    return matched, 'Numeric row multiset agrees' if matched else 'CSV rows differ from layer'


def project_correspondence(result, moved_gpkg, features, invalid_rows):
    for layer in result['layers']:
        source = layer['source'].split('|')
        if (Path(source[0]).resolve() != Path(moved_gpkg).resolve() or 'layername=spoorbanen' not in source[1:]
                or layer['provider'] != 'ogr' or layer['crs'] != 'EPSG:28992'
                or layer['readonly'] or not layer['editable'] or not layer['rollback']):
            continue
        if layer['count'] != len(features) + len(invalid_rows) or len(layer['rows']) != layer['count']:
            continue
        invalid_by_id = {record['fid']: record for record in invalid_rows}
        if None in invalid_by_id or len(invalid_by_id) != len(invalid_rows):
            continue
        expected, actual, good = [], [], True
        for properties, geometry in features:
            expected.append(((str(properties.get('sid')), geometry.wkb_hex), properties.get('len_m')))
        for record in layer['rows']:
            if record['fid'] in invalid_by_id:
                original = invalid_by_id.pop(record['fid'])['properties']
                if not row_correspondence([(str(record['sid']), record['len_m'])],
                                          [(str(original.get('sid')), original.get('len_m'))], 1e-7):
                    good = False
                    break
            else:
                try:
                    geometry = wkb.loads(bytes.fromhex(record['wkb']))
                except (ValueError, TypeError, ShapelyError):
                    good = False
                    break
                actual.append(((str(record['sid']), geometry.wkb_hex), record['len_m']))
        if good and not invalid_by_id and row_correspondence(actual, expected, 1e-7):
            return True
    return False


def section_record_check(sections):
    parts_by_feature = defaultdict(int)
    for section in sections:
        parts_by_feature[section['source_feature']] += 1
    return sorted(source for source, count in parts_by_feature.items() if count > 1)


def native_checks(directory, features, info, probe, sections):
    directory = Path(directory)
    invalid_rows = info['invalid_rows']
    schema = schema_check(info)
    attributes, attribute_failures = attribute_check(features, invalid_rows)
    merged_records = section_record_check(sections)
    csv_agreement, csv_reason = csv_check(directory / 'spoor.csv', features, invalid_rows)
    scores = {'schema': float(schema), 'attributes': float(attributes and not merged_records), 'csv_agreement': float(csv_agreement),
              'relocated_editable_project': 0.0, 'project_crs': 0.0}
    details = {'attribute_failure_rows': attribute_failures, 'merged_section_record_count': len(merged_records),
               'merged_section_record_examples': merged_records[:8], 'csv': csv_reason, 'project': 'Missing project.qgz'}
    if (directory / 'project.qgz').is_file():
        with tempfile.TemporaryDirectory(prefix='relocated-inventory-') as temporary:
            moved = Path(temporary)
            for filename in ('spoor.gpkg', 'project.qgz'):
                shutil.copyfile(directory / filename, moved / filename)
            result = probe(moved / 'project.qgz', moved / 'spoor.gpkg',
                           expected_count=len(features) + len(invalid_rows),
                           malformed_rows={record['fid'] for record in invalid_rows})
            scores['relocated_editable_project'] = float(result['read'] and project_correspondence(
                result, moved / 'spoor.gpkg', features, invalid_rows))
            scores['project_crs'] = float(result['read'] and result['crs'] == 'EPSG:28992')
            details['project'] = {'read': result['read'], 'crs': result['crs'],
                                  'matching_layers_inspected': len(result['layers']),
                                  'correspondence': bool(scores['relocated_editable_project']),
                                  'reason': result.get('reason'), 'diagnostics': result.get('diagnostics', [])}
    return scores, details


def native_layer_check(path, layer_probe):
    with tempfile.TemporaryDirectory(prefix='native-inventory-') as temporary:
        moved = Path(temporary) / 'spoor.gpkg'
        shutil.copyfile(path, moved)
        return layer_probe(moved)
