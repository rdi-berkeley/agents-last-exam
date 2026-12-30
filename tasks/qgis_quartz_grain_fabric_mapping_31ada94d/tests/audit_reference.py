"""Read-only measurement audit, separate from candidate scoring and frozen truth."""

import argparse
import hashlib
import json
from pathlib import Path

import numpy as np
import rasterio
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components


def digest(path):
    checksum = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            checksum.update(block)
    return checksum.hexdigest()


def read_ctf(path):
    with Path(path).open(encoding="utf-8", errors="replace") as stream:
        header = {}
        for line in stream:
            columns = line.rstrip().split("\t")
            if columns[:3] == ["Phase", "X", "Y"]:
                names = columns
                break
            if len(columns) == 2:
                header[columns[0]] = columns[1]
        else:
            raise ValueError("CTF measurement header not found")
        table = np.loadtxt(stream, ndmin=2)
    height, width = int(header["YCells"]), int(header["XCells"])
    if table.shape != (height * width, len(names)):
        raise ValueError("CTF measurement count or column count disagrees with header")
    fields = {name: table[:, index].reshape(height, width)
              for index, name in enumerate(names)}
    columns, rows = np.meshgrid(np.arange(width), np.arange(height))
    if not np.allclose(fields["X"], columns * float(header["XStep"]), atol=1e-9):
        raise ValueError("CTF X coordinates do not follow the declared raster")
    if not np.allclose(fields["Y"], rows * float(header["YStep"]), atol=1e-9):
        raise ValueError("CTF Y coordinates do not follow the declared raster")
    if not all(np.isfinite(values).all() for values in fields.values()):
        raise ValueError("CTF contains non-finite measurements")
    return fields, header


def sample_c_axes(euler1, euler2):
    azimuth, tilt = np.deg2rad(euler1), np.deg2rad(euler2)
    tilted = np.stack((np.zeros_like(tilt), -np.sin(tilt), np.cos(tilt)), axis=-1)
    rotated = tilted.copy()
    rotated[..., 0] = -np.sin(azimuth) * tilted[..., 1]
    rotated[..., 1] = np.cos(azimuth) * tilted[..., 1]
    return rotated


def axial_components(axes, valid, threshold_degrees=5.0):
    if axes.shape != valid.shape + (3,):
        raise ValueError("Axis and validity array dimensions disagree")
    positions = np.arange(valid.size).reshape(valid.shape)
    edge_starts, edge_ends = [], []
    for first, second in (
        ((slice(None), slice(None, -1)), (slice(None), slice(1, None))),
        ((slice(None, -1), slice(None)), (slice(1, None), slice(None))),
    ):
        dot_products = np.abs(np.einsum("...i,...i->...", axes[first], axes[second]))
        connected = valid[first] & valid[second] & (
            dot_products >= np.cos(np.deg2rad(threshold_degrees)) - 1e-14)
        edge_starts.append(positions[first][connected])
        edge_ends.append(positions[second][connected])
    starts, ends = np.concatenate(edge_starts), np.concatenate(edge_ends)
    graph = coo_matrix((np.ones(starts.size, dtype=np.uint8), (starts, ends)),
                       shape=(valid.size, valid.size)).tocsr()
    _, labels = connected_components(graph, directed=False)
    labels = labels.reshape(valid.shape) + 1
    return np.where(valid, labels, 0)


def complete_inventory(components, footprint, minimum_cells=64):
    if components.shape != footprint.shape:
        raise ValueError("Footprint and measurement dimensions disagree")
    sizes = np.bincount(components.ravel())
    clipped = np.unique(components[~footprint])
    acquired_edge = np.unique(np.concatenate((components[0], components[-1],
                                             components[:, 0], components[:, -1])))
    ids = np.flatnonzero(sizes >= minimum_cells)
    eligible = np.setdiff1d(ids, np.union1d(clipped, acquired_edge))
    eligible = eligible[eligible != 0]
    labels = np.where(np.isin(components, eligible), components, 0)
    return labels, {
        "measurement_components": int(np.count_nonzero(sizes[1:])),
        "components_at_minimum_size": int(np.count_nonzero(sizes[1:] >= minimum_cells)),
        "eligible_components": int(eligible.size),
        "eligible_cells": int(np.count_nonzero(labels)),
        "footprint_clipped_components_at_minimum_size": int(sum(
            sizes[code] >= minimum_cells for code in clipped if code)),
        "acquisition_edge_components_at_minimum_size": int(sum(
            sizes[code] >= minimum_cells for code in acquired_edge if code)),
    }


