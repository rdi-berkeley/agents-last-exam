from pathlib import Path

from ale_verify import CheckResult, Verification

from scoring import AGGREGATE_WEIGHTS, DELIVERY_WEIGHT, Reference, WEIGHTS, evaluate


def record_result(result):
    verification = Verification()
    for name, weight in WEIGHTS.items():
        verification.check(name, CheckResult(result['scores'][name], 'Expert atomic criterion ' + name, result['details'][name]), weight=weight)
    verification.check('delivery_contract', CheckResult(result['delivery_contract'], 'Public field/geometry delivery requirements', result['delivery_errors']), weight=DELIVERY_WEIGHT)
    verification.stat('passed', float(result['passed']))
    for name, satisfied in result['completion_checks'].items():
        verification.stat('completion_' + name, float(satisfied))
    verification.stat('incomplete_requirements', sum(not satisfied for satisfied in result['completion_checks'].values()))
    verification.stat('input_integrity_ok', float(all(result['input_integrity'].values())))
    verification.stat('veto_count', len(result['vetoes']))
    verification.stat('mean_encroachment_iou', result['mean_encroachment_iou'])
    verification.stat('mean_centroid_offset_m', result['mean_centroid_offset_m'])
    verification.stat('expert_total', result['expert_total'])
    verification.aggregate('overall', inputs=list(AGGREGATE_WEIGHTS))
    verification.write()


def main():
    reference = Reference(Path('assets'))
    result = evaluate(Path('/home/user/output'), Path('/home/user/input'), reference)
    record_result(result)


if __name__ == '__main__':
    main()
