"""ALE adapter for the supplied deterministic ultimate-v13 acceptance contract."""

import json
import math
from pathlib import Path
import sys
import time

from ale_verify import CheckResult, Verification

sys.path.insert(0, str(Path(__file__).resolve().parent / 'tools'))
from grade_catalogue import WEIGHTS, grade


def component_scores(result):
    if result.get('status') != 'SCORED' or len(result.get('items', {})) != 24:
        raise ValueError('Incomplete or failed catalogue evaluation')
    scores = {}
    for name in WEIGHTS:
        values = [result['details'][sku]['components'][name] for sku in result['items']]
        if any(isinstance(value, bool) or not isinstance(value, (int, float))
               or not math.isfinite(value) or not 0 <= value <= 1 for value in values):
            raise ValueError('Invalid component score: ' + name)
        scores[name] = sum(values) / len(values)
    return scores


def bounded_measurements(name, measurements):
    if name != 'wrap' or 'pieces' not in measurements:
        return measurements
    selected = measurements['pieces'][:8]
    return {**measurements, 'pieces': selected,
            'evidence_pieces_omitted': max(0, measurements.get('lines_beside', 0) - len(selected)),
            'evidence_selection': 'First eight adjacent lines; all lines contribute to the score.'}


def record_result(result, elapsed_seconds):
    scores = component_scores(result)
    verification = Verification()
    for name, weight in WEIGHTS.items():
        details = {
            sku: {
                'score': result['details'][sku]['components'][name],
                'measurements': bounded_measurements(name, result['details'][sku].get(name, {})),
                'layout': result['details'][sku].get('layout', {}),
                'placement': result['details'][sku].get('placement', {}),
                **({'copy_integrity': result['details'][sku].get('copy_integrity', {})}
                   if name == 'source_and_copy' else {}),
            }
            for sku in result['items']
        }
        verification.check(name, CheckResult(
            score=scores[name], diagnostic='Mean across the 24 prescribed SKUs.',
            raw_value={'per_sku': details, 'preconditions': result['details'].get('preconditions', {}),
                       'native_reopen': result['details'].get('native_reopen', {}),
                       **({'page_layout': result['details'].get('page_layout', {})}
                          if name in ('colour', 'source_and_copy') else {})}
        ), weight=weight)
    verification.stat('elapsed_seconds', elapsed_seconds)
    verification.aggregate('overall')
    verification.write()
    return scores


def main():
    started = time.monotonic()
    stage = Path(__file__).resolve().parent
    stage.chmod(0o700)
    report = stage / 'catalogue-score.json'
    result = grade(Path('/home/user/workspace/output'), stage / 'assets/package', report)
    scores = record_result(result, time.monotonic() - started)
    print(json.dumps({'components': scores, 'overall': sum(scores[name] * WEIGHTS[name] for name in WEIGHTS)}))


if __name__ == '__main__':
    main()
