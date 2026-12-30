from __future__ import annotations

import csv
import hashlib
import importlib.util
import io
import math
import sqlite3
import struct
from contextlib import closing, contextmanager
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import rasterio
from rasterio.crs import CRS
from rasterio.errors import CRSError
import shapely
from shapely import GeometryCollection, Polygon, STRtree, from_wkb, union_all
from shapely.errors import GEOSException


WEIGHTS = {
    "B01": 3, "B02": 3, "B03": 2,
    **{f"C{index:02}": 5 if index <= 4 else 4 for index in range(1, 13)},
    **{f"T{index:02}": 4 for index in range(1, 8)},
    "P01": 4, "P02": 3, "P03": 3, "P04": 2,
}
ZONES = tuple(f"ZONE-{index:02}" for index in range(1, 7))
OCCUPIED = ZONES[1:5]
HEADER = [
    "zone_id", "reconciled_zone_area_m2", "encroachment_footprint_m2",
    "shading_breach_m2", "min_solar_clearance_m", "mitigation_assessment_usd",
    "easement_status",
]


class InvalidCandidate(ValueError):
    pass


class InvalidReference(RuntimeError):
    pass


def digest(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def nonempty(path):
    try:
        return path.is_file() and path.stat().st_size > 0
    except FileNotFoundError:
        return False


def quoted(identifier):
    return '"' + identifier.replace('"', '""') + '"'


def decode_geometry(blob):
    if not isinstance(blob, bytes) or len(blob) < 13:
        raise InvalidCandidate("Missing or truncated geometry")
    if blob[:3] != b"GP\x00":
        raise InvalidCandidate("Missing GeoPackage geometry header or unsupported header version")
    flags = blob[3]
    envelope = (flags >> 1) & 7
    if envelope not in (0, 1) or flags & 0xf0:
        raise InvalidCandidate("Invalid, extended, empty or non-2D GeoPackage geometry header")
    endian = "<" if flags & 1 else ">"
    if struct.unpack_from(endian + "i", blob, 4)[0] != 32613:
        raise InvalidCandidate("Geometry SRS is not EPSG:32613")
    offset = 8 + (32 if envelope else 0)
    if len(blob) < offset + 5 or blob[offset] not in (0, 1):
        raise InvalidCandidate("Truncated or invalid GeoPackage WKB")
    wkb_endian = "<" if blob[offset] else ">"
    if struct.unpack_from(wkb_endian + "I", blob, offset + 1)[0] not in (3, 6):
        raise InvalidCandidate("GeoPackage geometry must be a 2D Polygon or MultiPolygon")
    try:
        geometry = from_wkb(blob[offset:])
    except GEOSException as error:
        raise InvalidCandidate(f"Unreadable geometry: {error}") from error
    if shapely.get_coordinate_dimension(geometry) != 2:
        raise InvalidCandidate("GeoPackage geometry has Z or M coordinates")
    if envelope:
        west, east, south, north = struct.unpack_from(endian + "dddd", blob, 8)
        if not all(math.isfinite(value) for value in (west, east, south, north)) or west > east or south > north:
            raise InvalidCandidate("Invalid GeoPackage XY envelope")
    return geometry


def layer_rows(connection, name):
    metadata = connection.execute(
        "SELECT column_name,geometry_type_name,srs_id,z,m FROM gpkg_geometry_columns WHERE table_name=?",
        (name,),
    ).fetchall()
    if len(metadata) != 1:
        raise InvalidCandidate(f"Missing/ambiguous layer metadata: {name}")
    column, kind, srs, has_z, has_m = metadata[0]
    if not isinstance(column, str) or not isinstance(kind, str):
        raise InvalidCandidate(f"Non-text layer metadata: {name}")
    contents = connection.execute("SELECT srs_id,data_type FROM gpkg_contents WHERE table_name=?", (name,)).fetchall()
    if contents != [(32613, "features")] or srs != 32613 or kind.upper() not in ("POLYGON", "MULTIPOLYGON", "GEOMETRY") or has_z not in (0, 2) or has_m not in (0, 2):
        raise InvalidCandidate(f"Invalid layer registration: {name}")
    fields = {row[1] for row in connection.execute(f"PRAGMA table_info({quoted(name)})")}
    if column not in fields:
        raise InvalidCandidate(f"Missing geometry column: {name}")
    field_map = {field.lower(): field for field in fields}
    selected = [column] + [field_map[field] for field in ("zone_id", "shading_breach_m2") if field in field_map]
    cursor = connection.execute(f"SELECT {','.join(quoted(field) for field in selected)} FROM {quoted(name)}")
    result = []
    for record in cursor:
        row = {field.lower(): value for field, value in zip(selected, record)}
        row["_blob"] = row.pop(column.lower())
        row["_geometry"] = decode_geometry(row["_blob"])
        if kind.upper() != "GEOMETRY" and row["_geometry"].geom_type.upper() != kind.upper():
            raise InvalidCandidate(f"Geometry type disagrees with layer metadata: {name}")
        result.append(row)
    return result


def validate_crs_definitions(values, epsg):
    expected_crs = CRS.from_epsg(epsg)
    traditional_crs = CRS.from_wkt(expected_crs.to_wkt(version="WKT1_ESRI"))
    present = [value for value in values if isinstance(value, str) and value.strip().lower() != "undefined"]
    if not present or any(not isinstance(value, str) for value in values):
        raise InvalidCandidate(f"Invalid EPSG:{epsg} definition")
    for definition in present:
        try:
            actual_crs = CRS.from_wkt(definition)
        except CRSError as error:
            raise InvalidCandidate(f"Invalid EPSG:{epsg} WKT: {error}") from error
        if actual_crs != expected_crs and actual_crs != traditional_crs:
            raise InvalidCandidate(f"CRS definition is not EPSG:{epsg}")


def validate_gpkg_metadata(connection):
    if connection.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
        raise InvalidCandidate("SQLite integrity check failed")
    tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if not {"gpkg_spatial_ref_sys", "gpkg_contents", "gpkg_geometry_columns"} <= tables:
        raise InvalidCandidate("Missing GeoPackage metadata tables")
    if connection.execute("PRAGMA application_id").fetchone()[0] != 0x47504b47:
        raise InvalidCandidate("Not a GeoPackage SQLite container")
    version = connection.execute("PRAGMA user_version").fetchone()[0]
    if not 10300 <= version < 20000:
        raise InvalidCandidate("Missing or incompatible GeoPackage version declaration")
    fields = {row[1] for row in connection.execute("PRAGMA table_info(gpkg_spatial_ref_sys)")}
    definitions = ["definition"] + (["definition_12_063"] if "definition_12_063" in fields else [])
    records = connection.execute(f"SELECT {','.join(definitions)} FROM gpkg_spatial_ref_sys WHERE srs_id=32613").fetchall()
    if len(records) != 1:
        raise InvalidCandidate("Missing/ambiguous EPSG:32613 definition")
    validate_crs_definitions(records[0], 32613)


@contextmanager
def open_gpkg(path):
    path = Path(path)
    if not nonempty(path):
        raise InvalidCandidate("Missing/empty GeoPackage")
    try:
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as connection:
            validate_gpkg_metadata(connection)
            yield connection
    except InvalidCandidate as error:
        raise InvalidCandidate(f"{path.name}: {error}") from error
    except sqlite3.DatabaseError as error:
        code = getattr(error, "sqlite_errorcode", 0) & 255
        if code in (sqlite3.SQLITE_ERROR, sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_NOTADB):
            raise InvalidCandidate(f"Invalid GeoPackage {path.name}: {error}") from error
        raise


def read_gpkg(path):
    with open_gpkg(path) as connection:
        return layer_rows(connection, "reconciled_zones"), layer_rows(connection, "unauthorized_shading_structures")


def read_csv(path):
    if not nonempty(path):
        raise InvalidCandidate("Missing/empty CSV")
    raw = path.read_bytes()
    if raw.startswith(b"\xef\xbb\xbf"):
        raise InvalidCandidate("CSV has BOM")
    try:
        rows = list(csv.reader(io.StringIO(raw.decode("utf-8")), strict=True))
    except (UnicodeDecodeError, csv.Error) as error:
        raise InvalidCandidate(f"Unreadable CSV: {error}") from error
    rows = [row for row in rows if any(value.strip() for value in row)]
    if len(rows) != 7 or rows[0] != HEADER:
        raise InvalidCandidate("CSV header/row count mismatch")
    output = {}
    for row in rows[1:]:
        if len(row) != 7 or row[0].strip() not in ZONES or row[0].strip() in output:
            raise InvalidCandidate("CSV zone set/row shape mismatch")
        try:
            values = [float(value) for value in row[1:6]]
        except ValueError as error:
            raise InvalidCandidate("CSV contains non-numeric value") from error
        if not all(math.isfinite(value) for value in values):
            raise InvalidCandidate("CSV contains non-finite value")
        output[row[0].strip()] = dict(zip(HEADER[1:6], values)) | {"easement_status": row[6].strip()}
    return output


def polygon_valid(geometry):
    if geometry.geom_type not in ("Polygon", "MultiPolygon") or geometry.is_empty or not geometry.is_valid:
        return False
    if shapely.get_coordinate_dimension(geometry) != 2:
        return False
    if not np.isfinite(shapely.get_coordinates(geometry)).all():
        return False
    west, south, east, north = geometry.bounds
    if west < 484740 or east > 485675 or south < 4398705 or north > 4399525:
        return False
    parts = list(geometry.geoms) if geometry.geom_type == "MultiPolygon" else [geometry]
    for part in parts:
        shell = Polygon(part.exterior)
        holes = [Polygon(ring) for ring in part.interiors]
        for hole in holes:
            if not shell.contains(hole) or not shell.boundary.disjoint(hole):
                return False
        for index, hole in enumerate(holes):
            if any(not hole.disjoint(other) for other in holes[index + 1:]):
                return False
    return True


def pair_overlap(geometries):
    if not geometries:
        return 0.0
    tree = STRtree(geometries)
    total = 0.0
    for index, geometry in enumerate(geometries):
        for other in tree.query(geometry, predicate="intersects"):
            if other > index:
                total += geometry.intersection(geometries[other]).area
    return total


def iou(left, right):
    denominator = left.union(right).area
    return left.intersection(right).area / denominator if denominator else 0.0


def iou_band(value):
    return 1.0 if value >= 0.85 else 0.5 if value >= 0.78 else 0.0


def close(value, expected, tolerance):
    return abs(value - expected) <= tolerance + 1e-8


def ref_tolerance(expected, floor, zero):
    return zero if expected == 0 else max(floor, 0.03 * expected)


def assessment(area, breach, clearance):
    if area <= 0:
        return 0.0, "COMPLIANT"
    deficit = max(0.0, 3.0 - clearance)
    amount = 15.0 * area + 45.0 * breach + 6500.0 * min(2.0, deficit) + 9500.0 * max(0.0, deficit - 2.0)
    return amount, "SHADING_ACTION" if deficit > 0 or breach > 0 else "SOLAR_REVIEW"


def solar_metrics(baseline):
    latitude, declination, hour_angle = np.radians([
        baseline["site_latitude_deg"], baseline["solar_declination_deg"], baseline["protected_hour_angle_deg"],
    ])
    altitude = math.asin(math.sin(latitude) * math.sin(declination) + math.cos(latitude) * math.cos(declination) * math.cos(hour_angle))
    tangent = math.tan(altitude)
    width = baseline["base_buffer_m"] + baseline["ref_obstruction_height_m"] / tangent
    delta = np.array([baseline["end_easting_m"] - baseline["start_easting_m"], baseline["end_northing_m"] - baseline["start_northing_m"]])
    length = float(np.linalg.norm(delta))
    direction = delta / length
    normal = np.array([direction[1], -direction[0]])
    return tangent, width, length, direction, normal


@dataclass
class Reference:
    assets: Path

    def __post_init__(self):
        try:
            self._load()
        except InvalidCandidate as error:
            raise InvalidReference(f"Evaluator reference preflight failed: {error}") from error

    def _load(self):
        specification = importlib.util.spec_from_file_location("solar_expert_constants", self.assets / "expert_grade.py")
        expert = importlib.util.module_from_spec(specification)
        specification.loader.exec_module(expert)
        self.expert = expert
        for name, (size, expected) in expert.EXPECTED_INPUT_SHA256.items():
            path = self.assets / "input" / name
            if path.stat().st_size != size or digest(path) != expected:
                raise RuntimeError(f"Evaluator input damaged: {name}")
        self.table = read_csv(self.assets / "zone_shading_audit.csv")
        zones, structures = read_gpkg(self.assets / "reconciled_solar_audit.gpkg")
        self.zones = {row["zone_id"]: decode_geometry(row["_blob"]) for row in zones}
        self.structures = {
            zone: union_all([decode_geometry(row["_blob"]) for row in structures if row["zone_id"] == zone])
            for zone in ZONES
        }
        if set(self.zones) != set(ZONES) or not all(polygon_valid(geometry) for geometry in self.zones.values()):
            raise RuntimeError("Invalid protected zone reference")
        if not all(polygon_valid(self.structures[zone]) for zone in OCCUPIED):
            raise RuntimeError("Invalid protected structure reference")
        self.outer = Polygon(expert.OUTER_STUDY_RING)
        self.masks = {
            "C09": [Polygon(ring) for ring in expert.SOLAR_ARRAY_CANOPY_YARD_RINGS],
            "C10": [Polygon(ring) for ring in expert.APRON_COURTYARD_PARKING_RINGS],
            "C11": [Polygon(ring) for ring in expert.CAST_SHADOW_RINGS],
        }
        self.permitted = union_all([Polygon(ring) for ring in expert.PERMITTED_STRUCTURE_RINGS])
        with open_gpkg(self.assets / "input/solar_corridor_baseline.gpkg") as connection:
            connection.row_factory = sqlite3.Row
            self.baselines = [dict(row) for row in connection.execute("SELECT * FROM solar_collector_baselines")]
        if len(self.baselines) != 3:
            raise RuntimeError("Evaluator baseline source is incomplete")
        with rasterio.open(self.assets / "input/corridor_terrain_dtm_hae_ft.tif") as raster:
            if raster.crs.to_epsg() != 32613 or raster.shape != (920, 1040):
                raise RuntimeError("Unexpected evaluator DTM")
            self.ground = raster.read(1).astype(np.float64) * 0.3048 + 15.982
            row_indices, col_indices = np.indices(raster.shape, dtype=np.float64)
            self.easting = raster.transform.c + (col_indices + 0.5) * raster.transform.a
            self.northing = raster.transform.f + (row_indices + 0.5) * raster.transform.e
        self.envelope = np.full(self.ground.shape, np.inf)
        corridors = []
        for baseline in self.baselines:
            tangent, width, length, direction, normal = solar_metrics(baseline)
            start = np.array([baseline["start_easting_m"], baseline["start_northing_m"]])
            end = np.array([baseline["end_easting_m"], baseline["end_northing_m"]])
            corridors.append(Polygon([start, end, end + normal * width, start + normal * width]))
            offset_east = self.easting - start[0]
            offset_north = self.northing - start[1]
            station_raw = offset_east * direction[0] + offset_north * direction[1]
            south_run = offset_east * normal[0] + offset_north * normal[1]
            station = np.clip(station_raw, 0, length)
            end_overhang = np.maximum(0, np.maximum(-station_raw, station_raw - length))
            transverse = np.maximum(0, np.maximum(-south_run, south_run - width))
            collector = baseline["start_collector_navd88_m"] + station / length * (baseline["end_collector_navd88_m"] - baseline["start_collector_navd88_m"]) + baseline["rack_lower_edge_height_m"]
            elevation = collector + np.clip(south_run, 0, width) * tangent + 0.5 * np.hypot(end_overhang, transverse)
            self.envelope = np.minimum(self.envelope, elevation)
        self.corridor = union_all(corridors)

    def clearance(self, geometry, roof):
        inside = shapely.contains_xy(geometry, self.easting, self.northing)
        if not inside.any():
            return None
        return float(np.min((self.envelope - self.ground)[inside]) - roof)


def grade(output, inputs, reference):
    scores = {name: 0.0 for name in WEIGHTS}
    details = {name: {} for name in WEIGHTS}
    vetoes = []
    gpkg = Path(output) / "reconciled_solar_audit.gpkg"
    csv_path = Path(output) / "zone_shading_audit.csv"
    try:
        zone_rows, feature_rows = read_gpkg(gpkg)
        scores["B01"] = 1.0
    except InvalidCandidate as error:
        details["B01"] = {"error": str(error)}
        zone_rows, feature_rows = [], []
    if not scores["B01"] or not nonempty(csv_path):
        vetoes.append("V1")
        return {"scores": {name: 0.0 for name in WEIGHTS}, "details": details, "vetoes": vetoes, "overall": 0.0}
    try:
        table = read_csv(csv_path)
        scores["B02"] = 1.0
    except InvalidCandidate as error:
        details["B02"] = {"error": str(error)}
        table = {}
    zones = {}
    zone_valid = len(zone_rows) == 6
    for row in zone_rows:
        zone = str(row.get("zone_id") or "").strip()
        try:
            geometry = row["_geometry"]
        except InvalidCandidate:
            zone_valid = False
            continue
        if zone not in ZONES or zone in zones or not polygon_valid(geometry):
            zone_valid = False
        zones[zone] = geometry
    zone_valid = zone_valid and set(zones) == set(ZONES)
    features = []
    geometry_valid = zone_valid and bool(feature_rows)
    for row in feature_rows:
        try:
            geometry = row["_geometry"]
        except InvalidCandidate:
            geometry_valid = False
            continue
        if not polygon_valid(geometry):
            geometry_valid = False
            continue
        raw = row.get("shading_breach_m2")
        try:
            breach = float(raw) if raw is not None else None
        except (ValueError, TypeError):
            breach = None
        if breach is not None and not math.isfinite(breach):
            breach = None
        features.append((str(row.get("zone_id") or "").strip(), breach, geometry))
    overlap = pair_overlap([feature[2] for feature in features])
    geometry_valid = geometry_valid and overlap <= 0.05 + 1e-8
    scores["B03"] = float(geometry_valid)
    details["B03"] = {"valid": geometry_valid, "zone_count": len(zone_rows), "feature_count": len(feature_rows), "overlap_m2": overlap}
    grouped = {zone: union_all([geometry for key, _, geometry in features if key == zone]) for zone in ZONES}
    all_features = union_all([geometry for _, _, geometry in features])
    sums = {zone: sum(value or 0 for key, value, _ in features if key == zone) for zone in ZONES}
    nulls = {zone: any(value is None for key, value, _ in features if key == zone) for zone in ZONES}
    feature_breach = {zone: {"count": 0, "mismatches": 0, "max_error_m2": 0.0, "examples": []} for zone in ZONES}
    for index, (zone, value, geometry) in enumerate(features):
        if zone not in feature_breach:
            continue
        expected_area = geometry.intersection(reference.corridor).area
        evidence = feature_breach[zone]
        evidence["count"] += 1
        error = abs(value - expected_area) if value is not None else None
        if error is not None:
            evidence["max_error_m2"] = max(evidence["max_error_m2"], error)
        if value is None or not close(value, expected_area, 1):
            evidence["mismatches"] += 1
            if len(evidence["examples"]) < 5:
                evidence["examples"].append({"row_index": index, "attribute": value, "geometry": expected_area})
    ious = {zone: iou(grouped[zone], reference.structures[zone]) if geometry_valid else 0.0 for zone in OCCUPIED}
    offsets = [grouped[zone].centroid.distance(reference.structures[zone].centroid) if geometry_valid and not grouped[zone].is_empty else 1e6 for zone in OCCUPIED]
    mean_iou = sum(ious.values()) / 4
    mean_offset = sum(offsets) / 4
    v2 = not geometry_valid or mean_iou < 0.78 or mean_offset > 1.0
    if v2:
        vetoes.append("V2")
    dynamic_breach = {zone: grouped[zone].intersection(reference.corridor).area for zone in ZONES}
    for index, zone in enumerate(OCCUPIED, 1):
        item = f"C{index:02}"
        scores[item] = iou_band(ious[zone])
        details[item] = {"zone": zone, "iou": ious[zone]}
        item = f"C{index + 4:02}"
        expected = reference.table[zone]["shading_breach_m2"]
        scores[item] = float(not nulls[zone] and not grouped[zone].is_empty and close(sums[zone], expected, ref_tolerance(expected, 100, 2)) and close(sums[zone], dynamic_breach[zone], 1) and feature_breach[zone]["mismatches"] == 0)
        details[item] = {"zone": zone, "attribute": sums[zone], "geometry": dynamic_breach[zone], "expected": expected, "null": nulls[zone], "per_feature": feature_breach[zone]}
    for item, tolerance, zone in (("C09", 2, ZONES[0]), ("C10", 2, ZONES[5]), ("C11", 8, None)):
        mask_overlap = sum(all_features.intersection(mask).area for mask in reference.masks[item])
        zone_overlap = max(grouped[zone].area, all_features.intersection(reference.zones[zone]).area) if zone else 0
        scores[item] = float(mask_overlap <= tolerance + 1e-8 and zone_overlap <= tolerance + 1e-8)
        details[item] = {"mask_overlap_m2": mask_overlap, "zone_overlap_m2": zone_overlap, "tolerance_m2": tolerance}
    scores["C12"] = float(mean_offset <= 0.70 + 1e-8)
    details["C12"] = {"offsets_m": offsets, "mean_offset_m": mean_offset, "mean_iou": mean_iou}
    if zone_valid:
        combined = union_all(list(zones.values()))
        zone_overlap = pair_overlap(list(zones.values()))
        gap = reference.outer.difference(combined).area
        spill = combined.difference(reference.outer).area
        zone_ious = {zone: iou(zones[zone], reference.zones[zone]) for zone in ZONES}
        scores["T01"] = float(zone_overlap <= 0.50 + 1e-8)
        scores["T02"] = float(gap <= 0.50 + 1e-8 and spill <= 2.0 + 1e-8 and min(zone_ious.values()) >= 0.985)
        details["T01"] = {"pair_overlap_m2": zone_overlap}
        details["T02"] = {"gap_m2": gap, "spill_m2": spill, "zone_ious": zone_ious}
    dynamic_clearance = {}
    if geometry_valid:
        for zone in ZONES:
            occupied = not grouped[zone].is_empty
            dynamic_clearance[zone] = reference.clearance(grouped[zone] if occupied else zones[zone], 14.5 if occupied else 0)
    if table:
        scores["T03"] = float(all(close(table[zone][HEADER[1]], reference.table[zone][HEADER[1]], 450) for zone in ZONES))
        scores["T04"] = float(all(close(table[zone][HEADER[2]], reference.table[zone][HEADER[2]], ref_tolerance(reference.table[zone][HEADER[2]], 120, 1)) for zone in ZONES))
        scores["T05"] = float(all(dynamic_clearance.get(zone) is not None and close(table[zone][HEADER[4]], reference.table[zone][HEADER[4]], .45) and close(table[zone][HEADER[4]], dynamic_clearance[zone], .05) for zone in ZONES))
        computed = {zone: assessment(table[zone][HEADER[2]], table[zone][HEADER[3]], table[zone][HEADER[4]]) for zone in ZONES}
        for item, selected in (("T06", ZONES[:3]), ("T07", ZONES[3:])):
            scores[item] = float(all(close(table[zone][HEADER[5]], reference.table[zone][HEADER[5]], ref_tolerance(reference.table[zone][HEADER[5]], 5000, 2)) and close(table[zone][HEADER[5]], computed[zone][0], 50) for zone in selected))
            details[item] = {zone: {"reported": table[zone][HEADER[5]], "formula": computed[zone][0], "expected": reference.table[zone][HEADER[5]]} for zone in selected}
        scores["P02"] = float(all(table[zone][HEADER[6]] == reference.table[zone][HEADER[6]] == computed[zone][1] for zone in ZONES))
        details["P02"] = {zone: {"reported": table[zone][HEADER[6]], "formula": computed[zone][1]} for zone in ZONES}
        if geometry_valid:
            areas = {zone: sum(geometry.area for key, _, geometry in features if key == zone) for zone in ZONES}
            scores["P03"] = float(all(close(zones[zone].area, table[zone][HEADER[1]], .5) and close(areas[zone], table[zone][HEADER[2]], .5) and close(sums[zone], table[zone][HEADER[3]], .5) and not nulls[zone] for zone in ZONES))
            details["P03"] = {zone: {"zone_geometry": zones[zone].area, "structure_geometry": areas[zone], "attribute_breach": sums[zone], "csv": table[zone]} for zone in ZONES}
        for item, column in (("T03", HEADER[1]), ("T04", HEADER[2]), ("T05", HEADER[4])):
            details[item] = {zone: {"reported": table[zone][column], "expected": reference.table[zone][column]} for zone in ZONES}
        details["T05"]["recomputed"] = dynamic_clearance
    integrity = {}
    for name, (size, expected) in reference.expert.EXPECTED_INPUT_SHA256.items():
        path = Path(inputs) / name
        integrity[name] = nonempty(path) and path.stat().st_size == size and digest(path) == expected
    scores["P01"] = float(all(integrity.values()))
    details["P01"] = integrity
    if geometry_valid:
        permitted_overlap = all_features.intersection(reference.permitted).area
        containment = all(zone in zones and geometry.area > 0 and geometry.intersection(zones[zone]).area / geometry.area >= .99 - 1e-12 for zone, _, geometry in features)
        scores["P04"] = float(containment and permitted_overlap <= 2.5 + 1e-8)
        details["P04"] = {"containment": containment, "permitted_overlap_m2": permitted_overlap}
    if v2:
        for name in scores:
            if name.startswith("C") or name in ("T04", "T05", "T06", "T07"):
                scores[name] = 0.0
    return {"scores": scores, "details": details, "vetoes": vetoes, "overall": sum(scores[name] * weight for name, weight in WEIGHTS.items()) / 100}
