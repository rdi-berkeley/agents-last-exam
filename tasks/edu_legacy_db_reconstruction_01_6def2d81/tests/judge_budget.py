import io
import json
from hashlib import sha256
from pathlib import Path
import re

from evidence import encoded, shared_evidence
from evidence_selection import compact_value, expand_evidence, select_records


MAX_REQUEST_BYTES = 1000000
REQUEST_TARGET = 900000
PROTOCOL_RESERVE = 65536


def escaped_size(value):
    return len(json.dumps(str(value), ensure_ascii=True).encode('utf-8'))


def request_bound(name, prompt, rubric, files, reference=None):
    size = PROTOCOL_RESERVE + escaped_size(name) + escaped_size(prompt) + escaped_size(encoded(rubric))
    if reference is not None:
        size += escaped_size(reference)
    for source in files:
        path = Path(source)
        data = path.read_bytes()
        try:
            text = data.decode('utf-8')
        except UnicodeDecodeError:
            size += 4 * ((len(data) + 2) // 3)
        else:
            size += escaped_size(text)
        size += 1024 + 2 * escaped_size(str(path.resolve()))
    return size


def prepare_request(name, prompt, rubric, files, work, reference=None):
    work = Path(work)
    work.mkdir(parents=True, exist_ok=True)
    slug = re.sub(r'[^a-zA-Z0-9_-]', '_', name)
    original = [Path(path) for path in files]
    paths = list(original)
    before = request_bound(name, prompt, rubric, paths, reference)
    reductions = []
    originals = []
    for path in original:
        data = path.read_bytes()
        try:
            text = data.decode('utf-8')
        except UnicodeDecodeError:
            value = data
        else:
            try:
                value = expand_evidence(json.loads(text))
            except json.JSONDecodeError:
                value = text
        originals.append((path, data, value))
    for level in range(8):
        if request_bound(name, prompt, rubric, paths, reference) < REQUEST_TARGET:
            break
        paths = []
        reductions = []
        for number, (source, data, value) in enumerate(originals):
            selected = work / f'bounded_{slug}_{number}.json'
            if isinstance(value, bytes):
                from PIL import Image
                selected = selected.with_suffix('.jpg')
                with Image.open(io.BytesIO(value)) as image:
                    rendered = image.convert('RGB')
                    edge = max(160, 1400 // (level + 1))
                    rendered.thumbnail((edge, edge))
                    rendered.save(selected, format='JPEG', quality=max(35, 78 - 6 * level), optimize=True)
                policy = 'Same selected visual, downsampled for the joint request budget; source dimensions and hash remain recorded.'
            else:
                count = max(1, 48 // (2 ** level))
                limit = max(120, 5000 // (2 ** level))
                summary = compact_value(value, name, count, limit)
                selected.write_text(encoded(shared_evidence({'source': str(source), 'source_sha256': sha256(data).hexdigest(),
                    'bounded_evidence': summary, 'selection_policy': 'All scalar counts/statuses remain unless explicitly marked; '
                    'long arrays/text use deterministic condition-relevant/hash-diverse samples with omission metadata. '
                    'Sample omissions are not absent deliverables or failed conditions.'})), encoding='utf-8')
                policy = f'Deterministic structural projection: at most {count} rows per long array and {limit} characters per long text block.'
            paths.append(selected)
            reductions.append({'source': str(source), 'sha256': sha256(data).hexdigest(), 'source_bytes': len(data),
                               'selected': str(selected), 'selected_bytes': selected.stat().st_size, 'policy': policy})
    if request_bound(name, prompt, rubric, paths, reference) >= REQUEST_TARGET:
        available = REQUEST_TARGET - request_bound(name, prompt, rubric, [], reference) - 30000
        per_file = max(1000, available // max(1, len(originals)) - 3000)
        for number, (source, data, value) in enumerate(originals):
            if isinstance(value, bytes):
                continue
            leaves = []

            def collect(node, location=''):
                if isinstance(node, dict):
                    for key, child in node.items():
                        collect(child, location + '/' + str(key))
                elif isinstance(node, list):
                    for position, child in enumerate(node):
                        collect(child, location + '/' + str(position))
                else:
                    leaves.append({'location': location, 'value': node})

            collect(value)
            selection = select_records(leaves, name, per_file, 32)
            paths[number].write_text(encoded({'source': str(source), 'sha256': sha256(data).hexdigest(),
                'budget_fallback': 'Bounded scalar evidence with JSON locations; counts exact; omissions are not failures.',
                **selection}), encoding='utf-8')
            reductions[number].update(selected_bytes=paths[number].stat().st_size,
                                      policy='Budget-allocated scalar selection with original JSON paths and exact omitted counts.')
    audit = work / f'judge_budget_{slug}.json'
    details = {'limit_bytes': MAX_REQUEST_BYTES, 'before_upper_bound': before, 'protocol_and_retry_reserve': PROTOCOL_RESERVE,
               'policy': 'Serialized ASCII-escaped text plus media base64, paths, rubric and protocol/schema-repair reserve. '
                         'No whole-document parts are attached. Size reductions are evidence selection, never scores.',
               'reductions': reductions}
    audit.write_text(encoded(details), encoding='utf-8')
    paths.append(audit)
    final_size = request_bound(name, prompt, rubric, paths, reference)
    details['checked_request_upper_bound'] = final_size + 128
    audit.write_text(encoded(details), encoding='utf-8')
    final_size = request_bound(name, prompt, rubric, paths, reference)
    if final_size >= MAX_REQUEST_BYTES:
        raise RuntimeError('Author request-budget invariant failed before any Judge call: ' + str(final_size))
    return [str(path) for path in paths]


def bounded_judge(verification, name, *, prompt, rubric, files, work, reference=None, weight=1.0):
    selected = prepare_request(name, prompt, rubric, files, work, reference)
    assert request_bound(name, prompt, rubric, selected, reference) < MAX_REQUEST_BYTES
    return verification.judge('llm', name, prompt=prompt, rubric=rubric, files=selected, reference=reference, weight=weight)
