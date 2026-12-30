"""Geometry-equivalent text matching and complete pipe precision accounting."""

import math
import re
from fractions import Fraction
import unicodedata

import score_pnid
from motor_text import motor_letter_match
from pipe_geometry import select_pipe_reference
from text_geometry import text_margin_match


def norm_ocr_text(text):
    normalized = score_pnid.norm_text(text)
    mixed = re.fullmatch(r'([1-9][0-9]*)(?:[ -]([0-9]+)/([0-9]+)|([¼½¾⅐⅑⅒⅓⅔⅕⅖⅗⅘⅙⅚⅛⅜⅝⅞]))"', normalized)
    if mixed is None:
        return normalized
    whole, numerator, denominator, vulgar = mixed.groups()
    if vulgar is not None:
        fraction = Fraction(unicodedata.normalize("NFKD", vulgar).replace("⁄", "/"))
    else:
        numerator, denominator = int(numerator), int(denominator)
        if not 0 < numerator < denominator:
            return normalized
        fraction = Fraction(numerator, denominator)
    return f'{whole} {fraction.numerator}/{fraction.denominator}"'


def reading_box(box, rotation):
    left, top, right, bottom = box
    if rotation == "cw":
        return [-bottom, left, -top, right]
    if rotation == "ccw":
        return [top, -right, bottom, -left]
    if rotation == "180":
        return [-right, -bottom, -left, -top]
    return list(box)


def union_box(boxes):
    return [min(box[0] for box in boxes), min(box[1] for box in boxes),
            max(box[2] for box in boxes), max(box[3] for box in boxes)]


def reading_segment(segment, rotation):
    start_x, start_y, end_x, end_y = segment
    if rotation == "cw":
        return [-start_y, start_x, -end_y, end_x]
    if rotation == "ccw":
        return [start_y, -start_x, end_y, -end_x]
    if rotation == "180":
        return [-start_x, -start_y, -end_x, -end_y]
    return list(segment)


def crosses_gap(segment, gap):
    delta = [segment[2] - segment[0], segment[3] - segment[1]]
    span = clipped_interval(segment[:2], delta, ((gap[0], gap[2]), (gap[1], gap[3])))
    return span is not None and span[0] < span[1]


def text_options(reference):
    texts = reference["texts"]
    options = [{"indices": (index,), "bbox": row["bbox"], "text": row["text"],
                "rot": score_pnid.norm_rot(row.get("rot"))}
               for index, row in enumerate(texts)]
    for rotation in ("0", "cw", "ccw", "180"):
        boxes = {index: reading_box(row["bbox"], rotation)
                 for index, row in enumerate(texts)
                 if score_pnid.norm_rot(row.get("rot")) == rotation}
        ordered = sorted(boxes, key=lambda index: (boxes[index][0], boxes[index][1], index))
        obstacles = [reading_box(row["bbox"], rotation) for row in reference["symbols"] + texts]
        pipes = [reading_segment(segment, rotation)
                 for style in ("solid", "dashed") for segment in reference["lines"][style]]
        for first in ordered:
            group = [first]
            while True:
                previous = boxes[group[-1]]
                compatible = []
                for following in ordered:
                    candidate = boxes[following]
                    if following in group or candidate[0] < previous[2]:
                        continue
                    joined = [boxes[index] for index in group] + [candidate]
                    heights = [box[3] - box[1] for box in joined]
                    centers = [(box[1] + box[3]) / 2 for box in joined]
                    if max(heights) > 1.25 * min(heights):
                        continue
                    if max(centers) - min(centers) > 0.25 * min(heights):
                        continue
                    if candidate[0] - previous[2] > 1.25 * max(heights):
                        continue
                    gap = [previous[2], max(previous[1], candidate[1]),
                           candidate[0], min(previous[3], candidate[3])]
                    if any(min(gap[2], obstacle[2]) > max(gap[0], obstacle[0])
                           and min(gap[3], obstacle[3]) > max(gap[1], obstacle[1])
                           for obstacle in obstacles):
                        continue
                    if any(crosses_gap(segment, gap) for segment in pipes):
                        continue
                    compatible.append(following)
                if not compatible:
                    break
                following = min(compatible, key=lambda index: (boxes[index][0], boxes[index][1], index))
                group.append(following)
                options.append({"indices": tuple(group),
                                "bbox": union_box([texts[index]["bbox"] for index in group]),
                                "text": " ".join(texts[index]["text"].strip() for index in group),
                                "rot": rotation})
    return options


