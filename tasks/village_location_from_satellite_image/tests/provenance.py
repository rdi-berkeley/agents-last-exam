import argparse
import hashlib
import json
import math
import struct
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from ale_verify import EvidenceReference


RADIUS = 6378137.0
ASSET_NAMES = (
    "README.md",
    "expert-source.json",
    "source-manifest.json",
    "independent-service.json",
    "independent-export.json",
    "independent.jpg",
    "source-receipts.json",
    "georeference.json",
    "comparison.jpg",
    "landmarks.jpg",
    "OSINT_map.pgw",
)


def require(condition, message):
    if not condition:
        raise ValueError("Reference provenance: " + message)


def solve_linear(matrix, values):
    rows = [list(row) + [value] for row, value in zip(matrix, values)]
    for column in range(len(values)):
        pivot = max(range(column, len(values)), key=lambda index: abs(rows[index][column]))
        rows[column], rows[pivot] = rows[pivot], rows[column]
        divisor = rows[column][column]
        require(abs(divisor) > 1e-12, "singular control-point geometry")
        rows[column] = [value / divisor for value in rows[column]]
        for index in range(len(values)):
            if index != column:
                factor = rows[index][column]
                rows[index] = [value - factor * pivot_value for value, pivot_value in zip(rows[index], rows[column])]
    return [row[-1] for row in rows]


def apply_affine(transform, point):
    return [row[0] * point[0] + row[1] * point[1] + row[2] for row in transform]


def mercator(longitude, latitude):
    return [RADIUS * math.radians(longitude), RADIUS * math.asinh(math.tan(math.radians(latitude)))]


def geographic(easting, northing):
    return [math.degrees(easting / RADIUS), math.degrees(math.atan(math.sinh(northing / RADIUS)))]


def rounded_coordinate(value, positive, negative):
    magnitude = int(math.floor(abs(value) / 10 + 0.5)) * 10
    return f"{magnitude}{positive if value >= 0 else negative}"


def derive_georeference(data, export, source):
    require(data["crs"] == "EPSG:3857", "unexpected registration CRS")
    require(export["extent"]["spatialReference"]["latestWkid"] == 3857, "unexpected imagery CRS")
    points = data["control_points"]
    require(6 <= len(points) <= 64, "invalid control-point count")
    fit_points = [point for point in points if point["role"] == "fit"]
    check_points = [point for point in points if point["role"] == "check"]
    require(len(fit_points) >= 6 and len(check_points) >= 3, "missing fit/check observations")
    rows = [[*point["source_pixel"], 1.0] for point in fit_points]
    normal = [[sum(row[left] * row[right] for row in rows) for right in range(3)] for left in range(3)]
    transform = [solve_linear(normal, [sum(row[column] * point["export_pixel"][axis] for row, point in zip(rows, fit_points)) for column in range(3)]) for axis in range(2)]
    residuals = {role: [math.dist(apply_affine(transform, point["source_pixel"]), point["export_pixel"]) for point in points if point["role"] == role] for role in ["fit", "check"]}
    require(all(math.isfinite(value) and value <= 5 for values in residuals.values() for value in values), "inconsistent image control points")
    extent = export["extent"]
    scale_x = (extent["xmax"] - extent["xmin"]) / export["width"]
    scale_y = (extent["ymax"] - extent["ymin"]) / export["height"]
    world = [[value * scale_x for value in transform[0]], [-value * scale_y for value in transform[1]]]
    world[0][2] += extent["xmin"] + scale_x / 2
    world[1][2] += extent["ymax"] - scale_y / 2
    latitude, longitude = [float(value) for value in parse_qs(urlparse(source["coordinate_url"]).query)["center"][0].split(",")]
    precise_point = mercator(longitude, latitude)
    pixel = solve_linear([row[:2] for row in world], [value - row[2] for value, row in zip(precise_point, world)])
    width, height = data["source_dimensions"]
    require(0 <= pixel[0] < width and 0 <= pixel[1] < height, "source coordinate is outside the screenshot")
    corners = [[-0.5, -0.5], [width - 0.5, -0.5], [width - 0.5, height - 0.5], [-0.5, height - 0.5]]
    geographic_corners = [geographic(*apply_affine(world, corner)) for corner in corners]
    rounded = {"latitude": rounded_coordinate(latitude, "N", "S"), "longitude": rounded_coordinate(longitude, "E", "W")}
    require(all(rounded_coordinate(corner[1], "N", "S") == rounded["latitude"] and rounded_coordinate(corner[0], "E", "W") == rounded["longitude"] for corner in geographic_corners), "screenshot straddles a rounding boundary")
    return {
        "source_to_export_affine": transform,
        "source_to_epsg3857_affine": world,
        "point_wgs84_lon_lat": [longitude, latitude],
        "point_source_pixel": pixel,
        "point_export_pixel": apply_affine(transform, pixel),
        "outer_corners_lon_lat": geographic_corners,
        "bounds_lon_lat": [min(corner[0] for corner in geographic_corners), min(corner[1] for corner in geographic_corners), max(corner[0] for corner in geographic_corners), max(corner[1] for corner in geographic_corners)],
        "fit_count": len(fit_points),
        "check_count": len(check_points),
        "fit_rms_export_pixels": math.sqrt(sum(value * value for value in residuals["fit"]) / len(fit_points)),
        "check_rms_export_pixels": math.sqrt(sum(value * value for value in residuals["check"]) / len(check_points)),
        "check_max_export_pixels": max(residuals["check"]),
        "rounded": rounded,
    }


