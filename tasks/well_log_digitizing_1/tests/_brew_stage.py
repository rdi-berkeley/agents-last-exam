"""Restore relocated material paths and adapt only the result-file interface."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile


def main():
    root = Path(__file__).resolve().parent
    config = json.loads((root / '_brew_stage.json').read_text())
    for link, target in config['links'].items():
        path, asset = root / link, root / target
        if not asset.is_file():
            raise FileNotFoundError(asset)
        if path.is_symlink():
            if path.resolve() != asset.resolve():
                raise RuntimeError('unexpected existing material link')
        elif path.exists():
            raise FileExistsError(path)
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.symlink_to(os.path.relpath(asset, path.parent))
    with tempfile.TemporaryDirectory(prefix='brew-stage-') as temp:
        tmp = Path(temp)
        params = json.dumps(config.get('params', {}))
        (tmp / 'params.json').write_text(params)
        (tmp / 'instruction.md').write_text(config['instruction'])
        env = dict(os.environ)
        env.update(ALE_STAGE_DIR=str(root), ALE_HOME='/home/user',
                   ALE_PARAMS_JSON=str(tmp / 'params.json'),
                   ALE_TASK_PARAMETERS_PATH=str(tmp / 'params.json'),
                   ALE_TASK_INSTRUCTION_PATH=str(tmp / 'instruction.md'),
                   ALE_VERDICT_PATH=str(tmp / 'rewards.json'),
                   ALE_VERIFICATION_PATH=str(tmp / 'verification.json'))
        env['PYTHONPATH'] = str(root / '_brew_runtime') + os.pathsep + env.get('PYTHONPATH', '')
        if env.get('ORBIT_TRAJECTORY_PATH'):
            env['ALE_TRAJECTORY_PATH'] = env['ORBIT_TRAJECTORY_PATH']
        command = ['bash', 'run.sh']
        if config['stage'] == 'environment/setup':
            command = ['timeout', '--signal=TERM', str(config['setup_timeout']) + 's', *command]
        result = subprocess.run(command, cwd=root, env=env)
        if result.returncode:
            raise SystemExit(result.returncode)
        if config['stage'] == 'tests':
            from orbit_verify import write
            rewards = json.loads((tmp / 'rewards.json').read_text())
            if 'overall' not in rewards.get('rewards', {}):
                raise ValueError('Legacy verifier did not produce its explicit overall reward')
            record = json.loads((tmp / 'verification.json').read_text())
            if record.get('status') != 'completed':
                raise ValueError('Legacy verifier is not completed')
            write({'reward': rewards['rewards']['overall'], 'legacy_rewards': rewards['rewards'],
                   'legacy_metrics': rewards.get('metrics', {}), 'legacy_verification': record})


if __name__ == '__main__':
    main()
