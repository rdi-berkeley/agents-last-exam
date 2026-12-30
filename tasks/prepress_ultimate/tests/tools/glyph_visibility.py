"""Compare printed live ink with complete embedded glyph outlines."""

import math

import fitz
import numpy as np
from scipy import ndimage
from fontTools.pens.recordingPen import DecomposingRecordingPen, RecordingPen
from fontTools.pens.qu2cuPen import Qu2CuPen


def glyph_shape(font, name):
    glyphs = font.getGlyphSet()
    recording = DecomposingRecordingPen(glyphs)
    glyphs[name].draw(recording)
    cubic = RecordingPen()
    recording.replay(Qu2CuPen(cubic, max_err=1e-6, all_cubic=True))
    units = font['head'].unitsPerEm
    operations = [(operation, tuple(tuple(float(value) / units for value in point)
                                    for point in points)) for operation, points in cubic.value]
    width = getattr(glyphs[name], 'width', None)
    if width is None and 'hmtx' in font:
        width = font['hmtx'][name][0]
    return operations, float(width or 0) / units


def expected_glyph_ink(glyphs):
    rasters = []
    scale = 300 / 72
    with fitz.open() as document:
        for span, cluster in glyphs:
            code, glyph, origin, bounds = cluster[0]
            operations, advance = span.get('_glyph_shapes', {}).get(glyph, ((), 0))
            if not operations:
                rasters.append(None)
                continue
            cell = fitz.Rect(bounds)
            for character in cluster[1:]:
                cell |= fitz.Rect(character[3])
            left, top = math.floor(cell.x0 * scale) - 1, math.floor(cell.y0 * scale) - 1
            right, bottom = math.ceil(cell.x1 * scale) + 1, math.ceil(cell.y1 * scale) + 1
            page = document.new_page(width=(right - left) / scale, height=(bottom - top) / scale)
            drawing = page.new_shape()
            direction_x, direction_y = span['dir']
            size = span['size']
            box = fitz.Rect(bounds)
            measured = ((box.width - abs(direction_y) * size) * abs(direction_x)
                        + (box.height - abs(direction_x) * size) * abs(direction_y))
            horizontal = measured / advance if advance > 0 and measured > 0 else size

            def transform(point):
                along, up = point[0] * horizontal, point[1] * size
                return fitz.Point(origin[0] - left / scale + along * direction_x + up * direction_y,
                                  origin[1] - top / scale + along * direction_y - up * direction_x)

            first = current = None
            for operation, points in operations:
                if operation == 'moveTo':
                    first = current = transform(points[0])
                elif operation == 'lineTo':
                    for point in points:
                        following = transform(point)
                        drawing.draw_line(current, following)
                        current = following
                elif operation == 'curveTo':
                    for offset in range(0, len(points), 3):
                        control1, control2, following = map(transform, points[offset:offset + 3])
                        drawing.draw_bezier(current, control1, control2, following)
                        current = following
                elif operation == 'closePath' and first is not None:
                    drawing.draw_line(current, first)
                    current = first
            stroke = span.get('type') == 1
            drawing.finish(color=(0, 0, 0) if stroke else None, fill=None if stroke else (0, 0, 0),
                           width=span.get('linewidth') or 1, closePath=False)
            drawing.commit()
            pixmap = page.get_pixmap(matrix=fitz.Matrix(scale, scale), colorspace=fitz.csGRAY)
            ink = np.frombuffer(pixmap.samples, np.uint8).reshape(pixmap.height, pixmap.width) < 192
            rasters.append({'origin': (left, top), 'ink': ink})
            document.delete_page(0)
    return rasters


def readable_identities(expected, changed, owner):
    identities = set()
    height, width = changed.shape
    for identity, raster in enumerate(expected):
        if raster is None:
            continue
        left, top = raster['origin']
        ink = raster['ink']
        printed = np.zeros_like(ink)
        x0, y0 = max(0, left), max(0, top)
        x1, y1 = min(width, left + ink.shape[1]), min(height, top + ink.shape[0])
        if x1 > x0 and y1 > y0:
            printed[y0 - top:y1 - top, x0 - left:x1 - left] = (
                changed[y0:y1, x0:x1] & (owner[y0:y1, x0:x1] == identity))
        if readable_glyph(ink, printed):
            identities.add(identity)
    return identities