def representative_axes(labels, axes):
    representatives = {}
    for code in np.unique(labels):
        if not code:
            continue
        vectors = axes[labels == code]
        tensor = vectors.T @ vectors / len(vectors)
        eigenvalues, eigenvectors = np.linalg.eigh(tensor)
        direction = eigenvectors[:, -1]
        if direction[2] < 0:
            direction = -direction
        representatives[str(int(code))] = {
            "sample_axis": direction.tolist(), "cells": int(len(vectors)),
            "tensor_eigenvalues": eigenvalues.tolist(),
        }
    return representatives


def oxford_default_camera_rotation(registration, acquisition_angles):
    if not np.allclose(acquisition_angles, 0.0, atol=1e-12):
        raise ValueError("This audit supports only the zero acquisition-surface angles")
    affine = np.asarray(registration["matrix_ebsd_to_optical_960"], dtype=float)
    if affine.shape != (2, 3) or not np.isfinite(affine).all():
        raise ValueError("Expected a finite 2 by 3 registration matrix")
    linear = affine[:, :2]
    scale = np.sqrt(np.linalg.det(linear))
    planar_rotation = linear / scale
    if not np.allclose(planar_rotation.T @ planar_rotation, np.eye(2), atol=1e-10):
        raise ValueError("Registration must be an orientation-preserving similarity")
    camera_rotation = np.eye(3)
    camera_rotation[:2, :2] = (
        np.diag([1.0, -1.0]) @ planar_rotation @ np.diag([-1.0, 1.0]))
    return camera_rotation


def reconstruct(ctf, grid, output):
    output = Path(output)
    output.mkdir(parents=True, exist_ok=False)
    fields, header = read_ctf(ctf)
    with rasterio.open(grid) as dataset:
        footprint = dataset.read(1) == 1
        transform = dataset.transform.to_gdal()
    expected = (-float(header["XStep"]) / 2, float(header["XStep"]), 0.0,
                float(header["YStep"]) / 2, 0.0, -float(header["YStep"]))
    if not np.allclose(transform, expected, atol=1e-9):
        raise ValueError("Public grid is not centred on the original CTF measurement positions")
    valid = (fields["Phase"] == 1) & (fields["Bands"] >= 6) & (fields["MAD"] <= 1.5)
    axes = sample_c_axes(fields["Euler1"], fields["Euler2"])
    components = axial_components(axes, valid)
    labels, counts = complete_inventory(components, footprint)
    representatives = representative_axes(labels, axes)
    np.savez_compressed(output / "reconstructed.npz", labels=labels,
                        components=components, valid=valid, footprint=footprint,
                        sample_axes=axes, grid_transform=np.asarray(transform))
    (output / "sample-axes.json").write_text(json.dumps(representatives, indent=2) + "\n")
    receipt = {
        "purpose": "Independent CTF reconstruction, not candidate scoring or optical feasibility",
        "source_ctf": {"path": str(ctf), "sha256": digest(ctf)},
        "public_grid": {"path": str(grid), "sha256": digest(grid)},
        "audit_code_sha256": digest(__file__),
        "frozen_reference_read": False,
        "camera_frame_verified": False,
        "inputs": {"shape": list(valid.shape), "valid_quartz_cells": int(valid.sum()),
                   "footprint_cells": int(footprint.sum())},
        "rules": {"phase": 1, "minimum_bands": 6, "maximum_mad_degrees": 1.5,
                  "adjacency": 4, "threshold_degrees": 5.0, "minimum_cells": 64,
                  "clipping": "full CTF component crosses footprint or acquisition edge"},
        "inventory": counts,
        "outputs": {name: digest(output / name)
                    for name in ("reconstructed.npz", "sample-axes.json")},
    }
    (output / "reconstruction.json").write_text(json.dumps(receipt, indent=2) + "\n")
    return receipt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ctf", type=Path, required=True)
    parser.add_argument("--grid", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    options = parser.parse_args()
    print(json.dumps(reconstruct(options.ctf, options.grid, options.output), indent=2))


if __name__ == "__main__":
    main()
