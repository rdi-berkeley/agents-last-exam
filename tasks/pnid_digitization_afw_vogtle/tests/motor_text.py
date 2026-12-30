"""Locate circled motor letters from source pixels, without a text answer table."""

from functools import lru_cache
import math

import cv2
import numpy as np

from text_geometry import text_margin_match


@lru_cache(maxsize=1)
def motor_templates():
    templates = []
    scale = 4
    for radius in range(10, 20):
        size = (radius * 2 + 5) * scale
        center = size // 2
        for apex in (0.05, 0.35, 0.65):
            for width in (0.5, 0.6):
                for stroke in (2, 3):
                    for offset in (-2, 0, 2):
                        image = np.full((size, size), 255, np.uint8)
                        cv2.circle(image, (center, center), radius * scale, 0, 2 * scale, cv2.LINE_AA)
                        points = [(-width, 0.65), (-width, -0.65), (0, apex),
                                  (width, -0.65), (width, 0.65)]
                        vertices = np.array([[round(center + across * radius * scale),
                                              round(center + (down * radius + offset) * scale)]
                                             for across, down in points], np.int32)
                        glyph = np.zeros_like(image)
                        cv2.polylines(glyph, [vertices], False, 255, (stroke + 1) * scale, cv2.LINE_AA)
                        cv2.polylines(image, [vertices], False, 0, stroke * scale, cv2.LINE_AA)
                        image = cv2.resize(image, (size // scale, size // scale), interpolation=cv2.INTER_AREA)
                        glyph = cv2.resize(glyph, (size // scale, size // scale), interpolation=cv2.INTER_AREA) > 128
                        image = cv2.GaussianBlur(image, (3, 3), 0.7)
                        for turns, rotation in enumerate(("0", "cw", "180", "ccw")):
                            templates.append((rotation, np.rot90(image, turns).copy(),
                                              np.rot90(glyph, turns).copy()))
    return templates


def locate_motor_letter(image, symbol_box):
    left, top = math.floor(symbol_box[0]), math.floor(symbol_box[1])
    right, bottom = math.ceil(symbol_box[2]), math.ceil(symbol_box[3])
    crop = np.asarray(image.crop((left, top, right, bottom)))
    peaks = {}
    for rotation, template, glyph in motor_templates():
        height, width = template.shape
        if height > crop.shape[0] or width > crop.shape[1]:
            continue
        scores = cv2.matchTemplate(crop, template, cv2.TM_CCOEFF_NORMED)
        _, correlation, _, location = cv2.minMaxLoc(scores)
        if rotation in peaks and correlation <= peaks[rotation]["correlation"]:
            continue
        offset_x, offset_y = location
        visible = (crop[offset_y:offset_y + height, offset_x:offset_x + width] < 128) & glyph
        rows, columns = np.nonzero(visible)
        pixels = [(left + offset_x + int(column), top + offset_y + int(row))
                  for row, column in zip(rows, columns)]
        if not pixels:
            continue
        peaks[rotation] = {"rot": rotation, "correlation": correlation,
                           "ink_components": [pixels],
                           "bbox": [min(point[0] for point in pixels), min(point[1] for point in pixels),
                                    max(point[0] for point in pixels) + 1, max(point[1] for point in pixels) + 1]}
    ordered = sorted(peaks.values(), key=lambda row: -row["correlation"])
    if len(ordered) != 4 or ordered[0]["correlation"] < 0.6:
        raise RuntimeError("Could not locate the MOTOR letter in the canonical source")
    separation = ordered[0]["correlation"] - ordered[1]["correlation"]
    if separation < 0.02:
        raise RuntimeError("Could not resolve the MOTOR letter's source reading direction")
    return dict(ordered[0], direction_separation=separation)


def inspect_motor_letters(reference):
    cv2.setNumThreads(1)
    return [dict(locate_motor_letter(reference["text_source_image"], symbol["bbox"]),
                 reference_symbol_index=index)
            for index, symbol in enumerate(reference["symbols"]) if symbol["act"] == "MOTOR"]


def motor_letter_match(box, rotation, letter, reference, cache):
    if rotation != letter["rot"]:
        return None
    option = dict(letter, indices=())
    return text_margin_match(box, option, reference["text_source_image"], cache, reference["texts"],
                             components=letter["ink_components"])
