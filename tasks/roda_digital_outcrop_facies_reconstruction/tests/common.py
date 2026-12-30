import errno
import json
from pathlib import Path
import stat

import numpy as np

SITES = ('Las_Forcas', 'Meander')
NAMES = {'NULL': 0, 'F2a': 3, 'F2b': 4, 'F2c': 5, 'F2d': 6, 'TD': 7,
         'Tidal dunes and bars': 7, 'FA3': 8, 'FA4': 9}
SEMANTICS = {name.casefold(): code for name, code in NAMES.items()}
SEMANTICS.update({str(code): code for code in NAMES.values()})


class CandidateError(ValueError):
    pass


def read_candidate_bytes(path):
    try:
        return path.read_bytes()
    except (FileNotFoundError, NotADirectoryError) as error:
        raise CandidateError(f'Missing candidate file: {path}') from error


def require_regular_file(path):
    try:
        mode = path.stat().st_mode
    except (FileNotFoundError, NotADirectoryError) as error:
        raise CandidateError(f'Missing candidate file: {path}') from error
    if not stat.S_ISREG(mode):
        raise CandidateError(f'Not a regular candidate file: {path}')


def resolve_candidate_path(path):
    try:
        return path.resolve()
    except (RuntimeError, ValueError) as error:
        raise CandidateError(f'Invalid candidate path: {path}') from error
    except OSError as error:
        if error.errno == errno.ELOOP:
            raise CandidateError(f'Cyclic candidate path: {path}') from error
        raise


def read_manifest(root):
    try:
        path = output_file(root, 'deliverables.json', '.json')
        manifest = json.loads(read_candidate_bytes(path))
        if not isinstance(manifest, dict) or not isinstance(manifest.get('sites'), dict):
            raise CandidateError('Manifest must contain a sites object')
        return manifest['sites']
    except (ValueError, RecursionError) as error:
        raise CandidateError(f'Unreadable manifest: {error}') from error


def site_spec(manifest, site):
    specification = manifest.get(site)
    if not isinstance(specification, dict):
        raise CandidateError(f'Missing or malformed site {site}')
    return specification


def output_file(root, value, suffix=None):
    if not isinstance(value, str) or not value or Path(value).is_absolute():
        raise CandidateError('Deliverable paths must be nonempty relative paths')
    root = Path(root).resolve()
    path = root / value
    try:
        resolved = resolve_candidate_path(path)
        if root not in resolved.parents:
            raise CandidateError(f'Missing or escaping output file: {value}')
        require_regular_file(path)
        current = path
        while current != root:
            if stat.S_ISLNK(current.lstat().st_mode):
                raise CandidateError(f'Symbolic link is not an output file: {value}')
            current = current.parent
        if suffix and resolved.suffix.lower() != suffix:
            raise CandidateError(f'Expected {suffix}: {value}')
    except (FileNotFoundError, NotADirectoryError, ValueError) as error:
        raise CandidateError(str(error)) from error
    return resolved


def coordinate_matrix(specification):
    try:
        matrix = np.asarray(specification.get('coordinate_transform', np.eye(4)), dtype=float)
        if matrix.shape != (4, 4) or not np.isfinite(matrix).all():
            raise ValueError('Expected a finite 4 by 4 matrix')
        if not np.allclose(matrix[3], [0, 0, 0, 1], rtol=0, atol=1e-12):
            raise ValueError('Transform must be affine')
        return matrix
    except (ValueError, TypeError) as error:
        raise CandidateError(f'Invalid coordinate_transform: {error}') from error


def semantic_values(values, specification):
    if values.ndim != 1 or not np.issubdtype(values.dtype, np.number):
        raise CandidateError('Facies must be a scalar numeric array')
    if not np.isfinite(values).all() or not np.equal(values, np.rint(values)).all():
        raise CandidateError('Facies array must contain finite integers')
    result = np.zeros(len(values), dtype=np.int16)
    for code in NAMES.values():
        result[values == code] = code
    mapping = specification.get('code_map')
    if mapping is not None:
        if not isinstance(mapping, dict):
            raise CandidateError('code_map must be an object')
        for source, target in mapping.items():
            try:
                source_code = int(source)
            except (ValueError, TypeError, OverflowError) as error:
                raise CandidateError('code_map keys must be integers') from error
            target_name = str(target).strip().casefold()
            code = SEMANTICS.get(target_name, 0)
            result[values == source_code] = code
    return result


def mean_iou(prediction, truth, keep):
    if prediction.shape != truth.shape or keep.shape != truth.shape:
        raise RuntimeError('Query/reference alignment failure')
    classes = np.unique(truth[keep])
    if not len(classes) or not set(classes).issubset(set(NAMES.values()) - {0}):
        raise RuntimeError('Invalid protected reference classes')
    details = {}
    for code in classes:
        expected = truth[keep] == code
        actual = prediction[keep] == code
        intersection = int(np.count_nonzero(expected & actual))
        union = int(np.count_nonzero(expected | actual))
        details[str(int(code))] = {'intersection': intersection, 'union': union,
                                   'iou': intersection / union}
    return float(np.mean([entry['iou'] for entry in details.values()])), details
