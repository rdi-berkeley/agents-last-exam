import csv
import hashlib
import importlib.util
import io
import math
import re
import sqlite3
import stat
import struct
from contextlib import closing
from pathlib import Path

import numpy as np
import rasterio
import shapely
from shapely import GeometryCollection, Polygon, STRtree
from shapely.errors import GEOSException


ZONE_IDS = tuple(f"ZONE-{number:02d}" for number in range(1, 7))
CORE_ZONES = ZONE_IDS[1:5]
HEADER = ["zone_id", "reconciled_zone_area_m2", "encroachment_footprint_m2", "sight_clear_breach_m2", "min_envelope_clearance_m", "mitigation_assessment_usd", "corridor_status"]
VALUE_KEYS = ("zone_area", "enc_area", "sight_breach", "min_clr", "assess_usd")
WEIGHTS = {"B01": 3, "B02": 3, "B03": 2, **{f"C{number:02d}": 5 if number <= 4 else 4 for number in range(1, 13)}, **{f"T{number:02d}": 4 for number in range(1, 8)}, "P01": 4, "P02": 3, "P03": 3, "P04": 2}
BOUNDS = (542210.0, 3983025.0, 543155.0, 3983938.0)
EPSILON = 1e-7
FEATURE_BREACH_TOLERANCE = 1.0
DELIVERY_DEDUCTION_POINTS = 1.0


class CandidateFormatError(ValueError):
    pass


class IncompleteCSV(CandidateFormatError):
    """Some usable records, but no complete six-zone report."""


def nonempty_file(path):
    try:
        information = path.stat()
    except FileNotFoundError:
        return False
    return stat.S_ISREG(information.st_mode) and information.st_size > 0


def file_digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def quoted(identifier):
    return '"' + identifier.replace('"', '""') + '"'


def decode_geometry(blob):
    if not isinstance(blob, bytes) or len(blob) < 8 or blob[:2] != b"GP":
        raise CandidateFormatError("Missing GeoPackage geometry header")
    envelope_kind = (blob[3] >> 1) & 7
    if envelope_kind > 4:
        raise CandidateFormatError("Invalid GeoPackage envelope type")
    offset = 8 + (0, 32, 48, 48, 64)[envelope_kind]
    if len(blob) <= offset:
        raise CandidateFormatError("Truncated GeoPackage geometry")
    spatial_reference = struct.unpack("<i" if blob[3] & 1 else ">i", blob[4:8])[0]
    try:
        geometry = shapely.from_wkb(blob[offset:])
    except GEOSException as error:
        raise CandidateFormatError("Unreadable WKB") from error
    return geometry, spatial_reference


def read_layer(connection, name):
    registration = connection.execute("SELECT column_name, geometry_type_name, srs_id FROM gpkg_geometry_columns WHERE table_name=?", (name,)).fetchall()
    if len(registration) != 1:
        raise CandidateFormatError(f"Invalid registration for {name}")
    geometry_column, geometry_type, spatial_reference = registration[0]
    cursor = connection.execute("SELECT * FROM " + quoted(name))
    columns = [column[0] for column in cursor.description]
    if geometry_column not in columns or not isinstance(geometry_type, str):
        raise CandidateFormatError(f"Invalid geometry column or type in {name}")
    rows = [dict(zip(columns, row)) for row in cursor]
    for row in rows:
        row["_blob"] = row.pop(geometry_column)
        row["_layer_srs_id"] = spatial_reference
    types = {row[1]: row[2].upper() for row in connection.execute("PRAGMA table_info(" + quoted(name) + ")")}
    return rows, spatial_reference, geometry_type.upper(), types


