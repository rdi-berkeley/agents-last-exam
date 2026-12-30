import json
import math
from pathlib import Path

import score_pnid


PAGE = "pseudo_AFW_(DAVIS-BESSE) AFW system Reliability Analysis_Final Report_p5"
LAYERS = ("symbols", "classification", "lines", "text", "connections")


class InvalidLayer(ValueError):
    pass


def require(condition, message):
    if not condition:
        raise InvalidLayer(message)


def mapping(value):
    require(isinstance(value, dict), "Expected a JSON object")
    return value


def array(value):
    require(isinstance(value, list), "Expected a JSON array")
    return value


def number(value):
    require(type(value) in (int, float), "Expected a JSON number")
    try:
        finite = math.isfinite(value)
    except OverflowError as error:
        raise InvalidLayer("Number is outside finite float range") from error
    require(finite, "Number must be finite")
    return value


def identifier(value, allow_string=False):
    require(
        (type(value) is int and value >= 0)
        or (allow_string and isinstance(value, str) and bool(value)),
        "Expected a nonnegative integer ID or permitted nonempty node string",
    )
    return value


def coordinates(value, width, height, factor=1.0, box=True):
    require(isinstance(value, list) and len(value) == 4, "Expected four coordinates")
    result = [number(item) * factor for item in value]
    require(all(math.isfinite(item) for item in result), "Scaled coordinates must be finite")
    require(0 <= result[0] <= width and 0 <= result[2] <= width, "x outside image")
    require(0 <= result[1] <= height and 0 <= result[3] <= height, "y outside image")
    if box:
        require(result[0] < result[2] and result[1] < result[3], "Box has no positive area")
    return result


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result, "Duplicate JSON object key")
        result[key] = value
    return result


def invalid_constant(value):
    raise InvalidLayer(f"Nonfinite JSON constant: {value}")


def read_layer(path):
    try:
        with path.open(encoding="utf-8-sig") as stream:
            return json.load(stream, object_pairs_hook=unique_object, parse_constant=invalid_constant)
    except FileNotFoundError as error:
        raise InvalidLayer("Required output file is missing") from error
    except IsADirectoryError as error:
        raise InvalidLayer("Required JSON output is a directory") from error
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise InvalidLayer(f"Unreadable JSON: {error}") from error


def parse_symbols(data, width, height):
    symbols = []
    indexes = {}
    for record in array(mapping(data).get("masks_info")):
        record = mapping(record)
        mask_id = identifier(record.get("id"))
        require(mask_id not in indexes, "Duplicate symbol ID")
        indexes[mask_id] = len(symbols)
        symbols.append({
            "bbox": coordinates(record.get("bbox"), width, height),
            "cls": None, "act": None, "mask_id": mask_id,
        })
    return symbols, indexes


def parse_classes(data):
    data = mapping(data)
    labels = {}
    for record in array(data.get("symbols")) + array(data.get("discarded_symbols", [])):
        record = mapping(record)
        mask_id = identifier(record.get("mask_id", record.get("id")))
        require(mask_id not in labels, "Duplicate classification ID")
        label = record.get("category")
        actuator = record.get("actuator")
        require(isinstance(label, str), "category must be a string")
        require(actuator is None or isinstance(actuator, str), "actuator must be string or null")
        labels[mask_id] = score_pnid.parse_label(label, actuator)
    return labels


def coordinate_factor(data, width):
    data = mapping(data)
    shape = data.get("resized_shape")
    target = data.get("target_width")
    scale = data.get("scale")
    if shape is not None:
        require(isinstance(shape, list) and len(shape) == 2, "resized_shape must be [height,width]")
        require(all(number(item) > 0 for item in shape), "resized_shape must be positive")
        return width / shape[1]
    if target is not None:
        require(number(target) > 0, "target_width must be positive")
        return width / target
    if scale is not None:
        require(number(scale) > 0, "scale must be positive")
        return 1.0 / scale
    return 1.0


def parse_lines(data, width, height, factor):
    data = mapping(data)
    return {
        style: [coordinates(segment, width, height, factor, box=False) for segment in array(data.get(style))]
        for style in ("solid", "dashed")
    }


def parse_text(data, width, height, factor):
    records = data if isinstance(data, list) else mapping(data).get("detections")
    texts = []
    for record in array(records):
        record = mapping(record)
        text = record.get("text")
        require(isinstance(text, str), "text must be a string")
        rotation = record.get("rot")
        require(rotation is None or type(rotation) in (str, int, float), "Invalid rotation type")
        if type(rotation) in (int, float):
            require(rotation in (0, 180), "Invalid numeric reading direction")
            rotation = str(int(rotation))
        rotation = "0" if rotation is None else str(rotation).strip().lower()
        require(rotation in ("0", "cw", "ccw", "180"), "Invalid reading direction")
        texts.append({"bbox": coordinates(record.get("bbox"), width, height, factor),
                      "text": text, "rot": rotation})
    return texts


