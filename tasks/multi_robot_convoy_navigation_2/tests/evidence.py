import hashlib
import json
import math
from pathlib import Path


def excerpt(path, budget):
    size = path.stat().st_size
    with path.open('rb') as stream:
        if size <= budget:
            return stream.read().decode('utf-8', errors='replace'), 0
        width = budget // 3
        parts = []
        for offset in (0, (size - width) // 2, size - width):
            stream.seek(offset)
            parts.append(f'\n[byte offset {offset}]\n' + stream.read(width).decode('utf-8', errors='replace'))
    return '\n'.join(parts), size - width * 3


def make_report_evidence(output, report, destination, pristine):
    output = Path(output)
    index = json.loads((output / 'submission.json').read_text())
    report_path = (output / index['report']).resolve()
    if output.resolve() not in report_path.parents or not report_path.is_file():
        raise ValueError('Report evidence path is not inside output')
    text, omitted = excerpt(report_path, 36000)
    evidence = {
        'report': text,
        'report_omitted_bytes': omitted,
        'development_checks': [item for item in report['checks'] if item['stage'] == 2],
        'source_checks': [item for item in report['checks'] if item['stage'] == 1],
        'changed_source': [],
    }
    changed = []
    for package in ('mbot', 'mbot_follower'):
        for path in sorted((output / 'source/src' / package).rglob('*')):
            if not path.is_file() or path.is_symlink() or '__pycache__' in path.parts:
                continue
            relative = path.relative_to(output / 'source')
            original = Path(pristine) / relative
            if original.is_file() and path.stat().st_size == original.stat().st_size and path.stat().st_size <= 262144 and hashlib.sha256(path.read_bytes()).digest() == hashlib.sha256(original.read_bytes()).digest():
                continue
            changed.append((relative, path, original))
    evidence['changed_file_count'] = len(changed)
    selected = changed if len(changed) <= 12 else [changed[index * (len(changed) - 1) // 11] for index in range(12)]
    for relative, path, original in selected:
        new_text, new_omitted = excerpt(path, 4500)
        old_text, old_omitted = excerpt(original, 1500) if original.is_file() else ('New file', 0)
        evidence['changed_source'].append({
            'path': str(relative), 'submitted': new_text, 'original': old_text,
            'omitted_bytes': new_omitted + old_omitted,
        })
    for mission in ('dev_1', 'dev_2'):
        result_path = output / 'runs' / mission / 'result.json'
        if result_path.is_file():
            evidence[f'{mission}_result_excerpt'], evidence[f'{mission}_omitted_bytes'] = excerpt(result_path, 12000)
    Path(destination).write_text(json.dumps(evidence, ensure_ascii=False, indent=2))
    return str(Path(destination).resolve())


def stage_scores(checks, gates, all_pass_share=0.8):
    if not math.isfinite(all_pass_share) or not 0.0 <= all_pass_share <= 1.0:
        raise ValueError('invalid all-pass share')
    for item in checks:
        if (item['stage'] not in (1, 2, 3) or not math.isfinite(item['pass'])
                or not 0.0 <= item['pass'] <= 1.0 or not math.isfinite(item['weight']) or item['weight'] < 0):
            raise ValueError(f'invalid scorer input: {item["id"]}')
    scores = {}
    for stage in (1, 2, 3):
        items = [item for item in checks if item['stage'] == stage]
        weight = sum(item['weight'] for item in items)
        fraction = sum(item['weight'] * item['pass'] for item in items) / weight if weight else 0.0
        share = all_pass_share if stage == 3 else 0.0
        complete = bool(items) and all(item['pass'] == 1.0 for item in items)
        scores[stage] = 0.0 if gates.get(str(stage), gates.get(stage)) else (1 - share) * fraction + share * complete
    return scores
