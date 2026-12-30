import csv
import hashlib
import importlib.util
import math
import sqlite3
import struct
from pathlib import Path

import numpy as np
import rasterio
import shapely
from rasterio.crs import CRS
from rasterio.errors import CRSError
from shapely import GeometryCollection, MultiPolygon, Polygon, STRtree
from shapely.errors import GEOSException


ZONE_IDS = tuple(f"ZONE-{number:02d}" for number in range(1, 7))
HEADER = [
    "zone_id", "reconciled_zone_area_m2", "encroachment_footprint_m2",
    "access_breach_m2", "min_aerial_clearance_m", "mitigation_assessment_usd", "access_status",
]
WEIGHTS = {
    "B01": 3, "B02": 3, "B03": 2,
    **{f"C{number:02d}": 4 for number in range(1, 6)},
    **{f"C{number:02d}": 3 for number in range(6, 11)},
    "C11": 4, "C12": 4, "C13": 4, "C14": 5,
    **{f"T{number:02d}": 4 for number in range(1, 8)},
    "P01": 4, "P02": 3, "P03": 3, "P04": 2,
}
REFERENCE_HASHES = {
    "grade.py": "c583d804a7d481230f45fc1af6775650d15af2df2ae4e51c8afcd88a56efb9da",
    "reconciled_fire_access_audit.gpkg": "63fe54634329998dd11619a23d733991017f1f741bf4d9015b563635f11c8321",
    "zone_fire_access_audit.csv": "cf7ac70aa2ae367f4a30ac2a1312c9b73ee07d8eba69d0b0b04744dcaddd3b4e",
}
ROUND_OFF = 1e-8


class CandidateFormatError(ValueError):
    pass


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def present(path):
    try:
        return path.is_file() and path.stat().st_size > 0
    except FileNotFoundError:
        return False


def within(actual, expected, tolerance):
    return actual is not None and expected is not None and abs(actual - expected) <= tolerance + ROUND_OFF


def at_most(actual, limit):
    return actual is not None and actual <= limit + ROUND_OFF


def at_least(actual, limit):
    return actual is not None and actual >= limit - ROUND_OFF


def iou_band(value):
    return 1.0 if at_least(value, .85) else .5 if at_least(value, .78) else 0.0


def numeric(value):
    try:
        parsed = float(value)
    except (ValueError, TypeError, OverflowError):
        return None
    return parsed if math.isfinite(parsed) else None


def quote(identifier):
    return '"' + identifier.replace('"', '""') + '"'


def connect(path):
    connection = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    return connection


def columns(connection, table):
    return {row["name"] for row in connection.execute(f"PRAGMA table_info({quote(table)})")}


def decode_geometry(blob):
    if not isinstance(blob, bytes) or len(blob) < 9 or blob[:2] != b"GP" or blob[2] != 0:
        raise CandidateFormatError("Invalid GeoPackage geometry header")
    flags = blob[3]
    envelope_code = (flags >> 1) & 7
    if envelope_code not in (0, 1) or flags & 0b11110000:
        raise CandidateFormatError("Empty, extended, non-2D or invalid GeoPackage geometry")
    byte_order = "<" if flags & 1 else ">"
    srs_id = struct.unpack(byte_order + "i", blob[4:8])[0]
    envelope_bytes = (0, 32, 48, 48, 64)[envelope_code]
    try:
        geometry = shapely.from_wkb(blob[8 + envelope_bytes:], on_invalid="raise")
    except GEOSException as error:
        raise CandidateFormatError(f"Unreadable WKB: {error}") from error
    return geometry, srs_id


