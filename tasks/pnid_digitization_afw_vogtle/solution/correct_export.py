"""Apply supplied review errata to a fresh editor export, not its source assets."""

import json
from collections import Counter
from pathlib import Path
import sys


def correct_export(path):
    path = Path(path)
    rows = json.loads(path.read_text(encoding="utf-8"))
    matches = [row for row in rows if row["bbox"] == [1544, 1364, 1565, 1407]]
    if len(matches) != 1 or matches[0]["text"] not in ("055", "056"):
        raise RuntimeError("Supplied id187 erratum does not identify the oracle export")
    matches[0]["text"] = "055"
    path.write_text(json.dumps(rows, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def correct_symbol_geometry(folder):
    corrections = (
        (46, [1583, 1236, 1606, 1291], [1574, 1238, 1606, 1290]),
        (40, [1899, 1664, 1969, 1781], [1903, 1676, 1958, 1779]),
    )
    exports = []
    for layer, collection, identifier in (("symbols", "masks_info", "id"),
                                           ("classification", "symbols", "mask_id"),
                                           ("connections", "nodes", "mask_id")):
        path = Path(folder) / f"pseudo_AFW (Vogtle)_{layer}.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        for symbol_index, original_box, corrected_box in corrections:
            matches = [row for row in data[collection] if row.get(identifier) == symbol_index]
            if len(matches) != 1 or matches[0].get("bbox") not in (original_box, corrected_box):
                raise RuntimeError(f"Supplied symbol {symbol_index} erratum does not identify the {layer} export")
            row = matches[0]
            row["bbox"] = list(corrected_box)
            if "area" in row:
                row["area"] = (corrected_box[2] - corrected_box[0]) * (corrected_box[3] - corrected_box[1])
            if "center" in row:
                row["center"] = [(corrected_box[0] + corrected_box[2]) / 2,
                                 (corrected_box[1] + corrected_box[3]) / 2]
        exports.append((path, data))
    for path, data in exports:
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def correct_title(path):
    path = Path(path)
    rows = json.loads(path.read_text(encoding="utf-8"))
    corrected_box = [2273, 637, 2310, 1144]
    corrected_text = "FSAR FIGURE 10A-1."
    originals = ([2273, 658, 2309, 990], [2274, 1028, 2310, 1144])
    corrected = [row for row in rows if row.get("bbox") == corrected_box]
    if corrected:
        if (len(rows) != 176 or len(corrected) != 1 or corrected[0].get("text") != corrected_text
                or corrected[0].get("rot") != "cw" or any(row.get("bbox") in originals for row in rows)):
            raise RuntimeError("Corrected title does not identify a consistent oracle export")
        return
    matches = [[index for index, row in enumerate(rows) if row.get("bbox") == box] for box in originals]
    if len(rows) != 177 or any(len(indices) != 1 for indices in matches):
        raise RuntimeError("Title finding does not identify the oracle fragments")
    first, second = matches[0][0], matches[1][0]
    if (rows[first].get("text") != "FIGURE 10A-1" or rows[second].get("text") != "FSAR"
            or rows[first].get("rot") != "cw" or rows[second].get("rot") != "cw"):
        raise RuntimeError("Title finding does not identify the original oracle text")
    rows[first]["bbox"] = corrected_box
    rows[first]["text"] = corrected_text
    del rows[second]
    path.write_text(json.dumps(rows, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def correct_mixed_fractions(path):
    path = Path(path)
    rows = json.loads(path.read_text(encoding="utf-8"))
    for box in ([1510, 1667, 1535, 1738], [2054, 1774, 2078, 1846]):
        matches = [row for row in rows if row.get("bbox") == box]
        if (len(matches) != 1 or matches[0].get("text") not in ('2-1/2"', '2 1/2"')
                or matches[0].get("rot") != "cw"):
            raise RuntimeError("Mixed-fraction finding does not identify the oracle export")
        matches[0]["text"] = '2 1/2"'
    path.write_text(json.dumps(rows, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def correct_symbol_classes(folder):
    corrections = (
        ("VLV_CHECK/MOTOR", "VLV_BUTTERFLY/MOTOR", 55,
         ((8, [1892, 2506, 1989, 2563]),
          (54, [1600, 2510, 1709, 2567]))),
        ("VLV_GATE/NONE", "VLV_CHECK/NONE", 9,
         ((21, [672, 1003, 703, 1058]),
          (31, [875, 1006, 907, 1060]),
          (26, [1016, 1004, 1048, 1058]),
          (5, [1227, 1005, 1257, 1057]),
          (0, [1364, 1008, 1398, 1064]),
          (28, [1575, 1010, 1608, 1064]),
          (36, [1714, 1011, 1745, 1065]),
          (22, [1923, 1010, 1954, 1065]))),
    )
    exports = []
    for layer, collection in (("classification", "symbols"), ("connections", "nodes")):
        path = Path(folder) / f"pseudo_AFW (Vogtle)_{layer}.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        for original_label, corrected_label, template_index, records in corrections:
            templates = [row for row in data[collection] if row.get("mask_id") == template_index]
            if len(templates) != 1 or templates[0].get("category") != corrected_label:
                raise RuntimeError(f"Expected {corrected_label} metadata is missing from the {layer} export")
            for symbol_index, box in records:
                matches = [row for row in data[collection] if row.get("mask_id") == symbol_index]
                if (len(matches) != 1 or matches[0].get("bbox") != box
                        or matches[0].get("category") not in (original_label, corrected_label)):
                    raise RuntimeError(f"Supplied class erratum does not identify symbol {symbol_index} in the {layer} export")
                matches[0]["category"] = corrected_label
                if "cluster_id" in matches[0]:
                    matches[0]["cluster_id"] = templates[0]["cluster_id"]
        if "categories" in data:
            data["categories"] = dict(Counter(row["category"] for row in data[collection]))
        if "num_clusters" in data:
            data["num_clusters"] = len({row["cluster_id"] for row in data[collection]})
        exports.append((path, data))
    for path, data in exports:
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    output = Path(sys.argv[1])
    correct_export(output / "pseudo_AFW (Vogtle)_text.json")
    correct_mixed_fractions(output / "pseudo_AFW (Vogtle)_text.json")
    correct_title(output / "pseudo_AFW (Vogtle)_text.json")
    correct_symbol_geometry(output)
    correct_symbol_classes(output)
