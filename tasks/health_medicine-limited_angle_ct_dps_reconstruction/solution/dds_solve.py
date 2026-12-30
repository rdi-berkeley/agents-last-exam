"""Express the imported DDS oracle as a replayable graph of array operations."""

import json
import sys
from pathlib import Path

import numpy as np


def build(plan, photons):
    steps, iterations, eta, seed, scale = 100, 5, 0.85, 0, 0.04
    measurements = plan('sino')
    weights = plan('exp', -measurements)
    smoothed = plan('box', plan('f64', measurements), 5, 1)
    air = plan('lt', smoothed, 4 / np.sqrt(photons) / np.sqrt(5))
    inside = plan('lt', plan('back', air), 0.04)
    covered = plan('gt', plan('back', plan('rays', 1)), 1)
    mask = plan('f64', inside * covered)
    rhs = mask * plan('back', weights * measurements)

    def normal(image):
        return mask * plan('back', weights * plan('project', mask * image))

    diagonal = normal(mask)
    inverse = plan('where', plan('gt', diagonal, 0), 1 / plan('max', diagonal, 1e-12), 0)

    def pcg(image):
        image = mask * image
        residual = rhs - normal(image)
        direction = inverse * residual
        dot = plan('sum', residual * direction)
        for _ in range(iterations):
            mapped = normal(direction)
            step = dot / plan('max', plan('sum', direction * mapped), 1e-300)
            image = image + step * direction
            residual = residual - step * mapped
            preconditioned = inverse * residual
            next_dot = plan('sum', residual * preconditioned)
            direction = preconditioned + (next_dot / plan('max', dot, 1e-300)) * direction
            dot = next_dot
        return image

    times = np.linspace(999, 0, steps).round().astype(int)
    state = plan('noise', seed)
    for index, timestep in enumerate(times):
        alpha = plan('abar', timestep)
        prediction = plan('eps', state, timestep)
        clean = (state - plan('sqrt', 1 - alpha) * prediction) / plan('sqrt', alpha)
        clean = plan('min', plan('max', clean, 0), 1)
        clean = pcg(clean * scale) / scale
        if index + 1 < len(times):
            previous = plan('abar', times[index + 1])
            sigma = eta * plan('sqrt', (1 - previous) / (1 - alpha) * (1 - alpha / previous))
            direction = plan('sqrt', plan('max', 1 - previous - sigma * sigma, 0))
            state = plan('sqrt', previous) * clean + direction * prediction + sigma * plan('noise', seed)
    return plan('max', clean * scale * mask, 0)


if __name__ == '__main__':
    base = Path(sys.argv[1])
    sys.path.insert(0, str(base / 'input'))
    from ct_replay import Plan, render

    geometry = json.loads((base / 'input/geometry.json').read_text())
    plan = Plan()
    plan.save(base / 'output/replay.json', build(plan, geometry['per_scenario']['limited_angle']['i0']))
    render(base)