def parse_links(data, symbols, indexes, width, height):
    data = mapping(data)
    nodes = {}
    for record in array(data.get("nodes")):
        record = mapping(record)
        node_id = identifier(record.get("id"), allow_string=True)
        require(node_id not in nodes, "Duplicate graph node ID")
        symbol_index = None
        if "mask_id" in record:
            symbol_index = indexes.get(identifier(record["mask_id"]))
        elif "bbox" in record:
            box = coordinates(record["bbox"], width, height)
            overlaps = [score_pnid.iou(box, symbol["bbox"]) for symbol in symbols]
            if overlaps and max(overlaps) > 0.5:
                symbol_index = max(range(len(overlaps)), key=overlaps.__getitem__)
        else:
            raise InvalidLayer("Node needs mask_id or bbox")
        nodes[node_id] = symbol_index
    links = set()
    invalid_pairs = set()
    for record in array(data.get("links")):
        record = mapping(record)
        source = identifier(record.get("source"), allow_string=True)
        target = identifier(record.get("target"), allow_string=True)
        source_index, target_index = nodes.get(source), nodes.get(target)
        if source_index is not None and target_index is not None and source_index != target_index:
            links.add(frozenset((source_index, target_index)))
        else:
            invalid_pairs.add(frozenset((source, target)))
    for offset, unused_pair in enumerate(invalid_pairs):
        links.add(frozenset((-2 * offset - 1, -2 * offset - 2)))
    return links


def load_candidate(output, width, height):
    prediction = score_pnid.empty_annotation(width, height)
    errors = {}
    documents = {}
    for layer in LAYERS:
        path = Path(output) / f"{PAGE}_{layer}.json"
        try:
            documents[layer] = read_layer(path)
            prediction["source"][layer] = str(path)
        except InvalidLayer as error:
            errors[layer] = str(error)
    indexes = {}
    if "symbols" in documents:
        try:
            prediction["symbols"], indexes = parse_symbols(documents["symbols"], width, height)
        except InvalidLayer as error:
            errors["symbols"] = str(error)
    if "classification" in documents:
        try:
            labels = parse_classes(documents["classification"])
            for mask_id, symbol_index in indexes.items():
                if mask_id in labels:
                    prediction["symbols"][symbol_index]["cls"], prediction["symbols"][symbol_index]["act"] = labels[mask_id]
        except InvalidLayer as error:
            errors["classification"] = str(error)
    factor = 1.0
    scale_valid = True
    if "lines" in documents:
        try:
            factor = coordinate_factor(documents["lines"], width)
        except InvalidLayer as error:
            errors["lines"] = str(error)
            scale_valid = False
        if scale_valid:
            try:
                prediction["lines"] = parse_lines(documents["lines"], width, height, factor)
            except InvalidLayer as error:
                errors["lines"] = str(error)
    if "text" in documents:
        try:
            require(scale_valid, "Text coordinate scale is invalid in lines file")
            prediction["texts"] = parse_text(documents["text"], width, height, factor)
        except InvalidLayer as error:
            errors["text"] = str(error)
    if "connections" in documents:
        try:
            prediction["links"] = parse_links(documents["connections"], prediction["symbols"], indexes, width, height)
        except InvalidLayer as error:
            errors["connections"] = str(error)
    return prediction, errors


def load_reference(root):
    root = Path(root)
    for relative in [f"labels/{PAGE}.txt", f"lines/{PAGE}.json", f"text/{PAGE}.json",
                     f"topology_verified/{PAGE}.json", "symbol_classes/symbol_classes.csv"]:
        with (root / relative).open("rb") as stream:
            if not stream.read(1):
                raise ValueError(f"Empty protected reference: {relative}")
    reference = score_pnid.load_dataset(str(root), PAGE)
    counts = [len(reference["symbols"]), sum(len(items) for items in reference["lines"].values()),
              len(reference["texts"]), len(reference["links"])]
    if counts != [36, 47, 94, 47]:
        raise ValueError(f"Protected reference inventory changed: {counts}")
    return reference


def inspect_output(output, reference_root):
    reference = load_reference(reference_root)
    prediction, errors = load_candidate(output, reference["width"], reference["height"])
    report = score_pnid.score_page(prediction, reference)
    report["candidate_errors"] = errors
    return report
