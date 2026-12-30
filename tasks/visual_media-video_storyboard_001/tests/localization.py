"""Presentation-clock landmarks from the retained frame sheets of the access copy."""

import math
import re
import unicodedata

FRAME = 1001 / 30000
END = 20264 * FRAME
PRECISION = 0.15

FADE_LIMITS = {
    'E01': (0, 0, 4.2, 5.0),
    'E02': (6.9, 8.3, 9.0, 10.5),
    'E03': (11.6, 13.1, 16.1, 17.3),
    'E04': (18.6, 19.2, 19.9, 20.5),
    'E18': (180.5, 181.6, 187.75, 187.75),
    'E24': (235.9, 236.7, 239.1, 239.9),
    'E35': (347.5, 348.4, 351.35, 352.6),
    'E70': (653.2, 654.3, 660.3, 661.1),
    'E71': (662.9, 663.7, 665.5, 666.2),
    'E72': (671.1, 671.9, END, END),
}

SEQUENCES = {
    'E09': (1857, (1987, 'Goat alone'), (2054, 'Round animal alone'), (2097, 'Iris on round animal before apology')),
    'E11': (2219, (2251, 'Return after apology card: iris on round animal'),
            (2299, 'Round animal alone in woods'), (2699, 'Goat rejoins it; pair together before fruit tree')),
    'E15': (4008, (4148, 'Wolf enters at fallen fruit'), (4251, 'Round animal flees'),
            (4291, 'Back to wolf at fruit')),
    'E19': (5627, (5769, 'Wide council'), (6213, 'Closer view along seated animals'),
            (6299, 'Row with round animal proposing plan')),
    'E26': (7503, (7644, 'Wolf on ledge'), (7809, 'Round animal below cliffs'),
            (7898, 'Back to wolf'), (7983, 'Wide valley'), (8024, 'Wolf leaps')),
    'E28': (8492, (8527, 'Iris on round animal before call card')),
    'E30': (8593, (8671, 'Wide after call: transformation to bear'), (8782, 'Wolf walking'),
            (8884, 'Bear stumbles and shrinks'), (8926, 'Wolf walking again')),
    'E31': (8926, (8981, 'Tentacled transformation'), (9069, 'Wolf approaches'),
            (9311, 'Wolf with tentacled figure')),
    'E34': (9499, (9592, 'Villagers wait'), (9752, 'Round animal returning alone'),
            (9947, 'Rejoins group'), (10036, 'Villagers in iris'), (10268, 'Round animal in iris')),
    'E38': (11119, (11193, 'Squirrel watching'), (11278, 'Circular view of dancers'),
            (11467, 'Return to squirrel turning with telescope')),
    'E42': (12083, (12099, 'Squirrel leaves after alarm card'), (12172, 'Rabbits scatter'),
            (12229, 'Other villagers run')),
    'E45': (12622, (12913, 'Hurry around houses'), (12953, 'Return to ladder'),
            (13058, 'Interior hearth and cloud'), (13099, 'Runs outside'),
            (13177, 'Dark figure by doorway'), (13372, 'Duck and rabbit in yard')),
    'E46': (13372, (13494, 'Barrel hiding place'), (13634, 'Wolf in woods'), (13826, 'Barrel tips')),
    'E49': (14862, (15071, 'Room with monkey and villagers'), (15177, 'Monkey in iris before card')),
    'E53': (16684, (16702, 'Monkey in iris after greeting'), (16753, 'Wolf in iris')),
    'E61': (17908, (17993, 'Wolf and monkey with chain at trunk'), (18094, 'Iris on linked monkeys'),
            (18136, 'Back to trunk before wide ravine')),
    'E66': (19082, (19129, 'Downward view'), (19247, 'Wolf with widening rings')),
    'E68': (19332, (19371, 'Bridge parts under wolf'), (19414, 'Wide view of fall')),
}


def landmarks(refs):
    shots = {}
    for event in refs:
        parent = event['id']
        if parent in SEQUENCES:
            start, *sequence = SEQUENCES[parent]
            for index, (end, label) in enumerate(sequence, 1):
                shots[f'{parent}.{index}'] = (parent, start * FRAME, end * FRAME, label)
                start = end
    return shots