def read_package(path):
    if not nonempty_file(path):
        raise CandidateFormatError("GeoPackage missing or empty")
    try:
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as connection:
            if connection.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
                raise CandidateFormatError("SQLite integrity check failed")
            tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if not {"gpkg_spatial_ref_sys", "gpkg_contents", "gpkg_geometry_columns"}.issubset(tables):
                raise CandidateFormatError("Missing standard GeoPackage metadata")
            srs_fields = {row[1] for row in connection.execute("PRAGMA table_info(gpkg_spatial_ref_sys)")}
            # The optional WKT2 extension takes precedence when defined.
            wkt = ("COALESCE(NULLIF(definition_12_063, 'undefined'), definition)"
                   if "definition_12_063" in srs_fields else "definition")
            layers = {}
            for name in ("reconciled_zones", "unauthorized_row_structures"):
                contents = connection.execute(
                    "SELECT srs_id, data_type FROM gpkg_contents WHERE table_name=?", (name,)).fetchall()
                if name not in tables or len(contents) != 1 or contents[0][1] != "features":
                    raise CandidateFormatError("Missing required feature layer")
                rows, spatial_reference, geometry_type, types = read_layer(connection, name)
                if spatial_reference in (-1, 0, 4326) or spatial_reference != contents[0][0]:
                    raise CandidateFormatError(f"Incorrect or inconsistent layer SRS for {name}")
                records = connection.execute(
                    f"SELECT organization, organization_coordsys_id, {wkt} "
                    "FROM gpkg_spatial_ref_sys WHERE srs_id=?", (spatial_reference,)).fetchall()
                if len(records) != 1 or str(records[0][0]).upper() != "EPSG" or records[0][1] != 32616:
                    raise CandidateFormatError("Missing or incorrect EPSG:32616 spatial reference record")
                try:
                    definition = rasterio.crs.CRS.from_wkt(records[0][2])
                except (TypeError, ValueError, rasterio.errors.CRSError) as error:
                    raise CandidateFormatError("Invalid coordinate system definition") from error
                if definition != rasterio.crs.CRS.from_epsg(32616):
                    raise CandidateFormatError("Coordinate system definition differs from EPSG:32616")
                if geometry_type not in ("POLYGON", "MULTIPOLYGON", "GEOMETRY"):
                    raise CandidateFormatError("Wrong required layer geometry type")
                layers[name] = {"rows": rows, "types": types}
            layers["version"] = connection.execute("PRAGMA user_version").fetchone()[0]
            layers["application_id"] = connection.execute("PRAGMA application_id").fetchone()[0]
            return layers
    except sqlite3.DatabaseError as error:
        if error.sqlite_errorcode & 255 in (sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_NOTADB, sqlite3.SQLITE_ERROR, sqlite3.SQLITE_SCHEMA, sqlite3.SQLITE_MISMATCH):
            raise CandidateFormatError(str(error)) from error
        raise


def read_table(path):
    if not nonempty_file(path):
        raise CandidateFormatError("CSV missing or empty")
    raw = path.read_bytes()
    if raw.startswith(b"\xef\xbb\xbf"):
        raise CandidateFormatError("CSV has a BOM")
    try:
        parsed = list(csv.reader(io.StringIO(raw.decode("utf-8"), newline=""), strict=True))
    except (UnicodeDecodeError, csv.Error) as error:
        raise CandidateFormatError("Invalid UTF-8 CSV") from error
    if not parsed or parsed[0] != HEADER:
        raise CandidateFormatError("CSV header mismatch")
    table = {}
    for row in parsed[1:]:
        if len(row) != 7 or row[0] not in ZONE_IDS or row[0] in table:
            continue
        try:
            numbers = [float(cell) for cell in row[1:6]]
        except ValueError:
            continue
        if not all(math.isfinite(number) for number in numbers):
            continue
        if row[6] not in ("COMPLIANT", "CORRIDOR_ACTION", "CLEARANCE_REVIEW"):
            continue
        table[row[0]] = dict(zip(VALUE_KEYS, numbers), status=row[6])
    if not table:
        raise CandidateFormatError("No usable CSV zone records")
    if len(parsed) != 7 or len(table) != 6:
        raise IncompleteCSV(f"Expected six unique valid zone rows, found {len(table)} among {len(parsed) - 1}")
    return table, parsed[1:]


def polygon_ok(geometry):
    if geometry.geom_type not in ("Polygon", "MultiPolygon") or geometry.is_empty or not geometry.is_valid:
        return False
    coordinates = shapely.get_coordinates(geometry, include_z=bool(shapely.has_z(geometry)))
    if not np.isfinite(coordinates).all():
        return False
    for component in shapely.get_parts(geometry):
        shell = Polygon(component.exterior)
        holes = [Polygon(interior) for interior in component.interiors]
        if any(not shell.contains_properly(hole) for hole in holes):
            return False
        hole_index = STRtree(holes)
        for index, hole in enumerate(holes):
            if any(neighbor != index for neighbor in hole_index.query(hole, predicate="intersects")):
                return False
    west, south, east, north = geometry.bounds
    return west >= BOUNDS[0] - EPSILON and south >= BOUNDS[1] - EPSILON and east <= BOUNDS[2] + EPSILON and north <= BOUNDS[3] + EPSILON


