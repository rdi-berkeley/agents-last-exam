"""Bounded array recipes for replaying CT reconstructions without submitted code."""

import hashlib
import json
import math
import os
from collections import Counter
from pathlib import Path

import numpy as np
from scipy import ndimage

IMAGE = (512, 512)
RAYS = (720, 1024)
MAX_BYTES = 16 * 1024 * 1024
UNARY = {
    'abs': np.abs, 'neg': np.negative, 'sqrt': np.sqrt, 'exp': np.exp,
    'log': np.log, 'sum': lambda value: np.sum(value, dtype=np.float64),
    'f32': np.float32, 'f64': np.float64,
}
BINARY = {
    'add': np.add, 'sub': np.subtract, 'mul': np.multiply, 'div': np.divide,
    'min': np.minimum, 'max': np.maximum, 'lt': np.less, 'gt': np.greater,
}
ARITY = {
    **dict.fromkeys(UNARY, 1), **dict.fromkeys(BINARY, 2), 'where': 3,
    'sino': 0, 'image': 1, 'rays': 1, 'noise': 1, 'abar': 1, 'eps': 2, 'vjp': 3,
    'project': 1, 'back': 1, 'fbp': 1, 'box': 3, 'gaussian': 2, 'roll': 3,
}


class InvalidRecipe(ValueError):
    pass


class UnstableReplay(InvalidRecipe):
    pass


class Value:
    def __init__(self, plan, index):
        self.plan = plan
        self.index = str(index)

    def __add__(self, other):
        return self.plan('add', self, other)

    def __sub__(self, other):
        return self.plan('sub', self, other)

    def __mul__(self, other):
        return self.plan('mul', self, other)

    def __truediv__(self, other):
        return self.plan('div', self, other)

    def __neg__(self):
        return self.plan('neg', self)

    def __rsub__(self, other):
        return self.plan('sub', other, self)

    def __rtruediv__(self, other):
        return self.plan('div', other, self)

    __radd__ = __add__
    __rmul__ = __mul__


class Plan:
    def __init__(self):
        self.nodes = []

    def __call__(self, name, *args):
        self.nodes.append([name, *(arg.index if isinstance(arg, Value) else float(arg) for arg in args)])
        return Value(self, len(self.nodes) - 1)

    def save(self, path, result):
        nodes = self.nodes[:int(result.index) + 1]
        Path(path).write_text(json.dumps(nodes, allow_nan=False, separators=(',', ':')))


def load_plan(path):
    if not path.is_file():
        raise InvalidRecipe('missing replay.json')
    if path.stat().st_size > MAX_BYTES:
        raise InvalidRecipe('recipe exceeds 16 MiB')
    try:
        nodes = json.loads(path.read_bytes(), parse_int=float)
    except (ValueError, RecursionError) as exc:
        raise InvalidRecipe('invalid JSON') from exc
    if not isinstance(nodes, list) or not 1 <= len(nodes) <= 250000:
        raise InvalidRecipe('expected 1 to 250000 array operations')
    dependencies = {}
    for index, node in enumerate(nodes):
        if not isinstance(node, list) or not node or not isinstance(node[0], str):
            raise InvalidRecipe(f'invalid operation at {index}')
        name, *args = node
        if ARITY.get(name) != len(args):
            raise InvalidRecipe(f'unknown operation or wrong operand count at {index}')
        sources = set()
        for arg in args:
            if isinstance(arg, str) and arg in dependencies:
                sources.update(dependencies[arg])
            elif type(arg) is not float or not math.isfinite(arg):
                raise InvalidRecipe(f'expected a scalar or earlier node at {index}')
        if name == 'noise' and isinstance(args[0], str):
            raise InvalidRecipe('random seeds must be fixed literals')
        if name == 'sum':
            sources.clear()
        if name in ('eps', 'vjp'):
            sources.add('prior')
        if name == 'sino':
            sources.add('measurements')
        if name in ('back', 'fbp') and 'measurements' in sources:
            sources.add('conditioning')
        dependencies[str(index)] = sources
    if not {'prior', 'conditioning'} <= sources:
        raise InvalidRecipe('final node needs spatial paths from the prior and CT measurements')
    return nodes


def integer(value, lower, upper):
    if np.ndim(value) or not lower <= value <= upper or value != int(value):
        raise InvalidRecipe(f'expected an integer between {lower} and {upper}')
    return int(value)


def array(value, shape):
    if np.shape(value) != shape:
        raise InvalidRecipe(f'expected an array of shape {shape}')
    return np.ascontiguousarray(value, dtype=np.float32)


