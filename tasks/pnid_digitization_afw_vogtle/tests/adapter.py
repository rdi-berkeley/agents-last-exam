"""Public annotation interface and candidate/evaluator failure separation."""

import hashlib
import json
import math
import stat
from pathlib import Path

import score_pnid
from motor_text import inspect_motor_letters
from pipe_geometry import crossing_equivalences
from scoring import score_page
from text_geometry import load_source_image

PAGE = "pseudo_AFW (Vogtle)"
LAYERS = ("symbols", "classification", "lines", "text", "connections")


class CandidateError(ValueError):
    pass


def object_value(value):
    if not isinstance(value, dict):
        raise CandidateError("Expected a JSON object")
    return value


def array_value(value):
    if not isinstance(value, list):
        raise CandidateError("Expected a JSON array")
    return value


def number(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise CandidateError("Coordinates and scale must be JSON numbers")
    try:
        finite = math.isfinite(value)
    except OverflowError as error:
        raise CandidateError("Number exceeds finite coordinate range") from error
    if not finite:
        raise CandidateError("Non-finite numeric value")
    return value


def identifier(value):
    if isinstance(value, str) and value:
        return value
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        number(value)
        if value >= 0 and int(value) == value:
            return int(value)
    raise CandidateError("ID must be a nonempty string or nonnegative integer")


def coordinates(value, scale=1.0, box=False):
    array_value(value)
    if len(value) != 4:
        raise CandidateError("Box or segment must contain four numbers")
    result = [number(number(component) * scale) for component in value]
    if box and (result[0] >= result[2] or result[1] >= result[3]):
        raise CandidateError("Box must have positive width and height")
    return result


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise CandidateError("Duplicate JSON object key")
        result[key] = value
    return result


def nonfinite_constant(value):
    raise CandidateError(f"Invalid JSON constant: {value}")


def read_candidate(path):
    try:
        file_stat = path.lstat()
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(file_stat.st_mode):
        raise CandidateError("Deliverable is not a regular file")
    contents = path.read_bytes()
    try:
        return json.loads(
            contents.decode("utf-8-sig"),
            object_pairs_hook=unique_object,
            parse_constant=nonfinite_constant,
        )
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError) as error:
        raise CandidateError(f"Unreadable JSON: {type(error).__name__}") from error


def parse_symbols(data):
    rows = array_value(object_value(data).get("masks_info"))
    parsed = []
    seen = set()
    for row in rows:
        object_value(row)
        mask_id = identifier(row.get("id"))
        if mask_id in seen:
            raise CandidateError("Duplicate symbol ID")
        seen.add(mask_id)
        parsed.append({"bbox": coordinates(row.get("bbox"), box=True),
                       "mask_id": mask_id, "cls": None, "act": None})
    return sorted(parsed, key=lambda row: (isinstance(row["mask_id"], str), row["mask_id"]))


def parse_classes(data):
    object_value(data)
    rows = array_value(data.get("symbols")) + array_value(data.get("discarded_symbols", []))
    labels = {}
    for row in rows:
        object_value(row)
        mask_id = identifier(row.get("mask_id", row.get("id")))
        if mask_id in labels:
            raise CandidateError("Duplicate classification for symbol ID")
        for field in ("category", "actuator"):
            if row.get(field) is not None and not isinstance(row[field], str):
                raise CandidateError(f"{field} must be a string or null")
        labels[mask_id] = score_pnid.parse_label(row.get("category"), row.get("actuator"))
    return labels


def coordinate_scale(data, width):
    object_value(data)
    if data.get("resized_shape") is not None:
        shape = array_value(data["resized_shape"])
        if len(shape) != 2 or any(number(value) <= 0 for value in shape):
            raise CandidateError("resized_shape must be positive [height, width]")
        return number(width / shape[1])
    if data.get("target_width") is not None:
        target = number(data["target_width"])
        if target <= 0:
            raise CandidateError("target_width must be positive")
        return number(width / target)
    if data.get("scale") is not None:
        scale = number(data["scale"])
        if scale <= 0:
            raise CandidateError("scale must be positive")
        return number(1.0 / scale)
    return 1.0