def geometry_valid(geometry, srs_id, *, single_part=False):
    if (srs_id != 32618 or geometry.geom_type not in ("Polygon", "MultiPolygon")
            or shapely.get_coordinate_dimension(geometry) != 2):
        return False
    coordinates = shapely.get_coordinates(geometry)
    if (geometry.is_empty or not np.isfinite(coordinates).all() or not geometry.is_valid):
        return False
    minimum_east, minimum_north, maximum_east, maximum_north = geometry.bounds
    if not (minimum_east >= 289570 and maximum_east <= 290585
            and minimum_north >= 4317410 and maximum_north <= 4318320):
        return False
    parts = list(geometry.geoms) if geometry.geom_type == "MultiPolygon" else [geometry]
    if single_part and len(parts) != 1:
        return False
    for part in parts:
        shell = Polygon(part.exterior)
        holes = [Polygon(ring) for ring in part.interiors]
        if any(not shell.contains(hole) or shell.boundary.intersects(hole) for hole in holes):
            return False
        for hole_index, hole in enumerate(holes):
            if any(hole.intersects(other) for other in holes[hole_index + 1:]):
                return False
    return True


def validate_spatial_reference(connection):
    expected = CRS.from_epsg(32618)
    records = connection.execute("SELECT * FROM gpkg_spatial_ref_sys WHERE srs_id=32618").fetchall()
    if len(records) != 1:
        raise CandidateFormatError("Missing or duplicate EPSG:32618 spatial reference record")
    reference = records[0]
    if (not all(isinstance(reference[field], str) for field in ("srs_name", "organization", "definition"))
            or not isinstance(reference["organization_coordsys_id"], int)):
        raise CandidateFormatError("Incomplete EPSG:32618 spatial reference record")
    if reference["organization"].casefold() == "epsg" and reference["organization_coordsys_id"] != 32618:
        raise CandidateFormatError("Conflicting EPSG spatial reference identifier")
    definition = reference["definition"]
    extension_columns = columns(connection, "gpkg_extensions")
    if extension_columns:
        if not {"table_name", "column_name", "extension_name", "definition", "scope"} <= extension_columns:
            raise CandidateFormatError("Missing metadata in gpkg_extensions")
        extensions = connection.execute(
            "SELECT * FROM gpkg_extensions WHERE extension_name='gpkg_crs_wkt' AND table_name='gpkg_spatial_ref_sys'"
        ).fetchall()
        if extensions:
            if (len(extensions) != 1 or extensions[0]["column_name"] != "definition_12_063"
                    or extensions[0]["scope"] != "read-write" or "definition_12_063" not in reference.keys()
                    or not isinstance(reference["definition_12_063"], str)):
                raise CandidateFormatError("Invalid CRS WKT extension registration or definition")
            if reference["definition_12_063"].strip().casefold() != "undefined":
                definition = reference["definition_12_063"]
    if not definition.strip() or definition.strip().casefold() == "undefined":
        raise CandidateFormatError("Missing EPSG:32618 WKT definition")
    try:
        actual = CRS.from_wkt(definition)
    except CRSError as error:
        raise CandidateFormatError(f"Invalid spatial reference WKT: {error}") from error
    if actual != expected:
        raise CandidateFormatError("Spatial reference definition does not represent EPSG:32618")


