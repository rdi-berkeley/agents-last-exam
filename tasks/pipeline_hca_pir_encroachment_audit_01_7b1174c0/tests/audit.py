import csv
from contextlib import closing
import hashlib
import importlib.util
import io
import json
import math
from pathlib import Path
import re
import shutil
import sqlite3
import struct
from tempfile import TemporaryDirectory

import numpy as np
import rasterio
import shapely
from shapely.geometry import Polygon, GeometryCollection
from shapely.ops import unary_union
from shapely.strtree import STRtree


UNIT_IDS = tuple(f"UNIT-{number:02d}" for number in range(1, 7))
ENC_UNITS = UNIT_IDS[1:5]
HEADER = ["unit_id", "reconciled_unit_area_m2", "encroachment_footprint_m2",
          "pir_breach_m2", "min_cover_clearance_m", "remediation_assessment_usd",
          "integrity_status"]
WEIGHTS = {"B01": 3, "B02": 3, "B03": 2,
           **{f"C{number:02d}": 5 if number <= 4 else 4 for number in range(1, 13)},
           **{f"T{number:02d}": 4 for number in range(1, 8)},
           "P01": 4, "P02": 3, "P03": 3, "P04": 2}
CORE_IOU = 0.78
CORE_CENTROID_M = 1.0
BOUNDS = (625720, 3924725, 626710, 3925600)
EMPTY = GeometryCollection()


class InvalidCandidate(ValueError):
    pass


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def quoted(identifier):
    return '"' + identifier.replace('"', '""') + '"'


def decode_geometry(blob):
    if not isinstance(blob, bytes) or len(blob) < 9 or blob[:3] != b"GP\x00":
        raise InvalidCandidate("Invalid GeoPackage geometry header")
    flags = blob[3]
    envelope_code = (flags >> 1) & 7
    if envelope_code > 4 or flags & 0xE0:
        raise InvalidCandidate("Unsupported GeoPackage geometry flags")
    offset = 8 + (0, 32, 48, 48, 64)[envelope_code]
    srs_id = struct.unpack("<i" if flags & 1 else ">i", blob[4:8])[0]
    if srs_id != 32614:
        raise InvalidCandidate("Geometry header CRS differs from EPSG:32614")
    try:
        return shapely.from_wkb(blob[offset:])
    except shapely.errors.GEOSException as error:
        raise InvalidCandidate(f"Invalid WKB: {error}") from error


def read_gpkg(path, layers, primary=False, strict_geometry=False):
    if not path.is_file() or path.stat().st_size == 0:
        raise InvalidCandidate("Missing or empty GeoPackage")
    result = {}
    try:
        with TemporaryDirectory(prefix="pipeline-gpkg-") as temporary:
            snapshot = Path(temporary) / "snapshot.gpkg"
            shutil.copyfile(path, snapshot)
            for suffix in ("-wal", "-journal"):
                sidecar = path.with_name(path.name + suffix)
                if sidecar.is_file():
                    shutil.copyfile(sidecar, snapshot.with_name(snapshot.name + suffix))
            with closing(sqlite3.connect(snapshot)) as connection:
                result = read_gpkg_connection(connection, layers, primary, strict_geometry)
    except sqlite3.DatabaseError as error:
        code = getattr(error, "sqlite_errorcode", 0) & 255
        if code in (sqlite3.SQLITE_ERROR, sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_NOTADB):
            raise InvalidCandidate(f"Invalid GeoPackage schema/database: {error}") from error
        raise
    return result


