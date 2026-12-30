import json
import math
from pathlib import Path
from time import monotonic

import score_pnid
from candidate import PAGE, load_candidate


REQUIRED_REFERENCES = (
    f'labels/{PAGE}.txt',
    'symbol_classes/symbol_classes.csv',
    f'lines/{PAGE}.json',
    f'text/{PAGE}.json',
    f'topology_verified/{PAGE}.json',
)
LAYER_CRITERIA = {
    'symbols': 'symbol_detection',
    'classification': 'symbol_classification',
    'lines': 'line_detection',
    'text': 'text_detection_ocr',
    'connections': 'connection',
}


def load_reference(directory):
    root = Path(directory)
    for relative in REQUIRED_REFERENCES:
        with (root / relative).open('rb') as handle:
            if not handle.read(1):
                raise ValueError(f'Empty evaluator reference: {relative}')
    reference = score_pnid.load_dataset(str(root), PAGE)
    if (reference['width'], reference['height']) != (3300, 2550):
        raise ValueError('Unexpected evaluator page dimensions')
    if any(reference[layer] is None for layer in ('lines', 'texts', 'links')):
        raise ValueError('Incomplete evaluator reference')
    if not reference['symbols'] or any(not symbol['cls'] for symbol in reference['symbols']):
        raise ValueError('Incomplete evaluator symbol reference')
    return reference


def evaluate(output, reference_root):
    started = monotonic()
    reference = load_reference(reference_root)
    prediction, errors = load_candidate(output, reference['width'], reference['height'])
    report = score_pnid.score_page(prediction, reference)
    for layer, reason in errors.items():
        criterion = LAYER_CRITERIA[layer]
        report['scores'][criterion] = 0.0
        report['stages'][criterion]['score'] = 0.0
        report['stages'][criterion]['invalid_candidate'] = reason
    report['scores']['overall'] = math.prod(report['scores'][name] for name in score_pnid.STAGES)
    report['candidate_errors'] = errors
    report['duration_seconds'] = monotonic() - started
    return report


def record(report, verification):
    from ale_verify import CheckResult

    for name in score_pnid.STAGES:
        verification.check(name, CheckResult(
            score=report['scores'][name],
            diagnostic=json.dumps(report['stages'][name], ensure_ascii=False),
            raw_value=report['stages'][name],
        ))
    verification.check('digital_twin', CheckResult(
        score=report['scores']['overall'],
        diagnostic='Product of the five independent stage scores, as required by the expert rubric.',
        raw_value={name: report['scores'][name] for name in score_pnid.STAGES},
    ))
    verification.stat('verify_seconds', report['duration_seconds'])
    verification.stat('invalid_candidate_layers', len(report['candidate_errors']))
    verification.aggregate('overall', inputs=['digital_twin'])
    verification.write()


def main():
    from ale_verify import Verification

    report = evaluate('/home/user/output', 'assets/reference')
    Path('score-report.json').write_text(json.dumps(report, indent=2, ensure_ascii=False) + '\n')
    record(report, Verification())


if __name__ == '__main__':
    main()
