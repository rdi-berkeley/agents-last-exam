import json
import os
from pathlib import Path
import subprocess
import tempfile
import time

from ale_verify import CheckResult, Verification

from scoring import evaluate


def qgis_probe(path):
    environment = dict(os.environ)
    environment['QT_QPA_PLATFORM'] = 'offscreen'
    with tempfile.TemporaryDirectory(prefix='qgis-runtime-') as runtime:
        environment['XDG_RUNTIME_DIR'] = runtime
        process = subprocess.run(['/usr/bin/python3', str(Path(__file__).with_name('qgis_probe.py')), str(path)],
                                 env=environment, check=True, capture_output=True, text=True, timeout=180)
    return json.loads(process.stdout)


def verify_outputs(output_directory, reference_directory, inspection_path, native_probe):
    started = time.monotonic()
    result = evaluate(output_directory, reference_directory, native_probe)
    elapsed = time.monotonic() - started
    Path(inspection_path).write_text(json.dumps(result, indent=2, allow_nan=False) + '\n')
    verification = Verification()
    for name, weight in [('object_inventory', 90), ('native_reopen', 5), ('csv_consistency', 5)]:
        if name == 'object_inventory':
            details = {key: result[key] for key in ('matched', 'delivered', 'reference_count')}
        elif name == 'native_reopen':
            details = result.get('native_conditions', {'candidate_error': result.get('reason')})
        else:
            details = result.get('summary', {'candidate_error': result.get('reason')})
        verification.check(name, CheckResult(result['scores'][name], diagnostic=json.dumps(details), raw_value=details), weight=weight)
    verification.aggregate('overall')
    total_points = round(90 * result['scores']['object_inventory'] + 5 * result['scores']['native_reopen'] + 5 * result['scores']['csv_consistency'], 2)
    verification.stat('expert_total_points', total_points)
    verification.stat('elapsed_seconds', elapsed)
    verification.stat('subfloor_diagnostic', result.get('subfloor_diagnostic', 0))
    verification.write()
    return result


def main():
    verify_outputs('/results', Path(__file__).parent / 'assets/original', 'inspection.json', qgis_probe)


if __name__ == '__main__':
    main()