def read_package(path):
    result = {"metadata": False, "zones": [], "structures": [], "error": None}
    if not present(path):
        result["error"] = "GeoPackage missing or empty"
        return result
    try:
        with connect(path) as connection:
            if connection.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise CandidateFormatError("SQLite integrity check failed")
            for table, required in (
                ("gpkg_spatial_ref_sys", {"srs_name", "srs_id", "organization", "organization_coordsys_id", "definition", "description"}),
                ("gpkg_contents", {"table_name", "srs_id", "data_type"}),
                ("gpkg_geometry_columns", {"table_name", "column_name", "srs_id", "geometry_type_name", "z", "m"}),
            ):
                if not required <= columns(connection, table):
                    raise CandidateFormatError(f"Missing metadata in {table}")
            validate_spatial_reference(connection)
            for table, destination in (
                ("reconciled_zones", "zones"), ("unauthorized_fire_access_structures", "structures"),
            ):
                content = connection.execute("SELECT * FROM gpkg_contents WHERE table_name=?", (table,)).fetchall()
                registration = connection.execute("SELECT * FROM gpkg_geometry_columns WHERE table_name=?", (table,)).fetchall()
                if (len(content) != 1 or len(registration) != 1 or content[0]["srs_id"] != 32618
                        or content[0]["data_type"] != "features" or registration[0]["srs_id"] != 32618
                        or not isinstance(registration[0]["geometry_type_name"], str)
                        or registration[0]["geometry_type_name"].upper() not in ("POLYGON", "MULTIPOLYGON", "GEOMETRY")):
                    raise CandidateFormatError(f"Missing EPSG:32618 polygon registration for {table}")
                if any(registration[0][axis] not in (0, 1, 2) for axis in ("z", "m")):
                    raise CandidateFormatError(f"Invalid geometry dimension registration for {table}")
                geometry_column = registration[0]["column_name"]
                available = columns(connection, table)
                if not isinstance(geometry_column, str) or geometry_column not in available:
                    raise CandidateFormatError(f"Missing geometry column for {table}")
                selections = [f"{quote(geometry_column)} AS geometry_blob"]
                for field in ("zone_id", "access_breach_m2"):
                    selections.append(quote(field) if field in available else f"NULL AS {quote(field)}")
                for row in connection.execute(f"SELECT {', '.join(selections)} FROM {quote(table)}"):
                    record = {"zone_id": row["zone_id"], "breach": numeric(row["access_breach_m2"]),
                              "geometry": None, "valid": False}
                    try:
                        geometry, srs_id = decode_geometry(row["geometry_blob"])
                    except CandidateFormatError:
                        pass
                    else:
                        record["geometry"] = geometry
                        record["valid"] = (geometry_valid(geometry, srs_id, single_part=destination == "zones")
                                           and all(registration[0][axis] in (0, 2) for axis in ("z", "m")))
                    result[destination].append(record)
            result["metadata"] = True
    except CandidateFormatError as error:
        result["error"] = str(error)
    except sqlite3.DatabaseError as error:
        if getattr(error, "sqlite_errorcode", 0) & 255 not in (sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_NOTADB):
            raise
        result["error"] = f"Corrupt SQLite database: {error}"
    return result


def read_csv(path):
    if not present(path):
        return {}, "CSV missing or empty"
    result = {}
    try:
        with path.open("r", encoding="utf-8", newline="") as stream:
            rows = csv.reader(stream, strict=True)
            if next(rows, None) != HEADER:
                return {}, "CSV header mismatch (including possible BOM)"
            for row in rows:
                if len(row) != 7 or row[0] not in ZONE_IDS or row[0] in result:
                    return {}, "CSV row length, duplicate or unknown zone"
                values = [numeric(value) for value in row[1:6]]
                if any(value is None for value in values):
                    return {}, "Non-finite, empty or invalid numeric cell"
                result[row[0]] = dict(zip(HEADER[1:6], values)) | {"access_status": row[6]}
    except (UnicodeDecodeError, csv.Error) as error:
        return {}, f"Invalid CSV: {error}"
    if set(result) != set(ZONE_IDS):
        return {}, "CSV does not cover all six zones"
    return result, None


def union(geometries):
    return shapely.union_all(geometries) if geometries else GeometryCollection()


def intersection_sum(geometries):
    if not geometries:
        return 0.0
    index = STRtree(geometries)
    total = 0.0
    for first_index, first in enumerate(geometries):
        for second_index in index.query(first):
            if second_index > first_index:
                total += first.intersection(geometries[second_index]).area
    return total


def iou(first, second):
    denominator = first.union(second).area
    return first.intersection(second).area / denominator if denominator else 0.0


def lane_parameters(lane):
    delta_east = lane["end_easting_m"] - lane["start_easting_m"]
    delta_north = lane["end_northing_m"] - lane["start_northing_m"]
    distance = math.hypot(delta_east, delta_north)
    tangent_east, tangent_north = delta_east / distance, delta_north / distance
    angle = math.radians(lane["min_elevation_deg"])
    width = lane["base_setback_m"] + lane["ladder_length_m"] * math.cos(angle)
    return distance, tangent_east, tangent_north, width, math.tan(angle)