def read_gpkg_connection(connection, layers, primary, strict_geometry=False):
    result = {}
    connection.row_factory = sqlite3.Row
    if connection.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
        raise InvalidCandidate("SQLite integrity_check failed")
    tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if not {"gpkg_spatial_ref_sys", "gpkg_contents", "gpkg_geometry_columns"}.issubset(tables):
        raise InvalidCandidate("Missing GeoPackage metadata tables")
    for table in layers:
        content = connection.execute(
            "SELECT data_type,srs_id FROM gpkg_contents WHERE table_name=?", (table,)).fetchone()
        metadata = connection.execute(
            "SELECT column_name,geometry_type_name,srs_id,z,m FROM gpkg_geometry_columns WHERE table_name=?",
            (table,)).fetchone()
        spatial_ref = (connection.execute(
            "SELECT organization,organization_coordsys_id FROM gpkg_spatial_ref_sys WHERE srs_id=32614").fetchone()
            if not primary else None)
        if (not content or content[1] != 32614 or not metadata or metadata[2] != 32614
                or (not primary and (content[0] != "features" or not spatial_ref
                                     or tuple(spatial_ref) != ("EPSG", 32614)))):
            raise InvalidCandidate(f"Missing or invalid CRS/feature metadata: {table}")
        if primary and metadata[1].upper() not in ("POLYGON", "MULTIPOLYGON", "GEOMETRY"):
            raise InvalidCandidate(f"Not a polygon feature layer: {table}")
        fields = {row[1]: row[2].upper() for row in connection.execute(f"PRAGMA table_info({quoted(table)})")}
        rows = []
        selected = [metadata[0], *(name for name in ("unit_id", "pir_breach_m2") if name in fields)]
        columns = ",".join(quoted(name) for name in selected) if primary else "*"
        for record in connection.execute(f"SELECT {columns} FROM {quoted(table)}"):
            item = dict(record)
            if primary:
                item["unit_id"] = str(item.get("unit_id") or "").strip()
            try:
                item["shape"] = decode_geometry(item.pop(metadata[0]))
                item["geometry_error"] = None
                if strict_geometry:
                    shape = item["shape"]
                    if (shape.is_empty or not shape.is_valid
                            or not np.isfinite(shapely.get_coordinates(shape)).all()
                            or (primary and not valid_polygon(item))):
                        raise InvalidCandidate("Empty, invalid, non-finite, or out-of-bounds reference geometry")
            except InvalidCandidate as error:
                if strict_geometry:
                    raise RuntimeError(f"Invalid evaluator reference geometry in {table}, "
                                       f"unit_id={item.get('unit_id')}: {error}") from error
                item["shape"] = EMPTY
                item["geometry_error"] = str(error)
            rows.append(item)
        result[table] = {"rows": rows, "fields": fields, "metadata": tuple(metadata)}
    return result


def read_csv(path):
    if not path.is_file():
        raise InvalidCandidate("Missing CSV")
    try:
        text = path.read_bytes().decode("utf-8")
        if text.startswith("\ufeff"):
            raise InvalidCandidate("CSV has a BOM")
        rows = list(csv.reader(io.StringIO(text, newline=""), strict=True))
        if len(rows) != 7 or rows[0] != HEADER:
            raise InvalidCandidate("CSV header or row count differs")
        result = {}
        format_ok = True
        for row in rows[1:]:
            if len(row) != 7 or row[0].strip() not in UNIT_IDS or row[0].strip() in result:
                raise InvalidCandidate("CSV unit IDs or columns differ")
            if not row[6].strip():
                raise InvalidCandidate("Missing integrity status")
            values = [float(value) for value in row[1:6]]
            if not all(math.isfinite(value) for value in values):
                raise InvalidCandidate("Non-finite CSV number")
            result[row[0].strip()] = dict(zip(HEADER[1:6], values)) | {"integrity_status": row[6].strip()}
            format_ok &= all(re.fullmatch(r"[+-]?\d+\.\d{2}", value) is not None for value in row[1:6])
            format_ok &= all(values[index] >= 0 for index in (0, 1, 2, 4))
        return result, format_ok
    except (UnicodeError, csv.Error, ValueError) as error:
        raise InvalidCandidate(str(error)) from error


def valid_polygon(row):
    shape = row["shape"]
    if (row["geometry_error"] or shape.is_empty or shape.geom_type not in ("Polygon", "MultiPolygon")
            or not shape.is_valid or not np.isfinite(shapely.get_coordinates(shape)).all()):
        return False
    minimum_x, minimum_y, maximum_x, maximum_y = shape.bounds
    if minimum_x < BOUNDS[0] or minimum_y < BOUNDS[1] or maximum_x > BOUNDS[2] or maximum_y > BOUNDS[3]:
        return False
    for part in shapely.get_parts(shape):
        shell = Polygon(part.exterior)
        holes = [Polygon(hole) for hole in part.interiors]
        for hole in holes:
            if not shell.contains(hole) or shell.boundary.intersects(hole):
                return False
        hole_index = STRtree(holes)
        if any(int(other) > position for position, hole in enumerate(holes)
               for other in hole_index.query(hole, predicate="intersects")):
            return False
    return True


