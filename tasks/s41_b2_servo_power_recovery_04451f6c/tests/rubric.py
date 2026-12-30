import re


def load_rubric(path):
    criteria = []
    gates = {}
    group = None
    index = 0
    for line in path.read_text(encoding='utf-8-sig').splitlines():
        heading = re.match(r'^([A-E]) \|', line)
        if heading:
            group = heading[1]
            index = 0
        item = re.match(r'^  (?:(A[1-7]) / )?(\d+) \| (.+)', line)
        if item:
            index += 1
            identifier = item[1] or f'{group}{index}'
            maximum = int(item[2])
            text = item[3]
            levels = {0, maximum, *(int(value) for value in re.findall(r'(\d+) (?:for|if) ', text))}
            if 'Partial credit 1–4' in text:
                levels.update(range(1, 5))
            criteria.append({'id': identifier, 'weight': maximum, 'text': text, 'levels': sorted(levels)})
        gate = re.match(r'^  Gate ([A-D]) (.+)', line)
        if gate:
            gates[gate[1]] = line.strip()
    if len(criteria) != 18 or sum(item['weight'] for item in criteria) != 100 or set(gates) != set('ABCD'):
        raise ValueError('Protected rubric structure does not match the supplied expert revision')
    return criteria, gates


def score_total(scores, criteria, gates):
    raw = sum(item['weight'] * scores[item['id']] for item in criteria)
    return raw, min(raw, 60) if not all(gates.values()) else raw


def gate_a(scores):
    return all(scores[f'A{number}'] == 1 for number in range(2, 7))
