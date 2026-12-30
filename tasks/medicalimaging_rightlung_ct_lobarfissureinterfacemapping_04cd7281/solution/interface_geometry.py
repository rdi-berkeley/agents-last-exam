"""Native shared-face model semantics for right lung label maps."""
import numpy as np

INTERFACES = {
    "horizontal": {"pairs": ((1, 2),), "node": "RightHorizontalFissureInterface"},
    "oblique": {"pairs": ((1, 3), (2, 3)), "node": "RightObliqueFissureInterface"},
}
AXES = ("I", "J", "K")


def shared_faces(labels):
    """Return per-interface lists of lower IJK indices, in positive axis order."""
    result = {name: [] for name in INTERFACES}
    for axis in range(3):
        lo, hi = [slice(None)] * 3, [slice(None)] * 3
        lo[axis], hi[axis] = slice(None, -1), slice(1, None)
        first, second = labels[tuple(lo)], labels[tuple(hi)]
        for name, spec in INTERFACES.items():
            valid = np.zeros(first.shape, dtype=bool)
            for first_code, second_code in spec["pairs"]:
                valid |= ((first == first_code) & (second == second_code)) | ((first == second_code) & (second == first_code))
            result[name].append(np.argwhere(valid))
    return result


def axis_areas(affine):
    linear = np.asarray(affine)[:3, :3]
    return np.array([
        np.linalg.norm(np.cross(linear[:, (axis + 1) % 3], linear[:, (axis + 2) % 3]))
        for axis in range(3)
    ])


def index_to_world(indices, affine):
    transform = np.asarray(affine)
    return np.asarray(indices) @ transform[:3, :3].T + transform[:3, 3]


def world_centers(faces, affine):
    groups = []
    for axis, indices in enumerate(faces):
        data = indices.astype(float)
        data[:, axis] += 0.5
        groups.append(index_to_world(data, affine))
    return groups


def quads_in_world(faces, affine):
    quads = []
    for axis, indices in enumerate(faces):
        transverse_first, transverse_second = [(axis + 1) % 3, (axis + 2) % 3]
        offsets = np.zeros((4, 3), dtype=float)
        offsets[:, axis] = 0.5
        offsets[:, transverse_first] = [-0.5, 0.5, 0.5, -0.5]
        offsets[:, transverse_second] = [-0.5, -0.5, 0.5, 0.5]
        quads.append(index_to_world(indices[:, None, :] + offsets[None, :, :], affine))
    return np.concatenate(quads, axis=0)


def interface_measurements(groups, affine):
    areas = axis_areas(affine)
    values = {}
    for key, faces in groups.items():
        count = np.array([len(indices) for indices in faces])
        components = count * areas
        area = float(components.sum())
        moments = sum(axis_weight * centers.sum(axis=0) for axis_weight, centers in zip(areas, world_centers(faces, affine)))
        centroid = (moments / area).tolist() if area else None
        values[key] = {
            "face_count": int(count.sum()),
            "face_counts_ijk": {axis: int(value) for axis, value in zip(AXES, count)},
            "area_mm2": area,
            "areas_ijk_mm2": {axis: float(value) for axis, value in zip(AXES, components)},
            "centroid_ras_mm": centroid,
        }
    return values