def overlap_sum(shapes):
    if not shapes:
        return 0.0
    index = STRtree(shapes)
    return sum(shape.intersection(shapes[int(other)]).area
               for position, shape in enumerate(shapes)
               for other in index.query(shape, predicate="intersects") if int(other) > position)


def iou(first, second):
    intersection = first.intersection(second).area
    denominator = first.area + second.area - intersection
    return intersection / denominator if denominator else 0.0


def assessment(area, breach, clearance):
    if area <= 1e-6:
        return 0.0, "COMPLIANT"
    deficit = max(0.0, 4.0 - clearance)
    amount = 14 * area + 42 * breach + 5500 * min(deficit, 4) + 8500 * max(0, deficit - 4)
    return amount, "INTEGRITY_ACTION" if deficit > 1e-6 or breach > 1e-6 else "CLEARANCE_REVIEW"


class Reference:
    def __init__(self, assets):
        specification = importlib.util.spec_from_file_location("expert_reference", assets / "expert_grade.py")
        expert = importlib.util.module_from_spec(specification)
        specification.loader.exec_module(expert)
        self.expert = expert
        self.input_hashes = json.loads((assets.parent / "public-inputs.json").read_text())
        if (set(self.input_hashes) != set(expert.EXPECTED_INPUT_SHA256)
                or self.input_hashes != {name: list(value) for name, value in expert.EXPECTED_INPUT_SHA256.items()}
                or any(not isinstance(record, list) or len(record) != 2
                       or not isinstance(record[0], int) or record[0] <= 0
                       or not isinstance(record[1], str) or not re.fullmatch(r"[0-9a-f]{64}", record[1])
                       for record in self.input_hashes.values())):
            raise RuntimeError("Invalid evaluator public-input identity manifest")
        for name in ("pipeline_corridor_baseline.gpkg", "corridor_terrain_dtm_hae_ft.tif"):
            path = assets / "input" / name
            expected_size, expected_hash = expert.EXPECTED_INPUT_SHA256[name]
            if path.stat().st_size != expected_size or digest(path) != expected_hash:
                raise RuntimeError(f"Evaluator reference input damaged: {name}")
        reference = read_gpkg(assets / "reconciled_pipeline_audit.gpkg",
                              ("reconciled_units", "unauthorized_row_structures"),
                              primary=True, strict_geometry=True)
        self.units = {row["unit_id"]: row["shape"] for row in reference["reconciled_units"]["rows"]}
        self.buildings = {unit: unary_union([row["shape"] for row in reference["unauthorized_row_structures"]["rows"]
                                            if row["unit_id"] == unit]) for unit in UNIT_IDS}
        self.outer = Polygon(expert.OUTER_STUDY_RING)
        self.table, _ = read_csv(assets / "unit_integrity_audit.csv")
        baseline = read_gpkg(assets / "input/pipeline_corridor_baseline.gpkg",
                             ("class_location_units", "permitted_corridor_structures", "pipeline_centerlines"),
                             strict_geometry=True)
        self.parameters = {row["unit_id"]: row for row in baseline["class_location_units"]["rows"]}
        self.permitted = unary_union([row["shape"] for row in baseline["permitted_corridor_structures"]["rows"]])
        self.pir = unary_union([row["shape"].buffer(0.69 * row["pipe_od_in"] * math.sqrt(row["maop_psig"]) * 0.3048,
                                                  quad_segs=256)
                                for row in baseline["pipeline_centerlines"]["rows"]])
        self.zones = {name: [Polygon(ring) for ring in getattr(expert, field)] for name, field in
                      (("equipment", "TRAILER_EQUIPMENT_RINGS"), ("parking", "APRON_PARKING_RINGS"),
                       ("shadow", "CAST_SHADOW_RINGS"))}
        with rasterio.open(assets / "input/corridor_terrain_dtm_hae_ft.tif") as dataset:
            elevations = dataset.read(1).astype(np.float64)
            rows, columns = np.indices(elevations.shape)
            self.east, self.north = dataset.transform * (columns + 0.5, rows + 0.5)
            self.height = elevations * 0.3048 + 26.944
        self.envelopes = {}
        for unit, record in self.parameters.items():
            delta_east = record["pipe_p1_easting_m"] - record["pipe_p0_easting_m"]
            delta_north = record["pipe_p1_northing_m"] - record["pipe_p0_northing_m"]
            length = math.hypot(delta_east, delta_north)
            direction_east, direction_north = delta_east / length, delta_north / length
            offset_east = self.east - record["pipe_p0_easting_m"]
            offset_north = self.north - record["pipe_p0_northing_m"]
            station = offset_east * direction_east + offset_north * direction_north
            distance = abs(offset_east * direction_north - offset_north * direction_east)
            crown = record["crown_z0_navd88_m"] + record["pipe_long_grade"] * station
            self.envelopes[unit] = np.maximum(crown - np.maximum(0, distance - 45) / 15, crown - 12)

    def clearance(self, unit, shape, has_buildings):
        inside = shapely.contains_xy(shape, self.east, self.north)
        if not inside.any():
            return None
        depth = self.parameters[unit]["nominal_footing_depth_m"] if has_buildings else 0
        return float(np.min(self.height[inside] - depth - self.envelopes[unit][inside]))


