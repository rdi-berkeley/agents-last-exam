import json
from pathlib import Path

from ale_verify import CheckResult, Verification
from domain import References, WEIGHTS, evaluate


def main():
    references = References()
    result = evaluate(Path('/home/user/output'), Path('/home/user/input'), references)
    verification = Verification()
    for name, weight in WEIGHTS.items():
        verification.check(name, CheckResult(result['scores'][name],
                                             diagnostic=json.dumps(result['details'].get(name, 'Not satisfied'), sort_keys=True)),
                           weight=weight)
    verification.stat('expert_points', result['points'])
    verification.stat('expert_passed', float(result['passed']))
    verification.stat('v1_triggered', float('V1' in result['vetoes']))
    verification.stat('v2_triggered', float('V2' in result['vetoes']))
    for name, value in result['metrics'].items():
        verification.stat('mean_' + name, value)
    verification.aggregate('overall')
    verification.write()


if __name__ == '__main__':
    main()
