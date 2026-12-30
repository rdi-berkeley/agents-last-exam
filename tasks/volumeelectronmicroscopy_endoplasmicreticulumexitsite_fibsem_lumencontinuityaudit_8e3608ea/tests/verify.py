import json
import os
from pathlib import Path
import subprocess
import tempfile
import time

from ale_verify import CheckResult, Verification

from weights import WEIGHTS


def main():
    started = time.monotonic()
    with tempfile.TemporaryDirectory(prefix='vem-verify-') as temporary:
        report = Path(temporary) / 'result.json'
        environment = dict(os.environ, VEM_REPORT=str(report), VEM_TEMP=temporary)
        subprocess.run([
            'xvfb-run', '-a', '/opt/slicer/Slicer', '--no-splash', '--no-main-window',
            '--disable-settings', '--ignore-slicerrc', '--python-script',
            str(Path('inspect_native.py').resolve()),
        ], env=environment, timeout=1050, check=True)
        result = json.loads(report.read_text())
    record_result(result, time.monotonic() - started)


def record_result(result, elapsed_seconds):
    verification = Verification()
    for name, weight in WEIGHTS.items():
        detail = {'points': result['points'][name], 'maximum': weight}
        if name == 'lumen_overlap':
            detail['audit'] = result
        verification.check(name, CheckResult(
            result['points'][name] / weight,
            result['diagnostics'].get(name, result['status']),
            detail,
        ), weight=weight)
    verification.stat('elapsed_seconds', elapsed_seconds)
    verification.aggregate('overall')
    verification.write()


if __name__ == '__main__':
    main()
