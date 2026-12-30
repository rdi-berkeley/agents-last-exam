from pathlib import Path

from ale_verify import CheckResult, Verification

from scoring import evaluate_file


def verify_submission(prediction_path: Path, reference_dir: Path):
    result = evaluate_file(prediction_path, reference_dir)
    verification = Verification()
    verification.check(
        'classification_gain',
        CheckResult(result['score'], result['diagnostic'], result),
    )
    for metric in ('accuracy', 'macro_f1', 'gain_accuracy', 'gain_macro_f1', 'n_masks'):
        if metric in result:
            verification.stat(metric, result[metric])
    for name, value in result.get('per_class_f1', {}).items():
        verification.stat(f'f1_{name}', value)
    verification.aggregate('overall', inputs=['classification_gain'])
    verification.write()


def main():
    verify_submission(Path('/home/user/output/predictions.npz'), Path('assets'))


if __name__ == '__main__':
    main()
