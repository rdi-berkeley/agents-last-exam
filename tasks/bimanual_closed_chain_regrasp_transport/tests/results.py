import importlib.util
import math
from pathlib import Path


def load_scoring():
    path = Path(__file__).parent / 'assets/reference/grader_code/bimanual_task/evaluator/scoring.py'
    spec = importlib.util.spec_from_file_location('supplied_scoring', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def evaluate_report(report, suite):
    expected = {layout['id']: len(layout['rollouts']) for layout in suite['layouts']}
    layouts = report['layouts']
    if len(layouts) != len(expected) or {layout['id'] for layout in layouts} != set(expected):
        raise RuntimeError('Evaluator returned an incomplete or duplicate layout schedule')
    for layout in layouts:
        messages = (layout.get('plan_check') or {}).get('messages', [])
        if any(message.startswith('plan check error:') for message in messages):
            raise RuntimeError('Independent plan checker raised an unexpected exception')
        if len(layout['rollouts']) != expected[layout['id']]:
            raise RuntimeError('Evaluator omitted scheduled rollouts')
        if layout['expected_rollouts'] != expected[layout['id']]:
            raise RuntimeError('Evaluator changed the rollout schedule')
        for result in [layout['planning'], *layout['rollouts']]:
            if result.get('deadline_capped') or (result.get('violation') or {}).get('type') == 'evaluation_deadline':
                raise RuntimeError('Evaluator exhausted its own deadline')
    scoring = load_scoring()
    score = scoring.score_suite(layouts)
    certification = score['components']['certification'] / scoring.W_SOLVED
    partial = score['components']['partial'] / scoring.W_PARTIAL
    if not all(math.isfinite(value) and 0 <= value <= 1 for value in (certification, partial)):
        raise RuntimeError('Evaluator returned invalid rewards')
    return certification, partial, score