def parse_polygon(row):
    geometry, spatial_reference = decode_geometry(row["_blob"])
    if spatial_reference != row["_layer_srs_id"] or not polygon_ok(geometry):
        raise CandidateFormatError("Invalid polygon, CRS, or study bounds")
    return geometry.simplify(1e-9, preserve_topology=True)


def pair_overlap(geometries):
    tree = STRtree(geometries)
    total = 0.0
    for index, geometry in enumerate(geometries):
        for neighbor in tree.query(geometry, predicate="intersects"):
            if neighbor > index:
                total += geometry.intersection(geometries[neighbor]).area
    return total


def union(geometries):
    return shapely.union_all(geometries) if geometries else GeometryCollection()


def iou(candidate, reference):
    combined = candidate.union(reference).area
    return candidate.intersection(reference).area / combined if combined else 1.0


def within(actual, expected, tolerance):
    return abs(actual - expected) <= tolerance + EPSILON


def iou_band(value):
    return 1.0 if value >= 0.85 - EPSILON else 0.5 if value >= 0.78 - EPSILON else 0.0


def assessment(area, breach, clearance):
    if area <= 0:
        return 0.0, "COMPLIANT"
    deficit = max(0.0, 3.0 - clearance)
    fee = 15.0 * area + 45.0 * breach + 6500.0 * min(deficit, 2.0) + 9500.0 * max(0.0, deficit - 2.0)
    return fee, "CORRIDOR_ACTION" if deficit > 0 or breach > 0 else "CLEARANCE_REVIEW"


def alignment_parameters(segment):
    delta_east = segment["end_easting_m"] - segment["start_easting_m"]
    delta_north = segment["end_northing_m"] - segment["start_northing_m"]
    distance = math.hypot(delta_east, delta_north)
    speed = segment["design_speed_kmh"]
    radius = segment["curve_radius_m"]
    stopping_distance = 0.278 * speed * segment["reaction_time_s"] + speed ** 2 / (254.0 * (segment["decel_m_s2"] / 9.81 + segment["grade_pct"] / 100.0))
    offset = radius * (1.0 - math.cos(stopping_distance / (2.0 * radius)))
    width = segment["roadway_half_width_m"] + segment["clear_zone_width_m"] + offset
    return distance, delta_east / distance, delta_north / distance, width


