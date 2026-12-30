"""Read the numeric HUD after stage alignment; never compare routes across PNGs."""

import cv2
import numpy as np


FIELDS = {
    'level': (89, 43, 122, 75),
    'hp': (82, 85, 151, 106),
    'attack': (82, 109, 151, 130),
    'defence': (82, 132, 151, 152),
    'gold': (82, 154, 151, 174),
    'experience': (82, 176, 151, 197),
    'yellow': (94, 215, 133, 242),
    'blue': (94, 248, 133, 275),
    'red': (94, 281, 133, 308),
}
OPENING = dict(level=1, hp=1000, attack=10, defence=10, gold=0, experience=0,
               yellow=0, blue=1, red=1)
KEYS = ('yellow', 'blue', 'red')
MIN_GLYPH = 0.83


def glyph(ink):
    count, regions, components, _ = cv2.connectedComponentsWithStats((ink > 32).astype(np.uint8))
    if count == 1:
        return None
    main = 1 + components[1:, -1].argmax()
    _, _, width, height, _ = components[main]
    if width < 3 or height < 7:
        return None
    ink = ink * cv2.dilate((regions == main).astype(np.uint8), np.ones((3, 3)))
    patch = cv2.resize(ink, None, fx=4, fy=4)
    left, top, width, height = cv2.boundingRect((patch > 49).astype(np.uint8))
    if not width or not height:
        return None
    patch = cv2.resize(patch[top:top+height, left:left+width], (16, 20))
    patch = cv2.GaussianBlur(np.pad(patch, 2), (5, 5), 0.9)
    return patch / np.linalg.norm(patch)


def number(stage, field):
    """Isolate white strokes, undo the italic slant and split at the digit pitch."""
    left, top, right, bottom = FIELDS[field]
    ink = np.maximum(stage[top:bottom, left:right].min(axis=2) - 131, 0)
    if field != 'level':
        shear = np.float32([[1, 0.24, -0.12 * ink.shape[0]], [0, 1, 0]])
        ink = cv2.warpAffine(ink, shear, ink.shape[::-1])
    start, _, width, height = cv2.boundingRect((ink > 32).astype(np.uint8))
    if field == 'level':
        pitch, max_height = 15, 23
    elif field in KEYS:
        pitch, max_height = 14, 19
    else:
        pitch, max_height = 10.65, 15
    count = max(1, round((width + 2) / pitch))
    if not height or height > max_height:
        return []
    edges = [round(start + width/2 + (index - count/2) * pitch)
             for index in range(1, count)]
    return [glyph(piece) for piece in np.split(ink, edges, axis=1)]


def templates(frames, digits):
    """Use the reference font, not the reference route, as the digit alphabet."""
    samples = []
    labels = []
    for floor, field, text in [(1, 'hp', '1000'), (2, 'hp', '870'),
                               (4, 'hp', '1179'), (4, 'attack', '23'),
                               (5, 'hp', '363'), (2, 'gold', '4'), (1, 'gold', '0'),
                               (1, 'yellow', '0'), (1, 'blue', '1'), (5, 'gold', '67'),
                               (4, 'yellow', '6'), (5, 'experience', '88')]:
        for char, sample in zip(text, number(frames[f'floor{floor}'][0], field), strict=True):
            samples.append(sample)
            labels.append(char)
    samples.append(glyph(cv2.dilate(np.maximum(digits['floor5'] - 131, 0), np.ones((6, 4)))))
    labels.append('5')
    return np.stack(samples), labels


def invalid_stats(floor, stats):
    """Overestimate available resources, ignoring damage, access costs and order. Floors 6-20 have
    no such estimate: there only a living hero no weaker than at the opening is required."""
    if floor > 5:
        if stats['hp'] < 1 or min(stats['attack'], stats['defence']) < 10:
            return 'invalid health or strength for this arrival'
        return ''
    if floor == 1:
        return '' if stats == OPENING else 'status does not match the original opening'
    if stats['level'] != 1 or stats['hp'] < 1 or min(stats['attack'], stats['defence']) < 10:
        return 'invalid level, health or strength for this arrival'
    if stats['experience'] < 4 or (floor <= 3 and stats['gold'] < 4):
        return 'status lacks mandatory first-floor combat rewards'
    free_hp, free_attack, free_defence, gold, experience, keys = {
        2: (2900, 13, 13, 62, 50, (11, 3, 2)),
        3: (5500, 25, 25, 62, 50, (20, 4, 3)),
        4: (6000, 38, 28, 106, 92, (28, 4, 3)),
        5: (6800, 44, 34, 268, 229, (30, 4, 3)),
    }[floor]
    if any(stats[color] > limit for color, limit in zip(KEYS, keys)):
        return 'key count exceeds the supply before this floor'
    buys = sum(max(0, (stats[field] - free + gain - 1) // gain)
               for field, free, gain in [('hp', free_hp, 800), ('attack', free_attack, 4),
                                         ('defence', free_defence, 4)])
    if (stats['experience'] > experience or (floor <= 3 and buys > 0)
            or stats['gold'] + 25 * buys > gold):
        return 'status exceeds the resources available before this floor'
    return ''


def check_hud(floor, stage, frames, digits):
    alphabet, labels = templates(frames, digits)
    stats = {}
    weakest = 1.0
    for field in FIELDS:
        parts = number(stage, field)
        if not parts or any(part is None for part in parts):
            return stats, 0.0, f'missing or unreadable {field}'
        if field == 'level' and floor <= 5:
            reference = number(frames['floor1'][0], 'level')[0]
            confidence = float((parts[0] * reference).sum()) if len(parts) == 1 else 0.0
            value = 1
        else:
            scores = []
            for part in parts:
                padded = np.pad(part, 2)
                scores.append([cv2.matchTemplate(padded, ref, cv2.TM_CCORR).max() for ref in alphabet])
            scores = np.array(scores)
            confidence = float(scores.max(axis=1).min())
            value = int(''.join(labels[index] for index in scores.argmax(axis=1)))
        if field == 'level' and floor > 5:
            stats[field] = value  # its own font, not in the alphabet: reported, never decisive
            continue
        weakest = min(weakest, confidence)
        if confidence < MIN_GLYPH:
            return stats, weakest, f'unreadable or invalid {field}'
        stats[field] = value
    return stats, weakest, invalid_stats(floor, stats)
