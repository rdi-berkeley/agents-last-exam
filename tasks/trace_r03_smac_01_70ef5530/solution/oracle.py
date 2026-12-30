import json
import os
from pathlib import Path
import shutil
import subprocess
import sys


def main():
    source = Path(__file__).resolve().parent / 'assets/project'
    destination = Path('/home/user/submission')
    shutil.copytree(source, destination, dirs_exist_ok=True)
    sys.path[:0] = [str(destination), '/opt/trace/input/runtime']
    from camera_apertures import fit_scanners
    from survey_fit import calibrate

    root = Path('/opt/trace/input')
    for index, case in enumerate(('X01', 'X02', 'X03', 'X04')):
        order = json.loads((root / 'orders' / f'{case}.json').read_text())
        plant = json.loads((root / 'plants' / f'{case}.json').read_text())
        epoch = plant['scanner_epoch2']
        current = {**order, 'vehicles': {
            actor: {**role, **epoch['vehicles'][actor]}
            for actor, role in order['vehicles'].items()
        }}
        calibration = {
            'calibration': calibrate(order, 0.8),
            'scanner_calibration': fit_scanners(order, 0.8),
            'redispatch_scanner_calibration': fit_scanners(current, 60.0),
        }
        practice = destination / f'practice_calibration_{case}.json'
        practice.write_text(json.dumps(calibration, indent=2, allow_nan=False) + '\n')
        environment = {**os.environ, 'ROS_DOMAIN_ID': str(40 + index),
                       'ROS_LOG_DIR': str(destination / 'logs' / case)}
        with (destination / f'{case}.log').open('w') as log:
            subprocess.run([
                sys.executable, str(root / 'runtime/paired_rig.py'),
                '--order', str(root / 'orders' / f'{case}.json'),
                '--params', str(destination / 'params.yaml'),
                '--policy', str(destination / 'policy.py'),
                '--practice-calibration', str(practice),
                '--out', str(destination / 'runs' / case),
            ], env=environment, cwd='/home/user', stdout=log,
                stderr=subprocess.STDOUT, check=True, timeout=1200)
        print(f'Created native practice evidence for {case}', flush=True)


if __name__ == '__main__':
    main()
