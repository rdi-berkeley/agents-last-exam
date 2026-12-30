from pathlib import Path

from ale_verify import CheckResult, Verification

from scoring import evaluate, read_reference


def record_result(verification, result):
    verification.check(
        'exact_class_accuracy',
        CheckResult(result['accuracy'], 'Exact WS24 agreement across all 100 expected IDs', {
            'cases': result['cases'],
            'per_class': result['per_class'],
            'confusion': result['confusion'],
        }),
    )
    verification.check(
        'submission_format',
        CheckResult(float(result['complete_valid_submission']), 'Complete CSV delivery compliance', {
            name: result[name] for name in (
                'row_count', 'errors', 'missing_or_invalid_ids', 'duplicate_ids',
                'long_rationale_ids', 'bad_shape_ids', 'unexpected_id_examples',
            )
        }),
    )
    verification.check(
        'delivery_adjusted_accuracy',
        CheckResult(result['delivery_adjusted_accuracy'],
                    'Correct, delivery-compliant predictions divided by max(100, submitted rows)', {
                        'compliant_correct_count': result['compliant_correct_count'],
                        'denominator': result['delivery_denominator'],
                        'cases': result['cases'],
                    }),
    )
    verification.stat('within_one_class_accuracy', result['within_one'])
    verification.aggregate('overall', inputs=['delivery_adjusted_accuracy'])
    verification.write()


def main():
    reference = read_reference(Path(__file__).parent / 'assets/reference_output/reference_answers.csv')
    result = evaluate('/home/user/output/predictions.csv', reference)
    record_result(Verification(), result)


if __name__ == '__main__':
    main()