def printed_glyph_bounds(glyphs, boxes, changed, owner):
    """Retain compact printed ink and bounds, independently of copy readability."""
    visible = []
    height, width = changed.shape
    scale = 300 / 72
    for identity, bounds in boxes:
        cell = fitz.Rect(bounds) * fitz.Matrix(scale, scale)
        left, top = max(0, math.floor(cell.x0) - 1), max(0, math.floor(cell.y0) - 1)
        right, bottom = min(width, math.ceil(cell.x1) + 1), min(height, math.ceil(cell.y1) + 1)
        if right <= left or bottom <= top:
            continue
        printed = changed[top:bottom, left:right] & (owner[top:bottom, left:right] == identity)
        rows, columns = np.nonzero(printed)
        if not len(rows):
            continue
        span, cluster = glyphs[identity]
        row_start, row_end = int(rows.min()), int(rows.max()) + 1
        column_start, column_end = int(columns.min()), int(columns.max()) + 1
        visible.append({'text': ''.join(chr(character[0]) for character in cluster),
                        'bbox': [(left + column_start) * 72 / 300,
                                 (top + row_start) * 72 / 300,
                                 (left + column_end) * 72 / 300,
                                 (top + row_end) * 72 / 300],
                        'ink_origin_px': (left + column_start, top + row_start),
                        'ink_mask': printed[row_start:row_end, column_start:column_end].copy()})
    return visible


def glyph_owners(expected, boxes, shape):
    """Prefer exact ink ownership, then assign unclaimed antialias fringe pixels."""
    owner = np.full(shape, -1, np.int32)
    height, width = shape
    scale = 300 / 72
    for identity, raster in enumerate(expected):
        if raster is None:
            cell = fitz.Rect(boxes[identity][1]) * fitz.Matrix(scale, scale)
            left, top = math.floor(cell.x0) - 1, math.floor(cell.y0) - 1
            ink = np.ones((math.ceil(cell.y1) + 1 - top, math.ceil(cell.x1) + 1 - left), bool)
        else:
            left, top = raster['origin']
            ink = raster['ink']
        x0, y0 = max(0, left), max(0, top)
        x1, y1 = min(width, left + ink.shape[1]), min(height, top + ink.shape[0])
        if x1 > x0 and y1 > y0:
            owner[y0:y1, x0:x1][ink[y0 - top:y1 - top, x0 - left:x1 - left]] = identity
    for identity in reversed(range(len(expected))):
        raster = expected[identity]
        if raster is None:
            continue
        left, top = raster['origin']
        ink = ndimage.binary_dilation(raster['ink'], structure=np.ones((3, 3), bool))
        x0, y0 = max(0, left), max(0, top)
        x1, y1 = min(width, left + ink.shape[1]), min(height, top + ink.shape[0])
        if x1 > x0 and y1 > y0:
            selected = owner[y0:y1, x0:x1]
            margin = ink[y0 - top:y1 - top, x0 - left:x1 - left]
            selected[margin & (selected < 0)] = identity
    return owner


def readable_glyph(expected, printed):
    if not expected.any() or not printed.any():
        return False
    expected_area = expected.sum()
    if expected_area >= 30 and printed.sum() / expected_area < .5:
        return False
    surviving = ndimage.binary_dilation(printed, structure=np.ones((5, 5), bool)) & expected
    if surviving.sum() / expected.sum() < .90:
        return False
    labels, count = ndimage.label(expected, structure=np.ones((3, 3), bool))
    for component in range(1, count + 1):
        mask = labels == component
        if mask.sum() >= 3 and surviving[mask].mean() < .85:
            return False
    occupied = np.argwhere(expected)
    lower, upper = occupied.min(axis=0), occupied.max(axis=0) + 1
    for axis in (0, 1):
        boundaries = np.linspace(lower[axis], upper[axis], 4).astype(int)
        for start, end in zip(boundaries, boundaries[1:]):
            region = [slice(None), slice(None)]
            region[axis] = slice(start, end)
            mask = expected[tuple(region)]
            if mask.sum() >= 3 and surviving[tuple(region)][mask].mean() < .75:
                return False
    return True