def parse_lines(data, scale):
    return {style: [coordinates(segment, scale) for segment in array_value(data.get(style))]
            for style in ("solid", "dashed")}


def parse_text(data, scale):
    rows = data if isinstance(data, list) else object_value(data).get("detections")
    parsed = []
    for row in array_value(rows):
        object_value(row)
        text = row.get("text")
        if text is None:
            text = ""
        if not isinstance(text, str):
            raise CandidateError("Transcription must be a string")
        rotation = row.get("rot")
        if rotation is not None and not isinstance(rotation, str):
            number(rotation)
            if rotation not in (0, 180):
                raise CandidateError("Numeric rotation must be 0 or 180")
            rotation = str(int(rotation))
        parsed.append({"bbox": coordinates(row.get("bbox"), scale, box=True),
                       "text": text, "rot": rotation})
    return parsed


def parse_connections(data, symbols):
    object_value(data)
    masks = {row["mask_id"]: index for index, row in enumerate(symbols)}
    node_indices = {}
    next_unmatched = len(symbols)
    for node in array_value(data.get("nodes")):
        object_value(node)
        node_id = identifier(node.get("id"))
        if node_id in node_indices:
            raise CandidateError("Duplicate graph node ID")
        mask_id = identifier(node["mask_id"]) if node.get("mask_id") is not None else None
        mapped = masks.get(mask_id)
        if mapped is None and node.get("bbox") is not None:
            box = coordinates(node["bbox"], box=True)
            overlaps = [score_pnid.iou(box, symbol["bbox"]) for symbol in symbols]
            if overlaps and max(overlaps) > 0.5:
                mapped = overlaps.index(max(overlaps))
        if mapped is None:
            mapped = next_unmatched
            next_unmatched += 1
        node_indices[node_id] = mapped
    links = set()
    for link in array_value(data.get("links")):
        object_value(link)
        ends = []
        for field in ("source", "target"):
            node_id = identifier(link.get(field))
            if node_id not in node_indices:
                node_indices[node_id] = next_unmatched
                next_unmatched += 1
            ends.append(node_indices[node_id])
        if ends[0] == ends[1]:
            raise CandidateError("Connections must join different symbols")
        links.add(frozenset(ends))
    return links


def load_candidate(folder, width, height):
    annotation = score_pnid.empty_annotation(width, height)
    data = {}
    errors = {}
    for layer in LAYERS:
        path = Path(folder) / f"{PAGE}_{layer}.json"
        try:
            data[layer] = read_candidate(path)
            if data[layer] is None:
                errors[layer] = "Missing file or null root"
        except CandidateError as error:
            errors[layer] = str(error)
            data[layer] = None
        annotation["source"][layer] = str(path)
    if data["symbols"] is not None:
        try:
            annotation["symbols"] = parse_symbols(data["symbols"])
        except CandidateError as error:
            errors["symbols"] = str(error)
    if data["classification"] is not None:
        try:
            labels = parse_classes(data["classification"])
            for symbol in annotation["symbols"]:
                symbol["cls"], symbol["act"] = labels.get(symbol["mask_id"], (None, None))
        except CandidateError as error:
            errors["classification"] = str(error)
    scale = 1.0
    if data["lines"] is not None:
        try:
            scale = coordinate_scale(data["lines"], width)
        except CandidateError as error:
            scale = None
            errors["lines"] = str(error)
        if scale is not None:
            try:
                annotation["lines"] = parse_lines(data["lines"], scale)
            except CandidateError as error:
                errors["lines"] = str(error)
    elif "lines" in errors and errors["lines"] != "Missing file or null root":
        scale = None
    if data["text"] is not None:
        try:
            if scale is None:
                raise CandidateError("Cannot resolve text scale from invalid lines metadata")
            annotation["texts"] = parse_text(data["text"], scale)
        except CandidateError as error:
            errors["text"] = str(error)
    if data["connections"] is not None:
        try:
            annotation["links"] = parse_connections(data["connections"], annotation["symbols"])
        except CandidateError as error:
            errors["connections"] = str(error)
    return annotation, errors