def corridor(lane):
    _, tangent_east, tangent_north, width, _ = lane_parameters(lane)
    start = (lane["start_easting_m"], lane["start_northing_m"])
    end = (lane["end_easting_m"], lane["end_northing_m"])
    return Polygon([start, end, (end[0] + width * tangent_north, end[1] - width * tangent_east),
                    (start[0] + width * tangent_north, start[1] - width * tangent_east)])


def clearance_grid(lanes, terrain_path):
    with rasterio.open(terrain_path) as dataset:
        if dataset.crs.to_epsg() != 32618 or dataset.shape != (960, 1080):
            raise ValueError("Protected terrain CRS or shape is wrong")
        terrain = dataset.read(1).astype(np.float64) * .3048 + 31.903
        rows, columns_grid = np.indices(dataset.shape)
        transform = dataset.transform
        east = transform.c + (columns_grid + .5) * transform.a + (rows + .5) * transform.b
        north = transform.f + (columns_grid + .5) * transform.d + (rows + .5) * transform.e
    envelope = np.full(terrain.shape, np.inf)
    for lane in lanes:
        distance, tangent_east, tangent_north, width, slope = lane_parameters(lane)
        offset_east = east - lane["start_easting_m"]
        offset_north = north - lane["start_northing_m"]
        station_raw = offset_east * tangent_east + offset_north * tangent_north
        station = np.clip(station_raw, 0, distance)
        side = offset_east * tangent_north - offset_north * tangent_east
        end_overhang = np.maximum(0, np.maximum(-station_raw, station_raw - distance))
        lateral_overhang = np.maximum(0, np.maximum(-side, side - width))
        road = lane["start_ground_navd88_m"] + station / distance * (
            lane["end_ground_navd88_m"] - lane["start_ground_navd88_m"])
        elevation = (road + lane["turntable_height_m"] + slope * np.clip(side, 0, width)
                     + .5 * np.hypot(end_overhang, lateral_overhang))
        envelope = np.minimum(envelope, elevation)
    if not np.isfinite(envelope - terrain).all():
        raise ValueError("Protected terrain or fire lanes yield a non-finite envelope")
    return east, north, envelope - terrain


def minimum_clearance(geometry, roof_height, grid):
    east, north, clearance = grid
    shapely.prepare(geometry)
    inside = shapely.contains_xy(geometry, east, north)
    return float(np.min(clearance[inside]) - roof_height) if np.any(inside) else None


def assessment(footprint, breach, clearance):
    if footprint <= 0:
        return 0.0, "COMPLIANT"
    deficit = max(0.0, 3.0 - clearance)
    fee = 15 * footprint + 45 * breach + 6500 * min(deficit, 2) + 9500 * max(0, deficit - 2)
    return numeric(fee), "CLEARANCE_ACTION" if deficit > 0 or breach > 0 else "ACCESS_REVIEW"


def load_reference(assets):
    for filename, expected in REFERENCE_HASHES.items():
        if digest(assets / filename) != expected:
            raise ValueError(f"Protected reference has changed: {filename}")
    module_spec = importlib.util.spec_from_file_location("expert_reference", assets / "grade.py")
    expert = importlib.util.module_from_spec(module_spec)
    module_spec.loader.exec_module(expert)
    for filename in ("corridor_terrain_dtm_hae_ft.tif", "fire_access_corridor_baseline.gpkg"):
        if digest(assets / "input" / filename) != expert.EXPECTED_INPUT_SHA256[filename][1]:
            raise ValueError(f"Protected computational input has changed: {filename}")
    package = read_package(assets / "reconciled_fire_access_audit.gpkg")
    table, error = read_csv(assets / "zone_fire_access_audit.csv")
    if error or not package["metadata"] or not all(row["valid"] for row in package["zones"] + package["structures"]):
        raise ValueError("Protected reference is not readable and valid")
    zones = {row["zone_id"]: row["geometry"] for row in package["zones"]}
    structures = {zone: union([row["geometry"] for row in package["structures"] if row["zone_id"] == zone]) for zone in ZONE_IDS}
    with connect(assets / "input" / "fire_access_corridor_baseline.gpkg") as connection:
        lanes = [dict(row) for row in connection.execute("SELECT * FROM fire_lane_alignments")]
    if len(lanes) != 4 or set(zones) != set(ZONE_IDS):
        raise ValueError("Protected baseline/reference coverage is incomplete")
    return {
        "expert": expert, "zones": zones, "structures": structures, "table": table,
        "outer": Polygon(expert.OUTER_STUDY_RING),
        "corridor": union([corridor(lane) for lane in lanes]),
        "permitted": union([Polygon(ring) for ring in expert.PERMITTED_STRUCTURE_RINGS]),
        "equipment": [Polygon(ring) for ring in expert.TRAILER_CHILLER_EQUIPMENT_RINGS],
        "courtyards": [Polygon(ring) for ring in expert.APRON_COURTYARD_PARKING_RINGS],
        "shadows": [Polygon(ring) for ring in expert.CAST_SHADOW_RINGS],
        "grid": clearance_grid(lanes, assets / "input" / "corridor_terrain_dtm_hae_ft.tif"),
    }


