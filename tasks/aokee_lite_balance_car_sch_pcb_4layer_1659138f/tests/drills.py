import re

from gerbonara import ExcellonFile


def normalize_slots(text):
    coordinate = r'(?:[XY][+-]?(?:\d+(?:\.\d*)?|\.\d+))'
    lines = []
    for line in text.splitlines():
        match = re.fullmatch(rf'({coordinate}+)G85({coordinate}+)', line.strip(), re.I)
        if match:
            start, end = match.groups()
            lines.extend(['G00' + start, 'M15', 'G01' + end, 'M16', 'G05'])
        else:
            lines.append(line)
    return '\n'.join(lines)


def parse_drills(text, filename):
    return ExcellonFile.from_string(normalize_slots(text), filename=filename)