class Physics:
    def __init__(self, inputs):
        import torch
        from diffusers import DDPMScheduler, UNet2DModel
        from leapctype import tomographicModels

        for name, digest in (
            ('ddpm_CT.pth', 'a44cadcd32af2f0765e60d9b3fe67a1ceefa1f03c1e25c025fb2ef748da53aa6'),
            ('sinogram.npy', 'a0108a4ef204a8b76bbff19a47ca7956304964424337c078a6170382c921f43b'),
        ):
            with (inputs / name).open('rb') as stream:
                if hashlib.file_digest(stream, 'sha256').hexdigest() != digest:
                    raise RuntimeError(f'staged asset mismatch: {name}')
        os.sched_setaffinity(0, sorted(os.sched_getaffinity(0))[:16])
        torch.set_num_threads(16)
        self.model = UNet2DModel(
            sample_size=512, in_channels=1, out_channels=1, layers_per_block=1,
            block_out_channels=(16, 32, 64, 128, 256, 512, 512),
            down_block_types=('DownBlock2D',) * 7, up_block_types=('UpBlock2D',) * 7,
            norm_num_groups=1,
        )
        self.model.load_state_dict(torch.load(inputs / 'ddpm_CT.pth', map_location='cpu', weights_only=True))
        self.model.eval().requires_grad_(False)
        self.abar = DDPMScheduler(beta_start=1e-4, beta_end=2e-2, clip_sample=10.0,
                                  num_train_timesteps=1000).alphas_cumprod.numpy().astype(np.float64)
        self.sino = np.load(inputs / 'sinogram.npy', allow_pickle=False)
        self.ct = tomographicModels()
        angles = (-0.125 * np.arange(720)).astype(np.float32)
        self.ct.set_fanbeam(720, 1, 1024, 0.8, 1.0, 0.0, 511.5, angles, 800.0, 1200.0)
        self.ct.set_volume(512, 512, 1, 0.8, 0.8)

    def predict(self, state, timestep, vector=None):
        import torch

        tensor = torch.from_numpy(state)[None, None]
        if vector is None:
            with torch.inference_mode():
                result = self.model(tensor, timestep).sample
        else:
            tensor.requires_grad_(True)
            prediction = self.model(tensor, timestep).sample
            result, = torch.autograd.grad(prediction, tensor, torch.from_numpy(vector)[None, None])
        return result[0, 0].detach().numpy().astype(np.float64)

    def project(self, image):
        result = self.ct.allocate_projections()
        if self.ct.project(result, image[None]) is None:
            raise RuntimeError('LEAP projection failed')
        return result[:, 0, :]

    def back(self, rays, filtered):
        result = self.ct.allocate_volume()
        method = self.ct.FBP if filtered else self.ct.backproject
        if method(rays[:, None, :], result) is None:
            raise RuntimeError('LEAP backprojection failed')
        return result[0]


def apply(name, args, physics, generators, prior, data_scale):
    if name in UNARY or name in BINARY or name == 'where':
        function = UNARY.get(name) or BINARY.get(name) or np.where
        try:
            return function(*args)
        except (TypeError, ValueError) as exc:
            raise InvalidRecipe(f'incompatible operands for {name}') from exc
    if name == 'sino':
        if data_scale == 1.0:
            return physics.sino
        gains = np.linspace(2 * data_scale - 1, 1, RAYS[1], dtype=np.float32)
        return physics.sino * gains
    value = args[0]
    if name in ('image', 'rays'):
        if np.ndim(value):
            raise InvalidRecipe('fill requires a scalar')
        return np.full(IMAGE if name == 'image' else RAYS, value, dtype=np.float64)
    if name == 'noise':
        seed = integer(value, 0, 2**32 - 1)
        if seed not in generators:
            generators[seed] = np.random.default_rng(seed)
        return generators[seed].standard_normal(IMAGE)
    if name == 'abar':
        return physics.abar[integer(value, 0, 999)]
    if name in ('eps', 'vjp'):
        state = array(value, IMAGE)
        timestep = integer(args[1], 0, 999)
        vector = array(args[2], IMAGE) if name == 'vjp' else None
        if prior == 'off':
            return np.zeros(IMAGE)
        prediction = physics.predict(state, timestep, vector)
        if prior == 'reflected':
            return prediction[::-1].copy()
        if prior == 'reduced':
            return 0.75 * prediction + 0.125 * prediction[:, ::-1]
        if prior == 'mixed':
            return 0.875 * prediction + 0.125 * prediction[::-1]
        return prediction
    if name == 'project':
        return physics.project(array(value, IMAGE))
    if name in ('back', 'fbp'):
        return physics.back(array(value, RAYS), name == 'fbp')
    if not np.ndim(value):
        raise InvalidRecipe(f'{name} requires an array')
    if name == 'gaussian':
        if np.ndim(args[1]) or not 0 <= args[1] <= 32:
            raise InvalidRecipe('invalid Gaussian sigma')
        return ndimage.gaussian_filter(value, float(args[1]))
    axis = integer(args[2], 0, 1)
    if name == 'box':
        return ndimage.uniform_filter1d(value, integer(args[1], 1, 1024), axis=axis)
    return np.roll(value, integer(args[1], -1024, 1024), axis=axis)


def replay(nodes, physics, prior='normal', data_scale=1.0):
    if prior not in ('normal', 'off', 'reflected', 'reduced', 'mixed'):
        raise ValueError('unknown prior probe')
    remaining = Counter(arg for node in nodes for arg in node[1:] if isinstance(arg, str))
    values = {}
    generators = {}
    live_bytes = 0
    with np.errstate(over='raise', divide='raise', invalid='raise'):
        for index, (name, *operands) in enumerate(nodes):
            args = []
            for arg in operands:
                if isinstance(arg, str):
                    args.append(values[arg])
                    remaining[arg] -= 1
                    if not remaining[arg]:
                        live_bytes -= np.asarray(values.pop(arg)).nbytes
                else:
                    args.append(arg)
            try:
                result = apply(name, args, physics, generators, prior, data_scale)
            except FloatingPointError as exc:
                raise UnstableReplay(f'invalid arithmetic at node {index}') from exc
            if not np.isfinite(result).all():
                raise UnstableReplay(f'non-finite result at node {index}')
            if remaining[str(index)]:
                live_bytes += np.asarray(result).nbytes
                if live_bytes > 1024**3:
                    raise InvalidRecipe('more than 1 GiB of live operands')
                values[str(index)] = result
    result = array(result, IMAGE)
    if not np.isfinite(result).all():
        raise UnstableReplay('final image is not finite in float32')
    return result


def render(base):
    nodes = load_plan(base / 'output/replay.json')
    result = replay(nodes, Physics(base / 'input'))
    np.save(base / 'output/reconstruction.npy', result, allow_pickle=False)


if __name__ == '__main__':
    render(Path(__file__).resolve().parents[1])
