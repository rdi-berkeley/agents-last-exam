import json
import subprocess
from pathlib import Path

from ale_verify import CheckResult, Verification

from results import evaluate_report


def main():
    stage = Path(__file__).resolve().parent
    report_path = stage / 'evaluation.json'
    subprocess.run(
        ['/opt/mujoco-3.15.0-pddlstream-2c7d6f5/venv/bin/python', str(stage / 'evaluate.py'),
         '--output', '/home/user/bimanual/output', '--report', str(report_path)],
        check=True, timeout=7000,
    )
    report = json.loads(report_path.read_text())
    if report.get('submission_errors'):
        certification, partial = 0.0, 0.0
        details = {'submission_errors': report['submission_errors']}
    else:
        suite = json.loads((stage / 'assets/reference/suite/suite.json').read_text())
        certification, partial, score = evaluate_report(report, suite)
        details = {
            'per_layout': score['per_layout'],
            'checks': [
                {'id': layout['id'], 'planning_status': layout['planning']['status'],
                 'planning_error': layout['planning'].get('error'),
                 'plan_check': layout['plan_check'],
                 'rollouts': [{key: result.get(key) for key in ('success', 'stage', 'stage_index', 'violation')}
                              for result in layout['rollouts']]}
                for layout in report['layouts']
            ],
        }
    verification = Verification()
    verification.check('certification', CheckResult(certification, 'All independent plans and physical rollouts pass', details), weight=0.97)
    verification.check('partial_progress', CheckResult(partial, 'Verified physical stages, plan validity and interface behavior', details), weight=0.03)
    verification.stat('evaluation_wall_seconds', report['wall_s'])
    verification.stat('rollouts_succeeded', sum(result.get('success') is True for layout in report.get('layouts', []) for result in layout['rollouts']))
    verification.aggregate('overall')
    verification.write()


if __name__ == '__main__':
    main()