def file_evidence(path):
    require(path.is_file() and not path.is_symlink(), f"missing/nonregular asset {path.name}")
    with path.open("rb") as stream:
        payload = stream.read(8 * 1024 * 1024 + 1)
    require(len(payload) <= 8 * 1024 * 1024, f"oversized asset {path.name}")
    return payload, EvidenceReference(kind="reference", location=str(path.resolve()), sha256="sha256:" + hashlib.sha256(payload).hexdigest(), size_bytes=len(payload))


def audit_provenance(reference_path, image_path):
    reference_path = Path(reference_path)
    image_path = Path(image_path)
    bundle = reference_path.parent / "provenance"
    payload, manifest_evidence = file_evidence(bundle / "manifest.json")
    manifest = json.loads(payload)
    require(set(manifest["files"]) == set(ASSET_NAMES), "incomplete evidence manifest")
    evidence = [manifest_evidence]
    assets = {}
    for name in ASSET_NAMES:
        payload, item = file_evidence(bundle / name)
        require(item.sha256 == "sha256:" + manifest["files"][name]["sha256"] and item.size_bytes == manifest["files"][name]["bytes"], f"asset checksum mismatch: {name}")
        assets[name] = payload
        evidence.append(item)
    image_payload, image_evidence = file_evidence(image_path)
    reference_payload, reference_evidence = file_evidence(reference_path)
    evidence.extend([image_evidence, reference_evidence])
    source_manifest = json.loads(assets["source-manifest.json"])
    input_identity = next(item for item in source_manifest["files"] if item["filename"] == "OSINT_map.png")
    reference_identity = next(item for item in source_manifest["files"] if item["filename"] == "approx_coordinates.json")
    require(image_evidence.sha256 == "sha256:" + input_identity["sha256"], "canonical image identity mismatch")
    require(reference_evidence.sha256 == "sha256:" + reference_identity["sha256"], "original expected answer identity mismatch")
    data = json.loads(assets["georeference.json"])
    require(image_payload[:8] == b"\x89PNG\r\n\x1a\n", "canonical image is not PNG")
    require(list(struct.unpack(">II", image_payload[16:24])) == data["source_dimensions"], "image dimensions mismatch")
    require("sha256:" + data["source_sha256"] == image_evidence.sha256, "registration refers to another image")
    require(data["independent_sha256"] == hashlib.sha256(assets["independent.jpg"]).hexdigest(), "registration refers to another independent image")
    derived = derive_georeference(data, json.loads(assets["independent-export.json"]), json.loads(assets["expert-source.json"]))
    require(derived["rounded"] == json.loads(reference_payload), "independent derivation disagrees with original reference")
    require(math.dist(derived["point_source_pixel"], data["derived"]["point_source_pixel"]) < 1e-6, "stored point derivation mismatch")
    require(all(math.dist(actual, stored) < 1e-6 for actual, stored in zip(derived["source_to_epsg3857_affine"], data["derived"]["source_to_epsg3857_affine"])), "stored transform mismatch")
    world = derived["source_to_epsg3857_affine"]
    expected_worldfile = [world[0][0], world[1][0], world[0][1], world[1][1], world[0][2], world[1][2]]
    require(math.dist([float(value) for value in assets["OSINT_map.pgw"].split()], expected_worldfile) < 1e-6, "world file mismatch")
    return tuple(evidence), derived


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--reference", type=Path, default=Path("assets/approx_coordinates.json"))
    parser.add_argument("--image", type=Path, default=Path("/home/user/input/OSINT_map.png"))
    arguments = parser.parse_args()
    references, result = audit_provenance(arguments.reference, arguments.image)
    print(json.dumps({"derivation": result, "evidence_files": len(references)}, indent=2))
