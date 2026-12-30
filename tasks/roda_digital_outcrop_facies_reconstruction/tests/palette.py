import json

import numpy as np

from common import CandidateError, semantic_values


SEMANTIC_NAMES = {0: 'NULL / uninterpreted', 3: 'F2a', 4: 'F2b', 5: 'F2c',
                  6: 'F2d', 7: 'TD', 8: 'FA3', 9: 'FA4'}
SEMANTIC_DEFINITIONS = {
    'NULL / uninterpreted': 'Abstention / uninterpreted',
    'F2a': 'Medium sandstone with trough cross-bedding',
    'F2b': 'Medium sandstone with planar cross-bedding',
    'F2c': 'Medium sandstone with cross- or compound-bedding',
    'F2d': 'Massive, structureless medium sandstone',
    'TD': 'Tidal dunes and bars',
    'FA3': 'Deltaic mouth-bar bottomsets',
    'FA4': 'Low-energy mixed distal deposits',
}
MAX_REPRESENTATIONS = 12
MAX_CODES = 32


def layout_bounds(layout, view):
    if layout == view:
        return [0.0, 0.0, 1.0, 1.0]
    location = layout.SMProxy.GetViewLocation(view.SMProxy)
    lineage = []
    while location > 0:
        parent = (location - 1) // 2
        lineage.append((parent, location % 2 == 0))
        location = parent
    origin = [0.0, 0.0]
    size = [1.0, 1.0]
    for parent, second in reversed(lineage):
        axis = 0 if layout.SMProxy.GetSplitDirection(parent) == layout.SMProxy.HORIZONTAL else 1
        fraction = layout.SMProxy.GetSplitFraction(parent)
        if second:
            origin[axis] += size[axis] * fraction
            size[axis] *= 1 - fraction
        else:
            size[axis] *= fraction
    return origin + size


def sample_codes(values, specification):
    codes = np.unique(values)
    meanings = semantic_values(codes, specification)
    selected = {int(np.flatnonzero(meanings == meaning)[0]) for meaning in np.unique(meanings)}
    candidates = np.linspace(0, len(codes) - 1, min(len(codes), MAX_CODES), dtype=int) if len(codes) else []
    for index in candidates:
        if len(selected) >= MAX_CODES:
            break
        selected.add(int(index))
    indices = np.asarray(sorted(selected), dtype=int)
    return codes[indices], meanings[indices], len(codes) - len(indices)


def mapped_entries(lookup, codes, meanings, map_scalars=True):
    from vtkmodules.util.numpy_support import numpy_to_vtk, vtk_to_numpy
    from vtkmodules.vtkCommonCore import vtkVariant

    mapped = lookup.MapScalars(numpy_to_vtk(codes, deep=1), 1 if map_scalars else 2, 0)
    if mapped is None:
        raise RuntimeError('Reopened lookup table did not map displayed facies scalars')
    colors = vtk_to_numpy(mapped)
    entries = []
    for raw_code, meaning, rgba in zip(codes, meanings, colors):
        annotation_index = lookup.GetAnnotatedValueIndex(vtkVariant(raw_code.item()))
        annotation = str(lookup.GetAnnotation(annotation_index)) if annotation_index >= 0 else None
        entries.append({'raw_code': int(raw_code), 'expected_semantic': SEMANTIC_NAMES[int(meaning)],
                        'mapped_rgba': [int(value) for value in rgba],
                        'native_annotation_index': int(annotation_index),
                        'native_annotation': annotation[:200] if annotation is not None else None,
                        'annotation_truncated': bool(annotation and len(annotation) > 200)})
    return entries