class References:
    def __init__(self, assets):
        module_spec = importlib.util.spec_from_file_location("expert_reference", assets / "expert_grade.py")
        self.expert = importlib.util.module_from_spec(module_spec)
        module_spec.loader.exec_module(self.expert)
        self.input_dir = assets / "input"
        self.expected_inputs = self.expert.EXPECTED_INPUT_SHA256
        for name, (size, digest) in self.expected_inputs.items():
            path = self.input_dir / name
            if path.stat().st_size != size or file_digest(path) != digest:
                raise RuntimeError(f"Evaluator baseline is missing or changed: {name}")
        package = read_package(assets / "reference/reconciled_highway_audit.gpkg")
        self.zones = {row["zone_id"]: parse_polygon(row) for row in package["reconciled_zones"]["rows"]}
        self.buildings = {zone: union([parse_polygon(row) for row in package["unauthorized_row_structures"]["rows"] if row["zone_id"] == zone]) for zone in ZONE_IDS}
        self.table, _ = read_table(assets / "reference/zone_clearance_audit.csv")
        self.outer = Polygon(self.expert.OUTER_STUDY_RING)
        self.masks = {"C09": [Polygon(ring) for ring in self.expert.CANOPY_TRAILER_YARD_RINGS], "C10": [Polygon(ring) for ring in self.expert.APRON_PARKING_RINGS], "C11": [Polygon(ring) for ring in self.expert.CAST_SHADOW_RINGS]}
        with closing(sqlite3.connect((self.input_dir / "highway_corridor_baseline.gpkg").resolve().as_uri() + "?mode=ro", uri=True)) as connection:
            self.segments = read_layer(connection, "highway_alignment_segments")[0]
            self.permitted = union([decode_geometry(row["_blob"])[0] for row in read_layer(connection, "permitted_row_structures")[0]])
        if len(self.segments) != 3 or set(self.zones) != set(ZONE_IDS):
            raise RuntimeError("Incomplete reference layers")
        corridors = []
        for segment in self.segments:
            distance, tangent_east, tangent_north, width = alignment_parameters(segment)
            start = np.array([segment["start_easting_m"], segment["start_northing_m"]])
            end = start + distance * np.array([tangent_east, tangent_north])
            normal = width * np.array([-tangent_north, tangent_east])
            corridors.append(Polygon([start + normal, end + normal, end - normal, start - normal]))
        self.corridor = union(corridors)
        with rasterio.open(self.input_dir / "corridor_terrain_dtm_hae_ft.tif") as raster:
            if raster.crs.to_epsg() != 32616 or raster.shape != (920, 1040):
                raise RuntimeError("Unexpected evaluator DTM")
            terrain = raster.read(1, masked=True).astype(np.float64)
            transform = raster.transform
            rows, columns = np.indices(raster.shape, dtype=np.float64)
            self.east = transform.c + (columns + 0.5) * transform.a + (rows + 0.5) * transform.b
            self.north = transform.f + (columns + 0.5) * transform.d + (rows + 0.5) * transform.e
            self.valid_cells = ~np.ma.getmaskarray(terrain) & np.isfinite(terrain.data)
            ground = terrain.data * (1200.0 / 3937.0) + 28.927
        envelope = np.full(ground.shape, np.inf)
        for segment in self.segments:
            distance, tangent_east, tangent_north, width = alignment_parameters(segment)
            station = np.clip((self.east - segment["start_easting_m"]) * tangent_east + (self.north - segment["start_northing_m"]) * tangent_north, 0.0, distance)
            lateral = np.hypot(self.east - segment["start_easting_m"] - station * tangent_east, self.north - segment["start_northing_m"] - station * tangent_north)
            crown = segment["start_crown_navd88_m"] + station / distance * (segment["end_crown_navd88_m"] - segment["start_crown_navd88_m"])
            ceiling = crown + segment["driver_eye_height_m"] + 10.50 + 0.50 * np.maximum(0.0, lateral - width)
            envelope = np.minimum(envelope, ceiling)
        self.bare_clearance = envelope - ground

    def clearance(self, geometry, roof):
        selected = shapely.contains_xy(geometry, self.east, self.north) & self.valid_cells
        return float(np.min(self.bare_clearance[selected]) - roof) if selected.any() else None