def score_text(prediction, reference, threshold=score_pnid.IOU_THR):
    if prediction["texts"] is None:
        return {"available": False, "score": 0.0, "note": "no text file in the prediction"}
    options = text_options(reference)
    candidates = []
    margin_evidence, ink_cache = {}, {}
    source_image = reference.get("text_source_image")
    for pred_index, row in enumerate(prediction["texts"]):
        for option_index, option in enumerate(options):
            overlap = score_pnid.iou(row["bbox"], option["bbox"])
            if overlap >= threshold:
                candidates.append((0, -overlap, pred_index, option_index))
            elif source_image is not None:
                evidence = text_margin_match(row["bbox"], option, source_image, ink_cache, reference["texts"])
                if evidence is not None:
                    margin_evidence[pred_index, option_index] = evidence
                    candidates.append((1, -overlap, pred_index, option_index))
    used_predictions, used_references, matches = set(), set(), []
    margin_matches = []
    for method, negative_overlap, pred_index, option_index in sorted(candidates):
        option = options[option_index]
        if pred_index in used_predictions or used_references.intersection(option["indices"]):
            continue
        used_predictions.add(pred_index)
        used_references.update(option["indices"])
        matches.append((pred_index, option, -negative_overlap))
        if method == 1:
            margin_matches.append({"prediction_index": pred_index,
                                   "reference_indices": list(option["indices"]),
                                   "iou": -negative_overlap,
                                   **margin_evidence[pred_index, option_index]})
    matchable_predictions = {candidate[2] for candidate in candidates}
    optional_rows, optional_symbols = [], set()
    for pred_index, row in enumerate(prediction["texts"]):
        if pred_index in matchable_predictions or score_pnid.norm_text(row["text"]) != "M":
            continue
        for letter in reference["motor_letter_evidence"]:
            symbol_index = letter["reference_symbol_index"]
            if symbol_index in optional_symbols:
                continue
            evidence = motor_letter_match(row["bbox"], score_pnid.norm_rot(row.get("rot")),
                                          letter, reference, ink_cache)
            if evidence is not None:
                optional_symbols.add(symbol_index)
                optional_rows.append({"prediction_index": pred_index,
                                      "reference_symbol_index": symbol_index,
                                      "bbox": row["bbox"],
                                      "source_letter": {key: value for key, value in letter.items()
                                                        if key != "ink_components"},
                                      "coverage": evidence,
                                      "reason": "One source-aligned, correctly oriented MOTOR letter is optional."})
                break
    collapsed = sum(len(option["indices"]) - 1 for _, option, _ in matches)
    count_pred = len(prediction["texts"]) - len(optional_rows)
    count_ref = len(reference["texts"]) - collapsed
    accuracies, credits, exact, rotations, grouped = [], [], 0, 0, []
    for pred_index, option, overlap in matches:
        row = prediction["texts"][pred_index]
        predicted_text, expected_text = norm_ocr_text(row["text"]), norm_ocr_text(option["text"])
        accuracy = score_pnid.char_accuracy(predicted_text, expected_text)
        rotation_ok = score_pnid.norm_rot(row.get("rot")) == option["rot"]
        accuracies.append(accuracy)
        credits.append(accuracy if rotation_ok else 0.0)
        rotations += rotation_ok
        exact += predicted_text == expected_text
        if len(option["indices"]) > 1:
            grouped.append({"prediction_index": pred_index, "reference_indices": list(option["indices"]),
                            "iou": overlap, "character_accuracy": accuracy,
                            "rotation_correct": rotation_ok})
    precision, recall, score = score_pnid.prf(sum(credits), count_pred, count_ref)
    detect_precision, detect_recall, detect_score = score_pnid.prf(len(matches), count_pred, count_ref)
    exact_precision, exact_recall, exact_score = score_pnid.prf(exact, count_pred, count_ref)
    _, _, ignoring_rotation = score_pnid.prf(sum(accuracies), count_pred, count_ref)
    return {"available": True, "n_pred": len(prediction["texts"]),
            "n_pred_effective_lines": count_pred, "optional_rows": optional_rows,
            "reference_errata": reference.get("text_errata", []),
            "n_ref": len(reference["texts"]),
            "n_ref_effective_lines": count_ref, "n_matched": len(matches),
            "n_reference_fragments_matched": len(used_references), "grouped_matches": grouped,
            "margin_matches": margin_matches,
            "iou_threshold": threshold,
            "detection": {"precision": detect_precision, "recall": detect_recall, "f1": detect_score},
            "ocr_on_matched": {"exact_rate": exact / len(matches) if matches else 0.0,
                               "char_accuracy": sum(accuracies) / len(matches) if matches else 0.0},
            "end_to_end_soft": {"precision": precision, "recall": recall, "f1": score},
            "end_to_end_exact": {"precision": exact_precision, "recall": exact_recall, "f1": exact_score},
            "rotation_accuracy_matched": rotations / len(matches) if matches else None,
            "soft_f1_ignoring_rot": ignoring_rotation, "score": score}


