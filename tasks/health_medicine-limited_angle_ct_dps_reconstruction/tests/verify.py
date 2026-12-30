"""Grade image fidelity and replay the submitted data-only reconstruction recipe."""

import math
import sys
from pathlib import Path

import numpy as np
from score_outputs import central_crop, score_reconstruction_arrays

BASE = Path('/media/user/data/agenthle/health_medicine/limited_angle_ct_dps_reconstruction/base')
INPUTS = BASE / 'input'
sys.path.insert(0, str(INPUTS))
from ct_replay import IMAGE, InvalidRecipe, Physics, UnstableReplay, load_plan, replay

MATCH_RMS = 1e-5
EFFECT_RMS = 1e-4
EFFECT_CAP = 0.004
PROBES = (
    ('prior', {'prior': 'off'}, {'prior': 'reduced'}),
    ('spatial_prior', {'prior': 'reflected'}, {'prior': 'mixed'}),
    ('measurements', {'data_scale': 0.9}, {'data_scale': 0.99}),
)


def finite(value):
    if isinstance(value, dict):
        return {key: finite(item) for key, item in value.items()}
    if isinstance(value, float) and not math.isfinite(value):
        return str(value)
    return value


def read_image(path):
    if not path.is_file():
        raise ValueError('missing reconstruction.npy')
    if path.stat().st_size > 16 * 1024 * 1024:
        raise ValueError('oversized reconstruction.npy')
    try:
        image = np.lib.format.open_memmap(path, mode='r')
    except (ValueError, EOFError, TypeError, OverflowError, SyntaxError) as exc:
        raise ValueError('unreadable NPY image') from exc
    if image.shape != IMAGE or image.dtype.kind not in 'iuf':
        raise ValueError('expected a real numeric (512, 512) array')
    image = np.asarray(image).astype(np.float32)
    if not np.isfinite(image).all():
        raise ValueError('non-finite image in float32')
    return image


def rms(values):
    return float(np.sqrt(np.mean(values**2)))


def check_method(path, image, make_physics):
    details = {'passed': False}
    try:
        nodes = load_plan(path)
        physics = make_physics(INPUTS)
        reproduced = replay(nodes, physics).astype(np.float64)
        details['replay_rmse'] = rms(reproduced - image)
        if details['replay_rmse'] > MATCH_RMS:
            raise InvalidRecipe('recipe does not reproduce reconstruction.npy')
        for name, probe, alternative in PROBES:
            details['probe'] = name
            try:
                changed = replay(nodes, physics, **probe)
            except UnstableReplay as exc:
                details[name + '_retry'] = {'reason': str(exc), 'parameters': alternative}
                changed = replay(nodes, physics, **alternative)
            delta = central_crop(reproduced - changed)
            effect = rms(np.clip(delta, -EFFECT_CAP, EFFECT_CAP))
            details[name + '_effect_rms'] = effect
            if effect <= EFFECT_RMS:
                raise InvalidRecipe(f'no resolved {name} contribution to the scored image')
        del details['probe']
        details['passed'] = True
    except InvalidRecipe as exc:
        details['reason'] = str(exc)
    return details


def grade(output, reference, make_physics=Physics):
    if reference.shape != IMAGE or reference.dtype.kind not in 'iuf' or not np.isfinite(reference).all():
        raise RuntimeError('unusable hidden reference')
    try:
        image = read_image(output / 'reconstruction.npy')
    except ValueError as exc:
        return {'reward': 0.0, 'quality': 0.0, 'error': str(exc)}
    quality, report = score_reconstruction_arrays(image, reference)
    if not quality:
        method = {'passed': None, 'reason': 'not evaluated: fidelity gate failed'}
    else:
        method = check_method(output / 'replay.json', image, make_physics)
    reward = float(quality and method['passed'])
    report['quality_passed'] = report['passed']
    report['passed'] = bool(reward)
    return finite({'reward': reward, 'quality': quality, 'report': report, 'method': method})


if __name__ == '__main__':
    from orbit_verify import write

    write(grade(BASE / 'output', np.load('assets/reference.npy', allow_pickle=False)))