def evaluate(output_dir, input_dir, reference):
    items = {}

    def record(item_id, score, detail, evidence=None):
        items[item_id] = {"score": float(score), "weight": WEIGHTS[item_id], "detail": detail, "evidence": evidence}

    input_checks = {}
    for filename, (size, expected_hash) in reference["expert"].EXPECTED_INPUT_SHA256.items():
        path = input_dir / filename
        input_checks[filename] = present(path) and path.stat().st_size == size and digest(path) == expected_hash
    package = read_package(output_dir / "reconciled_fire_access_audit.gpkg")
    table, csv_error = read_csv(output_dir / "zone_fire_access_audit.csv")
    record("B01", package["metadata"], "GeoPackage integrity and EPSG:32618 registration", package["error"])
    record("B02", bool(table), "Six-zone finite numeric UTF-8 CSV", csv_error)
    zones_valid = (package["metadata"] and len(package["zones"]) == 6
                   and all(row["valid"] for row in package["zones"])
                   and {row["zone_id"] for row in package["zones"]} == set(ZONE_IDS))
    zones = {row["zone_id"]: row["geometry"] for row in package["zones"]} if zones_valid else {}
    structures_valid = zones_valid and bool(package["structures"]) and all(row["valid"] for row in package["structures"])
    structure_overlap = intersection_sum([row["geometry"] for row in package["structures"]]) if structures_valid else None
    geometry_validity = structures_valid and at_most(structure_overlap, .05)
    record("B03", geometry_validity, "ISO polygon validity, coverage, bounds and structure overlap", {"overlap_m2": structure_overlap})
    structures = {zone: GeometryCollection() for zone in ZONE_IDS}
    if geometry_validity:
        structures = {zone: union([row["geometry"] for row in package["structures"] if row["zone_id"] == zone]) for zone in ZONE_IDS}
    all_structures = union([row["geometry"] for row in package["structures"]]) if geometry_validity else GeometryCollection()
    ious = {zone: iou(structures[zone], reference["structures"][zone]) for zone in ZONE_IDS[:5]}
    offsets = {zone: structures[zone].centroid.distance(reference["structures"][zone].centroid)
               if not structures[zone].is_empty else None for zone in ZONE_IDS[:5]}
    mean_iou = sum(ious.values()) / 5
    mean_offset = sum(offsets.values()) / 5 if all(value is not None for value in offsets.values()) else None
    veto_one = not package["metadata"] or not present(output_dir / "zone_fire_access_audit.csv")
    veto_two = not geometry_validity or not at_least(mean_iou, .78) or not at_most(mean_offset, 1)
    breach_sums = {zone: 0.0 for zone in ZONE_IDS}
    null_breach = {zone: False for zone in ZONE_IDS}
    for row in package["structures"]:
        if row["zone_id"] in ZONE_IDS:
            if row["breach"] is None:
                null_breach[row["zone_id"]] = True
            else:
                breach_sums[row["zone_id"]] += row["breach"]
    breach_sums = {zone: numeric(value) for zone, value in breach_sums.items()}
    dynamic_breach = {zone: structures[zone].intersection(reference["corridor"]).area for zone in ZONE_IDS}
    for number, zone in enumerate(ZONE_IDS[:5], 1):
        record(f"C{number:02d}", iou_band(ious[zone]), f"{zone} footprint IoU", {"iou": ious[zone]})
        expected = reference["table"][zone]["access_breach_m2"]
        tolerance = 2 if expected == 0 else max(100, .03 * expected)
        matches = (not structures[zone].is_empty and not null_breach[zone]
                   and within(breach_sums[zone], expected, tolerance)
                   and within(breach_sums[zone], dynamic_breach[zone], 1))
        record(f"C{number + 5:02d}", matches, f"{zone} summed horizontal breach", {
            "attribute": breach_sums[zone], "geometry": dynamic_breach[zone], "expected": expected})
    zone_six_overlap = max(structures["ZONE-06"].area, all_structures.intersection(reference["zones"]["ZONE-06"]).area)
    equipment_overlap = sum(all_structures.intersection(mask).area for mask in reference["equipment"])
    record("C11", geometry_validity and at_most(zone_six_overlap, 2) and at_most(equipment_overlap, 2),
           "Unencroached-zone and equipment exclusion", {"zone_06_m2": zone_six_overlap, "equipment_m2": equipment_overlap})
    for item_id, mask_name, threshold in (("C12", "courtyards", 2), ("C13", "shadows", 8)):
        overlap = sum(all_structures.intersection(mask).area for mask in reference[mask_name])
        record(item_id, geometry_validity and at_most(overlap, threshold), f"{mask_name} exclusion", {"overlap_m2": overlap})
    record("C14", at_most(mean_offset, .7), "Mean per-zone encroachment centroid alignment", {"mean_m": mean_offset, "by_zone_m": offsets})
    zone_overlap = intersection_sum(list(zones.values())) if zones_valid else None
    record("T01", at_most(zone_overlap, .5), "Total pairwise zone overlap", {"overlap_m2": zone_overlap})
    gap = spill = minimum_iou = None
    if zones_valid:
        zone_union = union(list(zones.values()))
        gap = reference["outer"].difference(zone_union).area
        spill = zone_union.difference(reference["outer"]).area
        minimum_iou = min(iou(zones[zone], reference["zones"][zone]) for zone in ZONE_IDS)
    record("T02", at_most(gap, .5) and at_most(spill, 2) and at_least(minimum_iou, .985),
           "Interior coverage, conserved perimeter and nine-boundary alignment", {"gap_m2": gap, "spill_m2": spill, "min_iou": minimum_iou})
    for item_id, field, floor, zero_tolerance in (
        ("T03", "reconciled_zone_area_m2", 450, 450),
        ("T04", "encroachment_footprint_m2", 120, 1),
    ):
        evidence = {}
        matches = bool(table)
        for zone in ZONE_IDS:
            expected = reference["table"][zone][field]
            tolerance = floor if item_id == "T03" else zero_tolerance if expected == 0 else max(floor, .03 * expected)
            actual = table[zone][field] if table else None
            matches = matches and within(actual, expected, tolerance)
            evidence[zone] = {"actual": actual, "expected": expected, "tolerance": tolerance}
        record(item_id, matches, field + " reference agreement", evidence)
    clearances = {zone: None for zone in ZONE_IDS}
    if geometry_validity:
        for zone in ZONE_IDS:
            has_buildings = not structures[zone].is_empty
            clearances[zone] = minimum_clearance(structures[zone] if has_buildings else zones[zone],
                                                14.5 if has_buildings else 0, reference["grid"])
    clearance_ok = bool(table) and all(
        within(table[zone]["min_aerial_clearance_m"], reference["table"][zone]["min_aerial_clearance_m"], .45)
        and within(clearances[zone], table[zone]["min_aerial_clearance_m"], .05) for zone in ZONE_IDS)
    record("T05", clearance_ok, "Reference and strict-cell-center NAVD88 clearance", {"recomputed_m": clearances})
    computed_fees = {}
    computed_status = {}
    if table:
        for zone in ZONE_IDS:
            computed_fees[zone], computed_status[zone] = assessment(
                table[zone]["encroachment_footprint_m2"], table[zone]["access_breach_m2"], table[zone]["min_aerial_clearance_m"])
    for item_id, selected_zones in (("T06", ZONE_IDS[:3]), ("T07", ZONE_IDS[3:])):
        matches = bool(table)
        for zone in selected_zones:
            expected = reference["table"][zone]["mitigation_assessment_usd"]
            tolerance = 2 if expected == 0 else max(5000, .03 * expected)
            matches = matches and within(table[zone]["mitigation_assessment_usd"], expected, tolerance)
            matches = matches and within(table[zone]["mitigation_assessment_usd"], computed_fees[zone], 50)
        record(item_id, matches, "Reference and tiered mitigation fee agreement", {zone: computed_fees.get(zone) for zone in selected_zones})
    record("P01", all(input_checks.values()), "Original four input bytes preserved", input_checks)
    status_ok = bool(table) and all(table[zone]["access_status"] == reference["table"][zone]["access_status"] == computed_status[zone] for zone in ZONE_IDS)
    record("P02", status_ok, "Reference and candidate-internal status agreement", computed_status)
    consistency = bool(table) and geometry_validity
    if consistency:
        for zone in ZONE_IDS:
            footprint_sum = sum(row["geometry"].area for row in package["structures"] if row["zone_id"] == zone)
            consistency = (consistency and within(zones[zone].area, table[zone]["reconciled_zone_area_m2"], .5)
                           and within(footprint_sum, table[zone]["encroachment_footprint_m2"], .5)
                           and not null_breach[zone] and within(breach_sums[zone], table[zone]["access_breach_m2"], .5))
    feature_breach_failure_count = 0
    feature_breach_failures = []
    if geometry_validity:
        for feature_index, row in enumerate(package["structures"], 1):
            computed_breach = row["geometry"].intersection(reference["corridor"]).area
            if row["breach"] is None or row["breach"] < 0 or not within(row["breach"], computed_breach, .5):
                feature_breach_failure_count += 1
                if len(feature_breach_failures) < 10:
                    feature_breach_failures.append({
                        "feature_index": feature_index, "zone_id": row["zone_id"],
                        "reported_m2": row["breach"], "computed_m2": computed_breach,
                    })
    consistency = consistency and feature_breach_failure_count == 0
    record("P03", consistency, "Geometry/attribute sums agree with CSV and each nonnegative feature breach agrees with its corridor intersection within 0.50 m2", {
        "feature_breach_checked": len(package["structures"]) if geometry_validity else 0,
        "feature_breach_failure_count": feature_breach_failure_count,
        "feature_breach_failures": feature_breach_failures,
    })
    containment = geometry_validity
    permitted_overlap = None
    if geometry_validity:
        for row in package["structures"]:
            geometry = row["geometry"]
            containment = (containment and row["zone_id"] in ZONE_IDS and geometry.area > 0
                           and at_least(geometry.intersection(zones[row["zone_id"]]).area / geometry.area, .99))
        permitted_overlap = all_structures.intersection(reference["permitted"]).area
    record("P04", containment and at_most(permitted_overlap, 2.5), "Parent-zone containment and net-new exclusivity", {"permitted_overlap_m2": permitted_overlap})
    vetoes = []
    if veto_one:
        vetoes.append("V1_MISSING_OR_INVALID_PRIMARY_DELIVERABLES")
        for item in items.values():
            item["score"] = 0.0
            item["detail"] += "; V1 task-wide veto"
    elif veto_two:
        vetoes.append("V2_CORE_SPATIAL_REGISTRATION_AND_DELINEATION")
        for item_id, item in items.items():
            if item_id.startswith("C") or item_id in ("T04", "T05", "T06", "T07"):
                item["score"] = 0.0
                item["detail"] += "; V2 scoped veto"
    items = {item_id: items[item_id] for item_id in WEIGHTS}
    points = sum(item["score"] * item["weight"] for item in items.values())
    return {"items": items, "points": points, "vetoes": vetoes, "input_integrity": input_checks,
            "passed": points >= 60 and not vetoes and all(input_checks.values())}
