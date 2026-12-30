import json
import os
import subprocess
import tempfile
from pathlib import Path

from ale_verify import CheckResult, Verification


def main():
    environment = dict(os.environ, QT_QPA_PLATFORM='offscreen', OPENBLAS_NUM_THREADS='1', OMP_NUM_THREADS='1')
    with tempfile.TemporaryDirectory(prefix='inventory-verification-') as temporary:
        output = Path(temporary) / 'result.json'
        subprocess.run(['/usr/bin/python3', 'evaluate.py', '--output', str(output)],
                       env=environment, check=True, timeout=500)
        result = json.loads(output.read_text())
    verification = Verification()
    for name, weight in result['weights'].items():
        verification.check(name, CheckResult(result['scores'][name], name, result['details']), weight=weight)
    verification.stat('inspection_seconds', result['elapsed_seconds'])
    verification.aggregate('overall')
    verification.write()


if __name__ == '__main__':
    main()