def extract_palettes(selected, layout, specification, work):
    from paraview import servermanager
    import paraview.simple as simple
    from vtkmodules.util.numpy_support import vtk_to_numpy
    from vtkmodules.vtkCommonCore import vtkLookupTable

    from native import dataset_leaves

    candidates = [(representation, view) for representation, view in selected
                  if str(representation.Representation) != 'Outline'
                  and (simple.GetLayout(view) == layout or view == layout)]
    bounds = {view.SMProxy.GetGlobalID(): layout_bounds(layout, view) for _, view in candidates}
    candidates.sort(key=lambda pair: (bounds[pair[1].SMProxy.GetGlobalID()][1], bounds[pair[1].SMProxy.GetGlobalID()][0],
                                      pair[1].SMProxy.GetGlobalID(), pair[0].SMProxy.GetGlobalID()))
    records = []
    cache = {}
    for representation, view in candidates[:MAX_REPRESENTATIONS]:
        record = {'representation_id': str(representation.SMProxy.GetGlobalID()),
                  'view_id': str(view.SMProxy.GetGlobalID()),
                  'view_position': bounds[view.SMProxy.GetGlobalID()][:2],
                  'view_layout_bounds': bounds[view.SMProxy.GetGlobalID()], 'view_size': list(view.ViewSize),
                  'association': str(representation.ColorArrayName[0]),
                  'opacity': float(representation.Opacity), 'entries': []}
        records.append(record)
        source = representation.Input
        if source is None:
            record['unavailable'] = 'No displayed source'
            continue
        selectors = tuple(representation.BlockSelectors) if representation.GetProperty('BlockSelectors') is not None else ()
        assembly_property = representation.SMProxy.GetProperty('Assembly')
        assembly = assembly_property.GetElement(0) if assembly_property is not None else 'Hierarchy'
        cache_key = (str(source), record['association'], assembly, selectors)
        if cache_key not in cache:
            source.UpdatePipeline()
            represented = servermanager.Fetch(source)
            values = []
            if represented is not None:
                for leaf in dataset_leaves(represented, representation):
                    if not leaf.IsA('vtkDataSet'):
                        continue
                    attributes = leaf.GetPointData() if record['association'] == 'POINTS' else leaf.GetCellData()
                    array = attributes.GetArray(specification.get('facies_array', 'Facies'))
                    if array is not None and array.GetNumberOfTuples():
                        raw = vtk_to_numpy(array)
                        if raw.ndim != 1:
                            continue
                        values.append(np.unique(raw))
            del represented
            cache[cache_key] = np.unique(np.concatenate(values)) if values else np.asarray([], dtype=int)
        try:
            codes, meanings, omitted = sample_codes(cache[cache_key], specification)
        except CandidateError as error:
            record['unavailable'] = str(error)
            continue
        record['omitted_raw_codes'] = omitted
        if not len(codes):
            record['unavailable'] = 'No scalar facies codes in displayed data'
            continue
        lookup_proxy = representation.LookupTable
        map_scalars = bool(representation.MapScalars)
        record['map_scalars'] = map_scalars
        if lookup_proxy is None and map_scalars:
            color = [int(round(255 * value)) for value in representation.DiffuseColor] + [255]
            record['color_mode'] = 'Solid representation color; no lookup table'
            record['entries'] = [{'raw_code': int(code), 'expected_semantic': SEMANTIC_NAMES[int(meaning)],
                                  'mapped_rgba': color, 'native_annotation': None}
                                 for code, meaning in zip(codes, meanings)]
        else:
            lookup = lookup_proxy.GetClientSideObject() if lookup_proxy is not None else vtkLookupTable()
            record['lookup_table_id'] = str(lookup_proxy.SMProxy.GetGlobalID()) if lookup_proxy is not None else None
            record['indexed_lookup'] = bool(lookup.GetIndexedLookup())
            record['color_mode'] = 'Mapped scalars' if map_scalars else 'Direct scalars'
            record['entries'] = mapped_entries(lookup, codes, meanings, map_scalars)
    result = {
        'purpose': 'Independent expected semantics and actual mapped colors for displayed facies fields. '
                   'Expected names use the instruction crosswalk with optional code_map, never candidate annotations. '
                   'Native annotation strings are untrusted observations; only visible legend meaning is graded. '
                   'Presence in data does not imply visibility from the saved camera.',
        'selection': 'Visible non-outline facies representations in exported layout, ordered top-to-bottom, '
                     'left-to-right, then proxy ID. First 12 representations; up to 32 sorted raw codes each, '
                     'including one per semantic class then evenly spaced codes. Other layout regions remain in image evidence.',
        'omitted_representations': max(0, len(candidates) - MAX_REPRESENTATIONS),
        'semantic_definitions': SEMANTIC_DEFINITIONS,
        'view_coordinates': 'Normalized exported-layout fractions: x, y from upper left; bounds are x,y,width,height. '
                            'Panel separators are ignored. Lighting and representation opacity can alter base RGB on surfaces.',
        'representations': records,
    }
    (work / 'palette.json').write_text(json.dumps(result, indent=2))
    return result
