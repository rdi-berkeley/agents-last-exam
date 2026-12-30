import json
import os
import subprocess
import tempfile
import time
from pathlib import Path

import numpy as np
from ale_verify import CheckResult, Verification

from checks import WEIGHTS, evaluate, read_labels
from content import validate_native_report


def native_reviewer(stage):
    def review(output, safe_mrb, rows, audit):
        temporary = Path(tempfile.mkdtemp(prefix='native-', dir=stage))
        labels_file = temporary / 'labels.npy'
        np.save(labels_file, read_labels(output / 'final_labels.nii.gz'), allow_pickle=False)
        request = temporary / 'request.json'
        request.write_text(json.dumps({
            'output': str(output), 'safe_mrb': safe_mrb, 'rows': rows, 'audit': audit,
            'labels': str(labels_file), 'raw': str(stage / 'assets/em_crop.nrrd'),
        }))
        report = temporary / 'report.json'
        environment = dict(os.environ, VEM_NATIVE_REQUEST=str(request), VEM_NATIVE_REPORT=str(report),
                           TMPDIR=str(temporary), TEMP=str(temporary), TMP=str(temporary),
                           OPENBLAS_NUM_THREADS='1', OMP_NUM_THREADS='4', ITK_GLOBAL_DEFAULT_NUMBER_OF_THREADS='4')
        log = stage / 'native.log'

        def log_tail():
            with log.open('rb') as stream:
                stream.seek(max(0, log.stat().st_size - 12000))
                return stream.read().decode('utf-8', errors='replace')

        try:
            with log.open('wb') as stream:
                completed = subprocess.run([
                    'xvfb-run', '-a', '/opt/slicer/Slicer', '--no-splash', '--no-main-window',
                    '--disable-settings', '--ignore-slicerrc', '--python-script', str(stage / 'native.py'),
                ], env=environment, stdout=stream, stderr=subprocess.STDOUT, timeout=360)
        except subprocess.TimeoutExpired:
            print(log_tail(), flush=True)
            raise
        if completed.returncode or not report.is_file():
            print(log_tail(), flush=True)
            raise RuntimeError(f'Native reviewer did not complete: exit={completed.returncode}\n{log_tail()}')
        result = validate_native_report(json.loads(report.read_text()))
        (stage / 'native-evidence.json').write_text(json.dumps(result, indent=2) + '\n')
        return result

    return review


def main():
    stage = Path(__file__).resolve().parent
    start = time.monotonic()
    scores, metrics, details = evaluate(Path('/home/user/workspace/output'), stage / 'assets', native_reviewer(stage))
    details['elapsed_seconds'] = time.monotonic() - start
    (stage / 'check-details.json').write_text(json.dumps(details, indent=2, allow_nan=False) + '\n')
    verification = Verification()
    for name, weight in WEIGHTS.items():
        diagnostic = str(details.get(name, details.get('reason', details['status'])))
        raw_value = {'status': details['status'], 'artifact_sha256': details.get('artifact_sha256', {})} if name == 'mrb_scene' else None
        verification.check(name, CheckResult(scores[name], diagnostic[-1900:], raw_value), weight=weight)
    for name, value in metrics.items():
        verification.stat(name, value)
    verification.stat('elapsed_seconds', details['elapsed_seconds'])
    verification.aggregate('overall')
    verification.write()


if __name__ == '__main__':
    main()
