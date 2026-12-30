import numpy as np


def mask_equal_on_lattice(samples, extent, spatial, target_spatial, expected):
    relative = np.linalg.solve(target_spatial, spatial)
    if not np.isfinite(relative).all():
        return False
    rounded = np.rint(relative)
    if not np.allclose(relative, rounded, atol=0.0001, rtol=0):
        return False
    axes = rounded[:3, :3].astype(np.int64)
    if not (np.all(np.abs(axes).sum(axis=0) == 1) and np.all(np.abs(axes).sum(axis=1) == 1)):
        return False
    if not np.array_equal(rounded[3], [0, 0, 0, 1]):
        return False
    positions = np.argwhere(samples != 0)[:, ::-1]
    if len(positions) != np.count_nonzero(expected):
        return False
    positions += np.asarray(extent[::2], dtype=np.int64)
    mapped = positions @ axes.T + rounded[:3, 3].astype(np.int64)
    if np.any(mapped < 0) or np.any(mapped >= np.asarray(expected.shape[::-1])):
        return False
    return bool(expected[tuple(mapped[:, ::-1].T)].all())
