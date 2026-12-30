import bz2
import csv
import gzip
import io
import math
from pathlib import PurePosixPath
import re
import xml.etree.ElementTree as ET
import zlib

import nrrd
import numpy as np

from scoring import checked, decoding_errors, parse_json, require, scene_archive


def fields(data, strings=(), booleans=(), numbers=(), vectors=None):
    require(isinstance(data, dict), 'Expected JSON object')
    for key in strings:
        if key in data:
            require(isinstance(data[key], str), f'{key} must be a string')
    for key in booleans:
        if key in data:
            require(type(data[key]) is bool, f'{key} must be a boolean')
    for key in numbers:
        if key in data:
            require(type(data[key]) in (int, float) and math.isfinite(data[key]), f'{key} must be numeric')
    for key, length in (vectors or {}).items():
        if key in data:
            value = data[key]
            require(isinstance(value, list) and (length is None or len(value) == length), f'Wrong {key} vector length')
            require(all(type(part) in (int, float) and math.isfinite(part) for part in value), f'{key} must be numeric')


def coded(value):
    return isinstance(value, str) or (isinstance(value, list) and len(value) == 3 and all(isinstance(part, str) for part in value))


def markups_format(payload):
    data = parse_json(payload)
    require(isinstance(data, dict), 'Expected Markups object')
    schema = data.get('@schema')
    require(isinstance(schema, str) and re.fullmatch(r'.*markups-schema-v1\.\d+\.\d+\.json#*', schema.lower()), 'Invalid Markups schema identifier')
    require(isinstance(data.get('markups'), list) and len(data['markups']) == 1, 'Expected one Markups node')
    mark = data['markups'][0]
    fields(mark, strings=('type', 'name', 'coordinateSystem', 'labelFormat'),
           booleans=('locked', 'fixedNumberOfControlPoints'), numbers=('lastUsedControlPointNumber',))
    require(mark.get('type') == 'Fiducial', 'Expected Fiducial Markups')
    require(mark.get('coordinateSystem', 'LPS') in ('RAS', 'LPS'), 'Invalid coordinate system')
    units = mark.get('coordinateUnits', 'mm')
    require(coded(units) and (units == 'mm' or isinstance(units, list) and units[:2] == ['mm', 'UCUM']), 'Invalid coordinate units')
    require(isinstance(mark.get('controlPoints'), list), 'Expected control point array')
    for point in mark['controlPoints']:
        fields(point, strings=('id', 'label', 'description', 'associatedNodeID', 'positionStatus'),
               booleans=('selected', 'locked', 'visibility'), vectors={'position': 3, 'orientation': 9})
        require(point.get('positionStatus', 'defined') in ('undefined', 'preview', 'defined', 'missing'), 'Invalid position status')
    if 'display' in mark:
        fields(mark['display'], strings=('glyphType', 'snapMode'),
               booleans=('visibility', 'propertiesLabelVisibility', 'pointLabelsVisibility', 'useGlyphScale',
                         'sliceProjection', 'sliceProjectionUseFiducialColor', 'sliceProjectionOutlinedBehindSlicePlane',
                         'handlesInteractive', 'translationHandleVisibility', 'rotationHandleVisibility', 'scaleHandleVisibility'),
               numbers=('opacity', 'textScale', 'glyphScale', 'glyphSize', 'sliceProjectionOpacity', 'lineThickness',
                        'lineColorFadingStart', 'lineColorFadingEnd', 'lineColorFadingSaturation', 'lineColorFadingHueOffset', 'interactionHandleScale'),
               vectors={'color': 3, 'selectedColor': 3, 'activeColor': 3, 'sliceProjectionColor': 3})
    if 'measurements' in mark:
        require(isinstance(mark['measurements'], list), 'Expected measurements array')
        for measurement in mark['measurements']:
            fields(measurement, strings=('name', 'description', 'printFormat'), booleans=('enabled',),
                   numbers=('value',), vectors={'controlPointValues': None})
            for key in ('units', 'quantityCode', 'derivationCode', 'methodCode'):
                if key in measurement:
                    require(coded(measurement[key]), f'Invalid measurement {key}')
    return True


