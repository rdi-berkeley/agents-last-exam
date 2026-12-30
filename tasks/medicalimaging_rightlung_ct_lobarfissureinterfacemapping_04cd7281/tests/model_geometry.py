import numpy as np


def canonical_quads(world, affine):
    points = np.asarray(world, dtype=float)
    if points.ndim != 3 or points.shape[1:] != (4, 3) or not np.isfinite(points).all():
        return None
    indices = (points - affine[:3, 3]) @ np.linalg.inv(affine[:3, :3]).T
    doubled = np.rint(2 * indices).astype(np.int64)
    restored = (doubled / 2) @ affine[:3, :3].T + affine[:3, 3]
    if np.any(np.linalg.norm(points - restored, axis=2) > 0.05 + 1e-9):
        return None
    edges = np.abs(doubled - np.roll(doubled, 1, axis=1))
    if np.any(edges.sum(axis=2) != 2) or np.any(np.count_nonzero(edges, axis=2) != 1):
        return None
    result = [tuple(sorted(map(tuple, quad))) for quad in doubled.tolist()]
    if any(len(set(quad)) != 4 for quad in result):
        return None
    return sorted(result)
