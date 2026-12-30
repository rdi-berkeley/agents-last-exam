import numpy as np
from scipy import ndimage


LIMITS = {1: (317.5, 356.5), 2: (203.5, 340.0), 3: (94.0, 338.5)}
NAMES = {1: 'thyroid_gland', 2: 'trachea', 3: 'esophagus'}
TOLERANCE_MM = 1e-4


def case_scope(labels, affine, reference):
    if (not np.allclose(affine[2, :2], 0, atol=1e-8, rtol=0)
            or not np.allclose(affine[0, 1:3], 0, atol=1e-8, rtol=0)
            or affine[2, 2] == 0 or affine[0, 0] == 0):
        raise RuntimeError('Case-scope inspection requires the supplied axial RAS CT lattice')
    superior = np.arange(labels.shape[2]) * affine[2, 2] + affine[2, 3]
    rightward = np.arange(labels.shape[0]) * affine[0, 0] + affine[0, 3]
    failures = []
    extents = {}

    def slice_index(coordinate):
        matches = np.flatnonzero(np.abs(superior - coordinate) <= TOLERANCE_MM)
        if len(matches) != 1:
            raise RuntimeError('Public case endpoint is not on the supplied CT lattice: ' + str(coordinate))
        return int(matches[0])

    for value, (lower, upper) in LIMITS.items():
        lower_index, upper_index = slice_index(lower), slice_index(upper)
        occupied = np.any(labels == value, axis=(0, 1))
        observed = superior[occupied]
        outside = observed[(observed < lower - TOLERANCE_MM) | (observed > upper + TOLERANCE_MM)]
        missing_endpoints = [coordinate for coordinate, index in ((lower, lower_index), (upper, upper_index))
                             if not occupied[index]]
        extents[NAMES[value]] = {'min_s_mm': float(observed.min()) if len(observed) else None,
                                'max_s_mm': float(observed.max()) if len(observed) else None,
                                'outside_s_mm': outside.tolist(), 'missing_endpoints_s_mm': missing_endpoints}
        if len(outside):
            failures.append(NAMES[value] + ': foreground outside the inclusive S limits')
        if missing_endpoints:
            failures.append(NAMES[value] + ': missing an inclusive terminal slice')

    in_scope = {name: not (item['outside_s_mm'] or item['missing_endpoints_s_mm'])
                for name, item in extents.items()}
    branches = []
    terminal_split = None
    for coordinate in np.arange(205.0, 223.0 + TOLERANCE_MM, 1.5):
        index = slice_index(coordinate)
        components, count = ndimage.label(reference[:, :, index] == 2, structure=np.ones((3, 3)))
        if count != 2:
            raise RuntimeError('Frozen reference does not identify two separated main bronchi at S=' + str(coordinate))
        ranges = sorted((float(rightward[np.any(components == component, axis=1)].min()),
                         float(rightward[np.any(components == component, axis=1)].max()))
                        for component in range(1, count + 1))
        if ranges[0][1] >= ranges[1][0]:
            raise RuntimeError('Frozen branch separation cannot support a physical R-side test')
        separator = (ranges[0][1] + ranges[1][0]) / 2
        present = np.any(labels[:, :, index] == 2, axis=1)
        left_present = bool(np.any(present & (rightward < separator)))
        right_present = bool(np.any(present & (rightward > separator)))
        branches.append({'s_mm': float(coordinate), 'left_present': left_present,
                         'right_present': right_present, 'separator_r_mm': separator})
        if not left_present or not right_present:
            in_scope['trachea'] = False
            failures.append('trachea: missing a required main bronchus at S=' + str(coordinate))
        if coordinate == 205.0:
            terminal_split = separator
    terminal = slice_index(203.5)
    present = np.any(labels[:, :, terminal] == 2, axis=1)
    left_present = bool(np.any(present & (rightward < terminal_split)))
    right_present = bool(np.any(present & (rightward >= terminal_split)))
    branches.append({'s_mm': 203.5, 'left_present': left_present, 'right_present': right_present,
                     'separator_r_mm': terminal_split})
    if not left_present or right_present:
        in_scope['trachea'] = False
        failures.append('trachea: S=203.5 must contain the patient-left main bronchus only')
    return not failures, {'failures': failures, 'extents': extents, 'branches': branches, 'in_scope': in_scope}