def evaluate(output, inputs, reference):
    scores = {name: 0.0 for name in WEIGHTS}
    details = {}
    submitted_names = {path.name for path in output.iterdir()} if output.is_dir() else set()

    def check(name, condition, evidence):
        scores[name] = float(condition)
        details[name] = evidence

    checks = {}
    for name, (expected_size, expected_hash) in reference.input_hashes.items():
        path = inputs / name
        checks[name] = path.is_file() and path.stat().st_size == expected_size and digest(path) == expected_hash
    check("P01", all(checks.values()), checks)
    try:
        package = read_gpkg(output / "reconciled_pipeline_audit.gpkg",
                            ("reconciled_units", "unauthorized_row_structures"), primary=True)
        check("B01", True, "GeoPackage 1.3 metadata, integrity and EPSG:32614 registration")
    except InvalidCandidate as error:
        package = None
        details["B01"] = str(error)
    try:
        table, formatting = read_csv(output / "unit_integrity_audit.csv")
        check("B02", True, "Six finite numeric rows and exact UTF-8 CSV schema")
    except InvalidCandidate as error:
        table, formatting = {}, False
        details["B02"] = str(error)
    vetoes = []
    if not package or not table:
        vetoes.append("V1")
    unit_rows = package["reconciled_units"]["rows"] if package else []
    enc_rows = package["unauthorized_row_structures"]["rows"] if package else []
    for row in enc_rows:
        try:
            value = float(row.get("pir_breach_m2"))
            row["pir_breach_m2"] = value if math.isfinite(value) else None
        except (TypeError, ValueError):
            row["pir_breach_m2"] = None
    units_valid = (len(unit_rows) == 6 and {row.get("unit_id") for row in unit_rows} == set(UNIT_IDS)
                   and all(valid_polygon(row) for row in unit_rows))
    enc_valid = bool(enc_rows) and all(valid_polygon(row) for row in enc_rows)
    enc_overlap = overlap_sum([row["shape"] for row in enc_rows]) if enc_valid else None
    valid = units_valid and enc_valid and enc_overlap <= 0.05
    check("B03", valid, {"units_valid": units_valid, "encroachments_valid": enc_valid, "overlap_m2": enc_overlap})
    units = {row["unit_id"]: row["shape"] for row in unit_rows} if units_valid else {}
    buildings = {unit: unary_union([row["shape"] for row in enc_rows if row.get("unit_id") == unit])
                 if valid else EMPTY for unit in UNIT_IDS}
    building_areas = {unit: sum(row["shape"].area for row in enc_rows if row.get("unit_id") == unit)
                      if valid else 0.0 for unit in UNIT_IDS}
    all_buildings = unary_union([row["shape"] for row in enc_rows]) if valid else EMPTY
    enc_ious = {unit: iou(buildings[unit], reference.buildings[unit]) for unit in ENC_UNITS}
    centroid_errors = {unit: buildings[unit].centroid.distance(reference.buildings[unit].centroid)
                       if not buildings[unit].is_empty else 1e6 for unit in ENC_UNITS}
    mean_centroid = sum(centroid_errors.values()) / 4
    mean_iou = sum(enc_ious.values()) / 4
    v2_triggered = not valid or mean_iou < CORE_IOU or mean_centroid > CORE_CENTROID_M
    if v2_triggered and not vetoes:
        vetoes.append("V2")
    for number, unit in enumerate(ENC_UNITS, 1):
        score = 1 if enc_ious[unit] >= 0.85 else 0.5 if enc_ious[unit] >= CORE_IOU else 0
        check(f"C{number:02d}", score, {"unit": unit, "iou": enc_ious[unit]})
    breaches, nonnull, feature_errors = {}, {}, {}
    geometry_breaches = {unit: buildings[unit].intersection(reference.pir).area for unit in UNIT_IDS}
    breach_tolerances = {}
    for unit in UNIT_IDS:
        expected = reference.table[unit]["pir_breach_m2"]
        breach_tolerances[unit] = max(120, 0.03 * expected) if expected else 2
        features = [row for row in enc_rows if row.get("unit_id") == unit]
        values = [row.get("pir_breach_m2") for row in features]
        nonnull[unit] = all(isinstance(value, (float, int)) and math.isfinite(value) for value in values)
        breaches[unit] = sum(values) if nonnull[unit] else 0
        feature_errors[unit] = (max((abs(row["pir_breach_m2"] - row["shape"].intersection(reference.pir).area)
                                    for row in features), default=0.0)
                                if valid and nonnull[unit] else None)
    for number, unit in enumerate(ENC_UNITS, 5):
        expected = reference.table[unit]["pir_breach_m2"]
        dynamic = geometry_breaches[unit]
        # Use the same PIR intersection tolerance for each submitted feature and the unit union.
        check(f"C{number:02d}", valid and nonnull[unit] and not buildings[unit].is_empty
              and feature_errors[unit] <= 1 and abs(breaches[unit] - expected) <= breach_tolerances[unit]
              and abs(breaches[unit] - dynamic) <= 1,
              {"attribute": breaches[unit], "geometry": dynamic, "expected": expected,
               "max_feature_error_m2": feature_errors[unit]})
    for name, unit, zone in (("C09", "UNIT-01", "equipment"), ("C10", "UNIT-06", "parking")):
        unit_overlap = max(buildings[unit].area, all_buildings.intersection(reference.units[unit]).area)
        zone_overlap = sum(all_buildings.intersection(shape).area for shape in reference.zones[zone])
        check(name, valid and unit_overlap <= 2 and zone_overlap <= 2,
              {"unit_overlap": unit_overlap, "zone_overlap": zone_overlap})
    shadows = sum(all_buildings.intersection(shape).area for shape in reference.zones["shadow"])
    check("C11", valid and shadows <= 8, {"shadow_overlap_m2": shadows})
    check("C12", valid and mean_centroid <= 0.70, {"mean_centroid_offset_m": mean_centroid})
    unit_overlap = overlap_sum(list(units.values())) if units_valid else None
    check("T01", units_valid and unit_overlap <= 0.50, {"overlap_m2": unit_overlap})
    if units_valid:
        total_area = sum(shape.area for shape in units.values())
        inside_area = sum(shape.intersection(reference.outer).area for shape in units.values())
        gap = max(0.0, reference.expert.OUTER_STUDY_AREA - (inside_area - unit_overlap))
        spill = max(0.0, total_area - inside_area)
        min_iou = min(iou(units[unit], reference.units[unit]) for unit in UNIT_IDS)
        check("T02", gap <= 0.50 and spill <= 2 and min_iou >= 0.985,
              {"gap_m2": gap, "spill_m2": spill, "min_unit_iou": min_iou})
    unit_area_errors = {unit: abs(table[unit][HEADER[1]] - shape.area)
                        for unit, shape in units.items()} if table else {}
    unit_area_ok = bool(table) and units_valid and all(error <= 0.50 for error in unit_area_errors.values())
    check("T03", bool(table) and all(abs(table[unit][HEADER[1]] - reference.table[unit][HEADER[1]]) <= 450
                                   for unit in UNIT_IDS),
          {unit: {"reported_m2": row[HEADER[1]], "reference_m2": reference.table[unit][HEADER[1]]}
           for unit, row in table.items()})
    footprint_ok = bool(table) and all(abs(table[unit][HEADER[2]] - reference.table[unit][HEADER[2]]) <=
                   (max(150, 0.03 * reference.table[unit][HEADER[2]])
                    if reference.table[unit][HEADER[2]] else 1) for unit in UNIT_IDS)
    check("T04", footprint_ok, {unit: table[unit][HEADER[2]] for unit in table})
    clearances = {unit: reference.clearance(unit, buildings[unit] if not buildings[unit].is_empty else units[unit],
                                           not buildings[unit].is_empty) for unit in UNIT_IDS} if valid else {}
    clearance_ok = bool(table) and valid and all(clearances[unit] is not None
          and abs(table[unit][HEADER[4]] - clearances[unit]) <= 0.05 for unit in UNIT_IDS)
    check("T05", clearance_ok and all(abs(table[unit][HEADER[4]] - reference.table[unit][HEADER[4]]) <= 0.50
                                    for unit in UNIT_IDS), clearances)
    assessments = {unit: assessment(row[HEADER[2]], row[HEADER[3]], row[HEADER[4]]) for unit, row in table.items()}
    fees_ok = {}
    for name, selected in (("T06", UNIT_IDS[:3]), ("T07", UNIT_IDS[3:])):
        fees_ok[name] = bool(table) and all(abs(table[unit][HEADER[5]] - assessments[unit][0]) <= 50
                                          for unit in selected)
        condition = fees_ok[name] and all(abs(table[unit][HEADER[5]] - reference.table[unit][HEADER[5]]) <=
                (max(5000, 0.03 * reference.table[unit][HEADER[5]]) if reference.table[unit][HEADER[5]] else 2)
                for unit in selected)
        check(name, condition, {unit: assessments.get(unit) for unit in selected})
    check("P02", bool(table) and all(row[HEADER[6]] == reference.table[unit][HEADER[6]] == assessments[unit][1]
                                     for unit, row in table.items()), assessments)
    check("P03", unit_area_ok and valid and all(abs(building_areas[unit] - table[unit][HEADER[2]]) <= 0.50
          and nonnull[unit] and abs(breaches[unit] - table[unit][HEADER[3]]) <= 0.50
          and abs(geometry_breaches[unit] - table[unit][HEADER[3]]) <= 1
          and abs(reference.table[unit][HEADER[3]] - table[unit][HEADER[3]]) <= breach_tolerances[unit]
          for unit in UNIT_IDS),
          {unit: {"unit_area": units[unit].area, "building_area": building_areas[unit],
                  "pir_attribute": breaches[unit], "pir_geometry": geometry_breaches[unit],
                  "pir_csv": table[unit][HEADER[3]] if table else None,
                  "pir_reference": reference.table[unit][HEADER[3]]} for unit in units})
    permitted_overlap = all_buildings.intersection(reference.permitted).area
    check("P04", valid and permitted_overlap <= 2.50 and all(row.get("unit_id") in units
          and row["shape"].intersection(units[row["unit_id"]]).area / row["shape"].area >= 0.99 for row in enc_rows),
          {"permitted_overlap_m2": permitted_overlap})
    if v2_triggered:
        for name in scores:
            if name.startswith("C") or name in ("T04", "T05", "T06", "T07"):
                scores[name] = 0.0
    raw_scores = dict(scores)
    if "V1" in vetoes:
        scores = {name: 0.0 for name in scores}
    total = round(sum(scores[name] * WEIGHTS[name] for name in WEIGHTS), 2)
    return {"scores": scores, "raw_scores": raw_scores, "details": details,
            "per_unit_spatial_quality": {unit: {"iou": enc_ious[unit], "centroid_offset_m": centroid_errors[unit]}
                                         for unit in ENC_UNITS},
            "expert_score": total, "final_score": total, "vetoes": vetoes, "input_integrity": checks,
            "submitted_names": sorted(submitted_names),
            "spatial_quality": {"mean_iou": mean_iou, "mean_centroid_offset_m": mean_centroid,
                                "min_building_iou": min(enc_ious.values()),
                                "max_building_centroid_offset_m": max(centroid_errors.values())},
            "passed": bool(total >= 60 and all(checks.values()) and not vetoes)}