def seconds(value):
    """Decode a display frame, elapsed time, or a 30-label NDF/DF clock."""
    if value is None:
        return None
    value = unicodedata.normalize('NFKC', str(value)).strip().lower()
    if re.fullmatch(r'f\d{1,8}', value):
        return int(value[1:]) * FRAME
    clock = re.fullmatch(r'(\d{1,2}):(\d\d):(\d\d)([:;])(\d\d)', value)
    if clock:
        hours, minutes, secs, separator, frames = clock.groups()
        if int(minutes) >= 60 or int(secs) >= 60 or int(frames) >= 30:
            return None
        minute = int(hours) * 60 + int(minutes)
        count = (minute * 60 + int(secs)) * 30 + int(frames)
        if separator == ';':
            if minute % 10 and int(secs) == 0 and int(frames) < 2:
                return None
            count -= 2 * (minute - minute // 10)
        return count * FRAME
    if re.fullmatch(r'(?:\d{1,3}:){0,2}\d{1,8}(?:[.,]\d+)?', value):
        total = 0.0
        for field in value.replace(',', '.').split(':'):
            total = total * 60 + float(field)
        return total
    return None


def interval(item):
    start = seconds(item['in'])
    end = seconds(item['out'])
    if end is not None and item['inclusive']:
        end += FRAME
    return start, end


def clock_evidence(text):
    """Numeric labels available to copy. Their role and association are the Judge's job."""
    text = unicodedata.normalize('NFKC', text)
    # Keep the entry number in "Shot 72: 05:10.68" out of the clock. A bare
    # list number needs a following clock to distinguish it from "05: 10.68".
    text = re.sub(r'(?i)(?:\b(?:shot|card|cut)(?:[ \t]*(?:no\.?|#))?|#)[ \t]*'
                  r'\d+[ \t]*:(?:[ \t]+(?=\d)|(?=\d+:\d))', ' ', text)
    text = re.sub(r'(?m)^[ \t]*\d+:[ \t]+(?=\d+:\d)', '', text)
    text = re.sub(r'(?<=\d);\s+(?=\d+:)', ' ', text)
    text = re.sub(r'(?<=\d) *([:;]) *(?=\d)', r'\1', text)
    evidence = set()
    for token in re.findall(r'\d+(?::\d+){0,3}(?:;\d\d(?!\d))?(?:[.,]\d+)?', text):
        value = seconds(token)
        if value is not None:
            evidence.add(round(value, 4))
        if token.count(':') + token.count(';') == 2:
            value = seconds('00:' + token)
            if value is not None:
                evidence.add(round(value, 4))
        if token.count(':') == 3:
            prefix, frames = token.rsplit(':', 1)
            value = seconds(prefix + ';' + frames)
            if value is not None:
                evidence.add(round(value, 4))
        if re.fullmatch(r'\d{1,8}|\d{1,3},\d{3}', token):
            count = int(token.replace(',', ''))
            evidence.update((round(count * FRAME, 4), round((count - 1) * FRAME, 4), round(count / 1000, 4)))
    for match in re.finditer(r"(\d{1,2})\s*(?:m(?:in(?:utes?)?)?|['′])\s*(\d{1,2}(?:[.,]\d+)?)", text, re.I):
        evidence.add(round(seconds(':'.join(match.groups())), 4))
    for match in re.finditer(r'(\d{1,3}:\d\d(?:[.,]\d+)?)\s*[-–—]\s*(\d\d(?:[.,]\d+)?)(?![\d:])', text):
        evidence.add(round(seconds(match[1].split(':')[0] + ':' + match[2]), 4))
    return evidence


def supported(item, evidence):
    for key in ('in', 'out'):
        label = item[key]
        if label is not None:
            value = seconds(label)
            if value is None or round(value, 4) not in evidence:
                return False
    return True


def card_limits(event):
    start, end = event['start_s'], event['end_s']
    return FADE_LIMITS.get(event['id'], (start, start, end, end))


def window(start, end, limits):
    """Limits bracket acceptable in and out separately; hard cuts have zero-width brackets."""
    if start is None or end is None or not math.isfinite(start) or not math.isfinite(end) or start >= end:
        return 'missing'
    first, latest, earliest, last = limits
    if end <= first or start >= last:
        return 'off'
    if (first - PRECISION <= start <= latest + PRECISION
            and earliest - PRECISION <= end <= last + PRECISION):
        return 'precise'
    return 'loose'


def coverage(shots, reports):
    """Count distinct localized pictures, not rows, repeated mentions or bare cut points."""
    hits = set()
    for item in reports:
        key = item['id']
        _, first, last, _ = shots[key]
        start, end = interval(item)
        if (not item.get('unsupported_labels') and item['quote'].strip()
                and window(start, end, (first, first, last, last)) == 'precise'):
            hits.add(key)
    return hits