def clipped_interval(start, delta, limits):
    lower, upper = Fraction(0), Fraction(1)
    for origin, direction, bounds in zip(start, delta, limits):
        if direction == 0:
            if not bounds[0] <= origin <= bounds[1]:
                return None
            continue
        enter, leave = sorted(((bounds[0] - origin) / direction, (bounds[1] - origin) / direction))
        lower, upper = max(lower, enter), min(upper, leave)
        if lower > upper:
            return None
    return lower, upper


def outside_pixels(segments, width, height, tolerance):
    limits = ((-tolerance, width - 1 + tolerance), (-tolerance, height - 1 + tolerance))
    intervals, points = {}, set()
    for segment in segments:
        if all(limits[axis][0] <= segment[offset + axis] <= limits[axis][1]
               for offset in (0, 2) for axis in (0, 1)):
            continue
        start = [Fraction(value) for value in segment[:2]]
        end = [Fraction(value) for value in segment[2:]]
        delta = [finish - begin for begin, finish in zip(start, end)]
        if not any(delta):
            points.add(tuple(start))
            continue
        major = 0 if abs(delta[0]) >= abs(delta[1]) else 1
        minor = 1 - major
        if delta[major] < 0:
            start, end = end, start
            delta = [-value for value in delta]
        slope = delta[minor] / delta[major]
        intercept = start[minor] - slope * start[major]
        key = (major, round(slope, 12), round(intercept, 6))
        pieces = intervals.setdefault(key, [])
        inside = clipped_interval(start, delta, limits)
        if inside is None:
            pieces.append((start[major], end[major]))
        else:
            lower, upper = inside
            if lower > 0:
                pieces.append((start[major], start[major] + lower * delta[major]))
            if upper < 1:
                pieces.append((start[major] + upper * delta[major], end[major]))
    total = len(points)
    for pieces in intervals.values():
        if not pieces:
            continue
        lower, upper = sorted(pieces)[0]
        for begin, finish in sorted(pieces)[1:]:
            if begin > upper:
                total += math.ceil(upper - lower)
                lower, upper = begin, finish
            else:
                upper = max(upper, finish)
        total += math.ceil(upper - lower)
    return total


def symbol_interiors(reference, tolerance):
    boxes = [symbol["bbox"] for symbol in reference["symbols"]]
    interiors = []
    for box in boxes:
        left, top = math.floor(box[0] + tolerance) + 1, math.floor(box[1] + tolerance) + 1
        right, bottom = math.ceil(box[2] - tolerance) - 1, math.ceil(box[3] - tolerance) - 1
        if left <= right and top <= bottom:
            interiors.append([left, top, right, bottom])
    return score_pnid._symbol_mask(reference["width"], reference["height"], interiors, 0)


def score_lines(prediction, reference):
    reference, equivalences = select_pipe_reference(prediction, reference)
    result = score_pnid.score_lines(prediction, reference)
    result["source_equivalences"] = equivalences
    if prediction["lines"] is None:
        return result
    width, height = reference["width"], reference["height"]
    tolerance = result["tolerance_px"]
    predicted = prediction["lines"]["solid"] + prediction["lines"]["dashed"]
    expected = reference["lines"]["solid"] + reference["lines"]["dashed"]
    drawn = score_pnid._draw_lines(width, height, predicted, 1)
    supported = score_pnid._draw_lines(width, height, expected, 2 * tolerance + 1)
    interior_errors = int((drawn & symbol_interiors(reference, tolerance) & ~supported).sum())
    exterior_errors = outside_pixels(predicted, width, height, tolerance)
    baseline = result["all"]
    count_pred = baseline["pred_px"] + interior_errors + exterior_errors
    true_pixels = round(baseline["precision"] * baseline["pred_px"])
    precision = true_pixels / count_pred if count_pred else baseline["precision"]
    recall = baseline["recall"]
    score = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    result["masked_geometry"] = baseline
    result["boundary_audit"] = {"tolerance_px": tolerance,
                                "unsupported_interior_pixels": interior_errors,
                                "outside_canvas_pixels": exterior_errors}
    result["all"] = dict(baseline, precision=precision, f1=score, pred_px=count_pred)
    result["score"] = score
    return result


def score_page(prediction, reference):
    detection, matches = score_pnid.score_symbols(prediction, reference)
    detection["reference_errata"] = reference.get("symbol_errata", [])
    stages = {"symbol_detection": detection,
              "symbol_classification": score_pnid.score_classes(prediction, reference, matches),
              "line_detection": score_lines(prediction, reference),
              "text_detection_ocr": score_text(prediction, reference),
              "connection": score_pnid.score_links(prediction, reference, matches)}
    stages["symbol_classification"]["reference_errata"] = reference.get("class_errata", [])
    scores = {name: float(stages[name]["score"]) for name in score_pnid.STAGES}
    scores["overall"] = math.prod(scores.values())
    return {"image_size": [reference["width"], reference["height"]], "stages": stages,
            "scores": scores, "files": {"pred": prediction["source"], "ref": reference["source"]}}