def evaluate(output_dir, captured_input_dir, references):
    scores = {name: 0.0 for name in WEIGHTS}
    details = {}

    def assign(name, condition, evidence):
        scores[name] = float(condition)
        details[name] = evidence

    input_checks = {}
    for filename, (size, digest) in references.expected_inputs.items():
        path = captured_input_dir / filename
        input_checks[filename] = nonempty_file(path) and path.stat().st_size == size and file_digest(path) == digest
    assign("P01", all(input_checks.values()), input_checks)
    package = None
    table = None
    csv_rows = []
    try:
        package = read_package(output_dir / "reconciled_highway_audit.gpkg")
        assign("B01", True, "SQLite integrity, metadata and required EPSG:32616 layers present")
    except CandidateFormatError as error:
        details["B01"] = str(error)
    has_records = False
    try:
        table, csv_rows = read_table(output_dir / "zone_clearance_audit.csv")
        has_records = True
        assign("B02", True, "Six unique numeric-valid zone rows with required CSV header")
    except CandidateFormatError as error:
        has_records = isinstance(error, IncompleteCSV)
        details["B02"] = str(error)
    zones = {}
    features = []
    zones_valid = False
    geometry_valid = False
    if package:
        try:
            zone_rows = package["reconciled_zones"]["rows"]
            if len(zone_rows) != 6:
                raise CandidateFormatError("Expected six zones")
            for row in zone_rows:
                zone = row.get("zone_id")
                if zone not in ZONE_IDS or zone in zones:
                    raise CandidateFormatError("Invalid or duplicate zone ID")
                zones[zone] = parse_polygon(row)
            zones_valid = True
            for row in package["unauthorized_row_structures"]["rows"]:
                geometry = parse_polygon(row)
                breach = row.get("sight_clear_breach_m2")
                try:
                    breach = float(breach) if breach is not None else None
                except (ValueError, TypeError):
                    breach = None
                if breach is not None and not math.isfinite(breach):
                    breach = None
                features.append((row.get("zone_id"), geometry, breach))
            overlap = pair_overlap([feature[1] for feature in features])
            geometry_valid = bool(features) and overlap <= 0.05 + EPSILON
            details["B03"] = {"feature_count": len(features), "pairwise_overlap_m2": overlap}
        except CandidateFormatError as error:
            details["B03"] = str(error)
    scores["B03"] = float(geometry_valid)
    buildings = {zone: union([geometry for parent, geometry, _ in features if parent == zone]) if geometry_valid else GeometryCollection() for zone in ZONE_IDS}
    all_buildings = union([geometry for _, geometry, _ in features]) if geometry_valid else GeometryCollection()
    breach_sums = {zone: sum(breach for parent, _, breach in features if parent == zone and breach is not None) for zone in ZONE_IDS}
    nonnull = {zone: all(breach is not None for parent, _, breach in features if parent == zone) for zone in ZONE_IDS}
    areas = {zone: sum(geometry.area for parent, geometry, _ in features if parent == zone) for zone in ZONE_IDS}
    ious = {zone: iou(buildings[zone], references.buildings[zone]) if geometry_valid else 0.0 for zone in CORE_ZONES}
    offsets = {zone: buildings[zone].centroid.distance(references.buildings[zone].centroid) if not buildings[zone].is_empty else 1e6 for zone in CORE_ZONES}
    mean_iou = sum(ious.values()) / 4
    mean_offset = sum(offsets.values()) / 4
    veto_one = package is None or not has_records
    veto_two = not geometry_valid or mean_iou < 0.78 - EPSILON or mean_offset > 1.0 + EPSILON
    geometry_breach = {zone: buildings[zone].intersection(references.corridor).area for zone in ZONE_IDS}
    breach_tolerance = {zone: max(100.0, 0.03 * row["sight_breach"]) if row["sight_breach"] else 2.0
                        for zone, row in references.table.items()}
    for number, zone in enumerate(CORE_ZONES, 1):
        assign(f"C{number:02d}", iou_band(ious[zone]), {"zone": zone, "iou": ious[zone]})
        expected = references.table[zone]["sight_breach"]
        actual = breach_sums[zone]
        calculated = geometry_breach[zone]
        tolerance = breach_tolerance[zone]
        assign(f"C{number + 4:02d}", geometry_valid and not buildings[zone].is_empty and nonnull[zone] and within(actual, expected, tolerance) and within(actual, calculated, 1.0), {"zone": zone, "reported": actual, "calculated": calculated, "expected": expected, "reference_tolerance": tolerance})
    for name, excluded_zone, tolerance in (("C09", "ZONE-01", 2.0), ("C10", "ZONE-06", 2.0), ("C11", None, 8.0)):
        mask_overlap = sum(all_buildings.intersection(mask).area for mask in references.masks[name])
        zone_overlap = max(areas[excluded_zone], all_buildings.intersection(references.zones[excluded_zone]).area) if excluded_zone else 0.0
        assign(name, geometry_valid and mask_overlap <= tolerance + EPSILON and zone_overlap <= tolerance + EPSILON, {"mask_overlap_m2": mask_overlap, "excluded_zone_overlap_m2": zone_overlap})
    assign("C12", geometry_valid and mean_offset <= 0.70 + EPSILON, {"offset_by_zone_m": offsets, "mean_offset_m": mean_offset})
    if zones_valid:
        zone_union = union(list(zones.values()))
        overlap = pair_overlap(list(zones.values()))
        gap = references.outer.difference(zone_union).area
        spill = zone_union.difference(references.outer).area
        zone_ious = {zone: iou(zones[zone], references.zones[zone]) for zone in ZONE_IDS}
        assign("T01", overlap <= 0.50 + EPSILON, {"pair_overlap_m2": overlap})
        assign("T02", gap <= 0.50 + EPSILON and spill <= 2.0 + EPSILON and min(zone_ious.values()) >= 0.985 - EPSILON, {"gap_m2": gap, "spill_m2": spill, "zone_iou": zone_ious})
    calculated_clearances = {zone: references.clearance(buildings[zone] if areas[zone] > 0 else zones[zone], 11.50 if areas[zone] > 0 else 0.0) for zone in ZONE_IDS} if geometry_valid else {}
    if table:
        assign("T03", all(within(table[zone]["zone_area"], references.table[zone]["zone_area"], 450.0) for zone in ZONE_IDS), {zone: table[zone]["zone_area"] - references.table[zone]["zone_area"] for zone in ZONE_IDS})
        assign("T04", all(within(table[zone]["enc_area"], references.table[zone]["enc_area"], max(120.0, 0.03 * references.table[zone]["enc_area"]) if references.table[zone]["enc_area"] else 1.0) for zone in ZONE_IDS), {zone: table[zone]["enc_area"] - references.table[zone]["enc_area"] for zone in ZONE_IDS})
        assign("T05", geometry_valid and all(calculated_clearances[zone] is not None and within(table[zone]["min_clr"], references.table[zone]["min_clr"], 0.45) and within(table[zone]["min_clr"], calculated_clearances[zone], 0.05) for zone in ZONE_IDS), {"recomputed": calculated_clearances, "reported": {zone: table[zone]["min_clr"] for zone in ZONE_IDS}})
        calculated_fees = {zone: assessment(table[zone]["enc_area"], table[zone]["sight_breach"], table[zone]["min_clr"]) for zone in ZONE_IDS}
        for name, zone_group in (("T06", ZONE_IDS[:3]), ("T07", ZONE_IDS[3:])):
            assign(name, all(within(table[zone]["assess_usd"], references.table[zone]["assess_usd"], max(5000.0, 0.03 * references.table[zone]["assess_usd"]) if references.table[zone]["assess_usd"] else 2.0) and within(table[zone]["assess_usd"], calculated_fees[zone][0], 50.0) for zone in zone_group), {zone: {"reported": table[zone]["assess_usd"], "recomputed": calculated_fees[zone][0]} for zone in zone_group})
        assign("P02", all(table[zone]["status"] == references.table[zone]["status"] == calculated_fees[zone][1] for zone in ZONE_IDS), {zone: {"reported": table[zone]["status"], "recomputed": calculated_fees[zone][1]} for zone in ZONE_IDS})
        # The attribute and CSV tolerances cannot be chained to infer geometry agreement.
        consistency = {
            zone: geometry_valid
            and within(table[zone]["zone_area"], zones[zone].area, 0.50)
            and within(table[zone]["enc_area"], areas[zone], 0.50)
            and nonnull[zone] and within(table[zone]["sight_breach"], breach_sums[zone], 0.50)
            and within(table[zone]["sight_breach"], geometry_breach[zone], 1.0)
            and within(table[zone]["sight_breach"], references.table[zone]["sight_breach"], breach_tolerance[zone])
            for zone in ZONE_IDS
        }
        assign("P03", all(consistency.values()), {
            "geometry_area_m2": areas, "breach_attribute_sum_m2": breach_sums,
            "geometry_breach_m2": geometry_breach, "csv_breach_m2": {z: table[z]["sight_breach"] for z in ZONE_IDS},
            "consistent_by_zone": consistency})
    containment = [geometry.intersection(zones[parent]).area / geometry.area if parent in zones else 0.0 for parent, geometry, _ in features] if geometry_valid else []
    permitted_overlap = all_buildings.intersection(references.permitted).area
    assign("P04", geometry_valid and min(containment, default=0.0) >= 0.99 - EPSILON and permitted_overlap <= 2.50 + EPSILON, {"min_containment_fraction": min(containment, default=0.0), "permitted_overlap_m2": permitted_overlap})
    feature_accuracy = geometry_valid
    outside_core_accuracy = geometry_valid
    feature_agreement = {zone: geometry_valid for zone in ZONE_IDS}
    feature_summary = {zone: {"feature_count": 0, "invalid_value_count": 0, "max_absolute_error_m2": 0.0} for zone in ZONE_IDS}
    for parent, geometry, breach in features if geometry_valid else []:
        calculated = geometry.intersection(references.corridor).area
        matches = breach is not None and within(breach, calculated, FEATURE_BREACH_TOLERANCE)
        feature_accuracy = feature_accuracy and matches
        if parent not in CORE_ZONES:
            outside_core_accuracy = outside_core_accuracy and matches
        if parent in feature_agreement:
            feature_agreement[parent] = feature_agreement[parent] and matches
            summary = feature_summary[parent]
            summary["feature_count"] += 1
            summary["invalid_value_count"] += int(breach is None)
            if breach is not None:
                summary["max_absolute_error_m2"] = max(summary["max_absolute_error_m2"], abs(breach - calculated))
    details["feature_breach_accuracy"] = {"tolerance_m2": FEATURE_BREACH_TOLERANCE, "agreement_by_zone": feature_agreement, "outside_core_agreement": outside_core_accuracy, "zone_summaries": feature_summary}
    conventions = False
    if geometry_valid and table:
        original_geometries = (decode_geometry(row["_blob"])[0] for layer in ("reconciled_zones", "unauthorized_row_structures") for row in package[layer]["rows"])
        flat = all(not shapely.has_z(geometry) and not shapely.has_m(geometry) for geometry in original_geometries)
        single_zones = all(geometry.geom_type == "Polygon" or len(geometry.geoms) == 1 for geometry in zones.values())
        correct_types = package["reconciled_zones"]["types"].get("zone_id") == "TEXT" and package["unauthorized_row_structures"]["types"].get("zone_id") == "TEXT" and package["unauthorized_row_structures"]["types"].get("sight_clear_breach_m2") in ("REAL", "DOUBLE", "FLOAT")
        two_decimals = all(re.fullmatch(r"[+-]?\d+\.\d{2}", value.strip()) for row in csv_rows for value in row[1:6])
        nonnegative = all(table[zone][key] >= 0 for zone in ZONE_IDS for key in ("zone_area", "enc_area", "sight_breach", "assess_usd"))
        feature_values = all(breach is not None and breach >= 0 and within(breach, round(breach, 2), 1e-8) for _, _, breach in features)
        conventions = flat and single_zones and correct_types and two_decimals and nonnegative and feature_values and package["version"] == 10300 and package["application_id"] == 0x47504B47
        details["delivery_conventions"] = dict(flat=flat, single_zones=single_zones, correct_types=correct_types, two_decimals=two_decimals, nonnegative=nonnegative, feature_values=feature_values, gpkg_version=package["version"])
    raw_scores = dict(scores)
    if veto_two:
        for name in scores:
            if name.startswith("C") or name in ("T04", "T05", "T06", "T07"):
                scores[name] = 0.0
    if veto_one:
        scores = {name: 0.0 for name in scores}
    scores["delivery_conventions"] = float(conventions and not veto_one)
    scores["feature_breach_accuracy"] = float(feature_accuracy and not veto_one)
    expert_overall = sum(scores[name] * weight for name, weight in WEIGHTS.items()) / 100.0
    vetoes = [name for name, active in (("V1", veto_one), ("V2", veto_two and not veto_one)) if active]
    expert_passed = expert_overall >= 0.60 and table is not None and all(input_checks.values()) and not vetoes
    content_deductions = {f"C{number + 5:02d}": WEIGHTS[f"C{number + 5:02d}"] * scores[f"C{number + 5:02d}"] * float(not feature_agreement[zone]) for number, zone in enumerate(CORE_ZONES)}
    content_deductions["P03"] = WEIGHTS["P03"] * scores["P03"] * float(not outside_core_accuracy)
    content_deduction = sum(content_deductions.values())
    delivery_deduction = min(DELIVERY_DEDUCTION_POINTS, max(0.0, expert_overall * 100.0 - content_deduction)) if not conventions else 0.0
    overall = max(0.0, expert_overall - (content_deduction + delivery_deduction) / 100.0)
    details["overall"] = {"expert_overall": expert_overall, "content_deductions_by_item": content_deductions, "content_deduction_points": content_deduction, "delivery_deduction_points": delivery_deduction, "public_contract_gate_applied": False}
    return {"scores": scores, "raw_scores": raw_scores, "expert_overall": expert_overall, "expert_passed": expert_passed, "overall": overall, "passed": expert_passed and conventions and feature_accuracy and bool(scores["P03"]), "vetoes": vetoes, "details": details, "mean_iou": mean_iou, "mean_centroid_offset_m": mean_offset}