def nrrd_format(payload, resolve=None):
    stream = io.BytesIO(payload)
    with decoding_errors(nrrd.NRRDError, UnicodeDecodeError, ValueError):
        header = nrrd.read_header(stream)
    require(all(key in header for key in ('dimension', 'type', 'encoding', 'sizes')), 'Missing NRRD fields')
    require(header['type'] in nrrd.reader._TYPEMAP_NRRD2NUMPY, 'Invalid NRRD scalar type')
    require(header['dimension'] > 0 and len(header['sizes']) == header['dimension'] and np.all(header['sizes'] > 0), 'Invalid NRRD dimensions')
    for key in ('kinds', 'centerings', 'labels', 'units', 'spacings', 'thicknesses', 'axis mins', 'axis maxs', 'axismins', 'axismaxs'):
        if key in header:
            require(len(header[key]) == header['dimension'], f'Wrong NRRD {key} count')
    space_dimension = header.get('space dimension')
    if 'space' in header:
        space_dimension = 4 if header['space'].lower().endswith('-time') else 3
    if 'space origin' in header:
        origin = header['space origin']
        require(origin.ndim == 1 and np.all(np.isfinite(origin)), 'Invalid NRRD space origin')
        require(space_dimension is None or len(origin) == space_dimension, 'Wrong NRRD origin dimension')
        space_dimension = len(origin)
    if 'space directions' in header:
        directions = header['space directions']
        require(directions.ndim == 2 and len(directions) == header['dimension'], 'Wrong NRRD direction count')
        require(space_dimension is None or directions.shape[1] == space_dimension, 'Wrong NRRD direction dimension')
        require(np.all(np.all(np.isfinite(directions), axis=1) | np.all(np.isnan(directions), axis=1)), 'Invalid NRRD direction vector')
    for key, value in header.items():
        if re.fullmatch(r'Segment\d+_(Layer|LabelValue)', key):
            require(re.fullmatch(r'\d+', value) is not None, f'Invalid {key}')
        elif re.fullmatch(r'Segment\d+_Extent', key):
            require(re.fullmatch(r'\s*-?\d+(?:\s+-?\d+){5}\s*', value) is not None, f'Invalid {key}')
    body = stream.read()
    detached = header.pop('data file', header.pop('datafile', None))
    if detached is not None:
        require(isinstance(detached, str) and resolve is not None, 'Missing detached NRRD data')
        body = resolve(detached)
    encoding = header['encoding'].lower()
    if encoding in ('gzip', 'gz'):
        with decoding_errors(gzip.BadGzipFile, EOFError, zlib.error):
            body = gzip.decompress(body)
        header['encoding'] = 'raw'
    elif encoding in ('bzip2', 'bz2'):
        with decoding_errors(OSError, EOFError, ValueError):
            body = bz2.decompress(body)
        header['encoding'] = 'raw'
    elif encoding == 'hex':
        with decoding_errors(ValueError, UnicodeDecodeError):
            body = bytes.fromhex(body.decode('ascii'))
        header['encoding'] = 'raw'
    with decoding_errors(nrrd.NRRDError, ValueError):
        nrrd.read_data(header, io.BytesIO(body), index_order='C')
    return True


def table_format(payload, delimiter):
    with decoding_errors(UnicodeDecodeError, csv.Error):
        rows = csv.reader(io.StringIO(payload.decode('utf-8')), delimiter=delimiter, strict=True)
        for row in rows:
            require(all('\x00' not in value for value in row), 'NUL in table data')
    return True


def scene_format(path):
    with scene_archive(path) as (scene, root, read):
        storage = sorted({scene.parent / value for element in root.iter() for key, value in element.attrib.items()
                          if value and key.lower().startswith('filename')})

        def resolve(parent, name):
            relative = PurePosixPath(name)
            require(not relative.is_absolute() and '..' not in relative.parts and '\\' not in name and ':' not in name, 'External NRRD storage')
            return read(parent / relative)

        for name in storage:
            payload = read(name)
            lower = name.name.lower()
            if lower.endswith(('.nrrd', '.nhdr')):
                nrrd_format(payload, lambda value, parent=name.parent: resolve(parent, value))
            elif lower.endswith('.mrk.json'):
                markups_format(payload)
            elif lower.endswith(('.tsv', '.csv')):
                table_format(payload, '\t' if lower.endswith('.tsv') else ',')
            elif lower.endswith(('.vtp', '.vtu', '.vti', '.vtm')):
                with decoding_errors(ET.ParseError):
                    ET.fromstring(payload)
    return True


def preflight(output):
    def resolve(name):
        relative = PurePosixPath(name)
        require(len(relative.parts) == 1 and relative.name in {entry.name for entry in output.iterdir()}, 'Missing or external NRRD data')
        return (output / name).read_bytes()

    return {
        'seg_nrrd': checked(lambda: nrrd_format((output / 'final.seg.nrrd').read_bytes(), resolve)),
        'markups_exchange': checked(lambda: markups_format((output / 'pore_centers.mrk.json').read_bytes())),
        'scene': checked(lambda: scene_format(output / 'scene.mrb')),
    }
