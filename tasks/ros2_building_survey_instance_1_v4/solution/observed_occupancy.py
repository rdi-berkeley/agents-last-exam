from dataclasses import replace
import math

import numpy as np


def observed_occupancy(occupancy, points, ground_z, body_height_m=0.68):
    """Retain claims backed by measured ground or body-height surfaces."""
    if not math.isfinite(ground_z):
        raise ValueError('Ground datum must be finite.')
    if not math.isfinite(body_height_m) or body_height_m <= 0.03:
        raise ValueError('Body height must exceed the ground band.')
    if not {'x', 'y', 'z'}.issubset(points.dtype.names or ()):
        raise ValueError('Surface points must contain XYZ fields.')
    ground_returns = np.zeros(occupancy.cells.shape, dtype=bool)
    obstacle_returns = np.zeros(occupancy.cells.shape, dtype=np.uint32)
    origin_x, origin_y, origin_yaw = occupancy.origin
    cosine, sine = math.cos(origin_yaw), math.sin(origin_yaw)
    height, width = occupancy.cells.shape
    for offset in range(0, len(points), 65536):
        block = points[offset:offset + 65536]
        coordinates = np.column_stack([block[name] for name in ('x', 'y', 'z')]).astype(np.float64)
        if not np.isfinite(coordinates).all():
            raise ValueError('Surface points must be finite.')
        delta_x = coordinates[:, 0] - origin_x
        delta_y = coordinates[:, 1] - origin_y
        local_x = (cosine * delta_x + sine * delta_y) / occupancy.resolution
        local_y = (-sine * delta_x + cosine * delta_y) / occupancy.resolution
        inside = (local_x >= 0) & (local_x < width) & (local_y >= 0) & (local_y < height)
        columns = np.floor(local_x[inside]).astype(np.int64)
        rows = np.floor(local_y[inside]).astype(np.int64)
        elevations = coordinates[inside, 2] - ground_z
        ground = np.abs(elevations) <= 0.03
        obstacle = (elevations > 0.03) & (elevations <= body_height_m)
        ground_returns[rows[ground], columns[ground]] = True
        np.add.at(obstacle_returns, (rows[obstacle], columns[obstacle]), 1)
    cells = occupancy.cells.copy()
    free = (cells >= 0) & (cells <= 25)
    occupied = cells >= 65
    cells[(free & ~ground_returns) | (occupied & (obstacle_returns < 3))] = -1
    return replace(occupancy, cells=cells)
