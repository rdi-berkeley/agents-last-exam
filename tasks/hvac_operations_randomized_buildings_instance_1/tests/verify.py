import concurrent.futures
import json
import os
import subprocess
import time
from pathlib import Path

from ale_verify import CheckResult, Verification
from checks import BUILDINGS, InvalidSubmission, evaluate, load_json, load_lines, prepare_submission


ROOT = Path('/home/user/submission')


def replay_building(building):
    output = Path('replays') / building
    output.mkdir(parents=True, exist_ok=True)
    environment = dict(os.environ)
    for key in ('OMP_NUM_THREADS', 'OPENBLAS_NUM_THREADS', 'MKL_NUM_THREADS',
                'TF_NUM_INTRAOP_THREADS', 'TF_NUM_INTEROP_THREADS'):
        environment[key] = '1'
    with (output / 'process.log').open('w') as log:
        subprocess.run(
            ['/opt/hvac-env/bin/python', 'replay.py',
             '--config', str(Path('assets/configs') / f'{building}.gin'),
             '--actions', str(ROOT / building / 'episode.jsonl'),
             '--output', str(output)],
            check=True, timeout=18000, stdout=log, stderr=subprocess.STDOUT,
            env=environment,
        )
    return {
        'results': load_json(output / 'results.json'),
        'records': load_lines(output / 'episode.jsonl', 289),
    }


def verify_submission(root, assets, output, replay, verification):
    started = time.monotonic()
    try:
        candidates = prepare_submission(root)
    except InvalidSubmission as error:
        report = {
            'integrity_passed': False, 'gates_passed': False, 'error': str(error),
            'rewards': dict.fromkeys(BUILDINGS, 0.0), 'leaderboard_score': 0.0,
        }
    else:
        baselines = {building: load_json(assets / 'baselines' / building / 'results.json')
                     for building in BUILDINGS}
        references = {building: load_json(assets / 'references' / building / 'results.json')
                      for building in BUILDINGS}
        with concurrent.futures.ThreadPoolExecutor(max_workers=5) as executor:
            replays = dict(zip(BUILDINGS, executor.map(replay, BUILDINGS)))
        report = evaluate(candidates, replays, baselines, references)
    report['wall_seconds'] = time.monotonic() - started
    (output / 'grade.json').write_text(json.dumps(report, indent=2, allow_nan=False))
    for building in BUILDINGS:
        diagnostic = report.get('error') or json.dumps(report['buildings'][building], allow_nan=False)
        verification.check(building, CheckResult(report['rewards'][building], diagnostic), weight=1.0)
    verification.stat('original_leaderboard_score', report['leaderboard_score'])
    verification.stat('portfolio_integrity_passed', report['integrity_passed'])
    verification.stat('portfolio_gates_passed', report['gates_passed'])
    verification.stat('verify_wall_seconds', report['wall_seconds'])
    verification.aggregate('overall', inputs=list(BUILDINGS))
    verification.write()


def main():
    verify_submission(ROOT, Path('assets'), Path('.'), replay_building, Verification())


if __name__ == '__main__':
    main()
