from pathlib import Path

from ale_verify import CheckResult, Verification
from audit import WEIGHTS, evaluate


def record_result(result):
    verification = Verification()
    for name, weight in WEIGHTS.items():
        verification.check(name, CheckResult(result['scores'][name], raw_value={
            'finding': result['details'].get(name), 'vetoes': result['vetoes'],
        }), weight=weight)
    verification.check('delivery_contract', CheckResult(result['delivery_contract'], raw_value=result['delivery_details']))
    verification.stat('veto_count', len(result['vetoes']))
    verification.stat('expert_passed', float(result['passed']))
    for name in ('encroachment_overlap_m2', 'mean_iou', 'mean_centroid_m', 'spatial_accuracy_met'):
        if name in result['metrics']:
            verification.stat(name, result['metrics'][name])
    verification.aggregate('overall', inputs=[*WEIGHTS, 'delivery_contract'])
    verification.write()


def main():
    record_result(evaluate(Path('/home/user/output'), Path('/home/user/input'), Path('assets')))


if __name__ == '__main__':
    main()