def load_reference(folder, manifest_path, source_image=Path("/home/user/input/pseudo_AFW (Vogtle).png")):
    folder = Path(folder)
    manifest = json.loads(Path(manifest_path).read_text(encoding="utf-8"))
    for relative, expected in manifest.items():
        actual = hashlib.sha256((folder / relative).read_bytes()).hexdigest()
        if actual != expected:
            raise RuntimeError(f"Protected reference changed: {relative}")
    reference = score_pnid.load_dataset(str(folder), PAGE)
    if (reference["width"], reference["height"]) != (2550, 3300):
        raise RuntimeError("Unexpected protected drawing dimensions")
    if any(reference[key] is None for key in ("lines", "texts", "links")):
        raise RuntimeError("Incomplete evaluator reference")
    reference["text_source_image"] = load_source_image(source_image, (reference["width"], reference["height"]))
    geometry_corrections = (
        (46, [1583, 1236, 1606, 1291], [1574, 1238, 1606, 1290], "NONE",
         "V039 review finding: protected symbol 46 clips the canonical valve silhouette.",
         [1550, 1210, 1630, 1310]),
        (40, [1899, 1664, 1969, 1781], [1903, 1676, 1958, 1779], "MOTOR",
         "5155 review finding: protected symbol 40 includes adjacent numbering and excess blank margin beyond the valve and motor silhouette.",
         [1885, 1650, 1985, 1790]),
    )
    reference["symbol_errata"] = []
    for symbol_index, original_box, corrected_box, actuator, source, region in geometry_corrections:
        if (len(reference["symbols"]) != 78
                or reference["symbols"][symbol_index]["cls"] != "VLV_GATE"
                or reference["symbols"][symbol_index]["act"] != actuator
                or any(not math.isclose(actual, expected, rel_tol=0, abs_tol=0.002)
                       for actual, expected in zip(reference["symbols"][symbol_index]["bbox"],
                                                   original_box))):
            raise RuntimeError(f"Supplied symbol erratum does not identify protected symbol {symbol_index}")
        reference["symbol_errata"].append({
            "reference_index": symbol_index,
            "original_bbox": list(reference["symbols"][symbol_index]["bbox"]),
            "effective_bbox": corrected_box, "source": source, "source_region": region,
        })
        reference["symbols"][symbol_index]["bbox"] = list(corrected_box)
    reference["class_errata"] = []
    class_corrections = (
        ("VLV_CHECK", "VLV_BUTTERFLY", "MOTOR",
         "5118/5119 review finding: canonical centre-dot diagonal body matches the public butterfly definition.",
         ((8, [1892, 2506, 1989, 2563], "5119"),
          (54, [1600, 2510, 1709, 2567], "5118"))),
        ("VLV_GATE", "VLV_CHECK", "NONE",
         "Outlet-check review finding: canonical single-sided triangle and diagonal flap/seat match the public check-valve definition, not the gate plain bowtie.",
         ((21, [672, 1003, 703, 1058], "017"),
          (31, [875, 1006, 907, 1060], "020"),
          (26, [1016, 1004, 1048, 1058], "023"),
          (5, [1227, 1005, 1257, 1057], "026"),
          (0, [1364, 1008, 1398, 1064], "037"),
          (28, [1575, 1010, 1608, 1064], "040"),
          (36, [1714, 1011, 1745, 1065], "043"),
          (22, [1923, 1010, 1954, 1065], "046"))),
    )
    for original_class, effective_class, actuator, source, records in class_corrections:
        for class_index, source_box, drawing_tag in records:
            symbol = reference["symbols"][class_index]
            if (symbol["cls"] != original_class or symbol["act"] != actuator
                    or any(not math.isclose(actual, expected, rel_tol=0, abs_tol=0.003)
                           for actual, expected in zip(symbol["bbox"], source_box))):
                raise RuntimeError(f"Supplied class erratum does not identify protected symbol {class_index}")
            reference["class_errata"].append({
                "reference_index": class_index, "drawing_tag": drawing_tag,
                "source_region": source_box, "original_class": symbol["cls"],
                "effective_class": effective_class, "actuator": symbol["act"],
                "source": source,
            })
            symbol["cls"] = effective_class
    source_texts = json.loads(Path(reference["source"]["texts"]).read_text(encoding="utf-8"))["items"]
    affected = [index for index, row in enumerate(source_texts) if row.get("id") == 187]
    erratum_box = [1544, 1364, 1565, 1407]
    if (len(source_texts) != len(reference["texts"]) or len(affected) != 1
            or source_texts[affected[0]]["box"] != erratum_box
            or source_texts[affected[0]]["text"] != "056"
            or reference["texts"][affected[0]]["bbox"] != erratum_box):
        raise RuntimeError("Supplied text erratum does not identify the protected record")
    reference["texts"][affected[0]]["text"] = "055"
    reference["text_errata"] = [{
        "reference_id": 187, "reference_index": affected[0], "bbox": erratum_box,
        "original_text": "056", "effective_text": "055",
        "source": "Current-round finding: canonical drawing reads 055 at protected text record 187.",
    }]
    for source_id, box in ((75, [1510, 1667, 1535, 1738]), (91, [2054, 1774, 2078, 1846])):
        indices = [index for index, row in enumerate(source_texts) if row.get("id") == source_id]
        if len(indices) != 1:
            raise RuntimeError(f"Mixed-fraction finding does not identify protected text record {source_id}")
        index = indices[0]
        original = source_texts[index]
        row = reference["texts"][index]
        if (original.get("box") != box or original.get("text") != '2-1/2"'
                or original.get("rot") != "cw" or row["bbox"] != box
                or row["text"] != '2-1/2"' or row.get("rot") != "cw"):
            raise RuntimeError(f"Mixed-fraction finding does not identify protected text record {source_id}")
        row["text"] = '2 1/2"'
        reference["text_errata"].append({
            "reference_id": source_id, "original_reference_index": index, "bbox": box,
            "original_text": '2-1/2"', "effective_text": row["text"],
            "source": "Mixed-fraction review finding: canonical pipe diameter has no hyphen between the whole number and fraction.",
        })
    title_fragments = (
        (15, 15, [2273, 658, 2309, 990], "FIGURE 10A-1"),
        (46, 47, [2274, 1028, 2310, 1144], "FSAR"),
    )
    if len(reference["texts"]) != 177:
        raise RuntimeError("Title finding does not identify the protected text collection")
    for index, source_id, box, text in title_fragments:
        row = reference["texts"][index]
        if (source_texts[index].get("id") != source_id or row["bbox"] != box
                or row["text"] != text or row.get("rot") != "cw"):
            raise RuntimeError(f"Title finding does not identify protected text record {source_id}")
    title = {"bbox": [2273, 637, 2310, 1144], "text": "FSAR FIGURE 10A-1.", "rot": "cw"}
    reference["texts"][15] = title
    del reference["texts"][46]
    reference["text_errata"].append({
        "reference_ids": [47, 15], "original_reference_indices": [46, 15],
        "original_fragments": [{"bbox": box, "text": text, "rot": "cw"}
                               for _, _, box, text in title_fragments],
        "effective_reference_index": 15, "effective_line": title,
        "source": "Title review finding: one physical line includes a faint terminal period in the canonical image.",
    })
    reference["line_equivalences"] = crossing_equivalences(reference)
    reference["motor_letter_evidence"] = inspect_motor_letters(reference)
    return reference


def evaluate(folder, reference):
    annotation, errors = load_candidate(folder, reference["width"], reference["height"])
    report = score_page(annotation, reference)
    report["candidate_errors"] = errors
    return report
