import json
import math
from pathlib import Path
import sys


CAPS = {'calibration': 1.75, 'interruption': 1.75, 'schedule': 2.0,
        'replanning': 2.0, 'separation': 2.25, 'capture': 1.5,
        'terminal_accounting': 1.25}
CASES = tuple(f'{profile}{group}{number}' for group in ('0', '1')
              for number in range(1, 5) for profile in ('X', 'Y'))


def load_expert(root):
    root = Path(root).resolve()
    sys.path[:0] = [str(root), str(root / 'expert'), str(root / 'input/runtime')]
    import score_replays
    from runner.fixtures import runner_fixture
    from source_witnesses import install
    from route_metrics import install as install_route_metrics
    from hold_capacity import install as install_hold_capacity

    install(score_replays)
    install_route_metrics(score_replays)
    install_hold_capacity(score_replays)

    if score_replays.CAPS != CAPS:
        raise RuntimeError('Expert scoring weights changed')
    jobs = list(score_replays.jobs())
    if {job[1].stem for job in jobs} != set(CASES):
        raise RuntimeError('The sixteen protected physical profiles are incomplete')
    for _, order, plant, site in jobs:
        json.loads(order.read_text())
        json.loads(site.read_text())
        runner_fixture(plant)
    return score_replays, jobs


def normalized_scores(episodes, originals=None):
    by_case = {episode['work_id']: episode for episode in episodes}
    if len(episodes) != 16 or set(by_case) != set(CASES):
        raise ValueError('All sixteen profiles must be scored exactly once')
    by_original = {item['work_id']: item for item in originals or []}
    if originals is not None and (len(originals)!=4 or set(by_original)!={'X01','X02','X03','X04'}):
        raise ValueError('All four original public runs must be assessed exactly once')
    pairs = []
    for group in ('0', '1'):
        for number in range(1, 5):
            names = [f'{profile}{group}{number}' for profile in ('X', 'Y')]
            points = {}
            for criterion, cap in CAPS.items():
                values = [by_case[name]['points'][criterion] for name in names]
                if names[0] in by_original:
                    values.append(by_original[names[0]]['points'][criterion])
                if not all(isinstance(value, (int, float)) and math.isfinite(value)
                           and 0 <= value <= cap for value in values):
                    raise ValueError(f'Invalid {criterion} score in {names}')
                points[criterion] = min(values)
            pairs.append({'episodes': names, 'points': points, 'score': sum(points.values()),
                          'original_run': names[0] if names[0] in by_original else None})
    rewards = {criterion: sum(pair['points'][criterion] for pair in pairs) / (8 * cap)
               for criterion, cap in CAPS.items()}
    return rewards, pairs


class InspectionFailure(RuntimeError):
    pass


class GuardedFile:
    def __init__(self, stream):
        self.stream = stream

    def __enter__(self):
        self.stream.__enter__()
        return self

    def __exit__(self, *args):
        try:
            return self.stream.__exit__(*args)
        except OSError as error:
            raise InspectionFailure('Evidence close failed') from error

    def __iter__(self):
        return self

    def __next__(self):
        try:
            return next(self.stream)
        except OSError as error:
            raise InspectionFailure('Evidence iteration failed') from error

    def __getattr__(self, name):
        attribute = getattr(self.stream, name)
        if not callable(attribute):
            return attribute

        def guarded(*args, **kwargs):
            try:
                return attribute(*args, **kwargs)
            except OSError as error:
                raise InspectionFailure(f'Evidence {name} failed') from error
        return guarded


def strict_open(original):
    def guarded(*args, **kwargs):
        try:
            return GuardedFile(original(*args, **kwargs))
        except (FileNotFoundError, IsADirectoryError, NotADirectoryError):
            raise
        except OSError as error:
            raise InspectionFailure(f'Evidence I/O failed: {args[0]}') from error
    return guarded
