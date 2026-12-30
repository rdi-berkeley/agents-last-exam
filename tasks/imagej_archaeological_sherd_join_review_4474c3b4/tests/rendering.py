import math

import numpy as np
from PIL import Image


def plate_layers(inputs, positions):
    bounds = []
    pieces = []
    anchor = np.array(next(iter(positions.values()))[:2])
    for sherd, path in inputs.items():
        with Image.open(path) as source:
            full = source.convert('RGBA')
        piece = full.crop(full.getchannel('A').getbbox())
        alpha = np.asarray(piece.getchannel('A'))
        center = np.array([alpha.sum(axis=0) @ np.arange(piece.width),
                           alpha.sum(axis=1) @ np.arange(piece.height)]) / alpha.sum()
        translation = np.array(positions[sherd][:2]) - np.floor(anchor)
        angle = math.radians(positions[sherd][2] % 360)
        rotate = np.array([[math.cos(angle), -math.sin(angle)],
                           [math.sin(angle), math.cos(angle)]])
        corners = np.array([[0, 0], [piece.width, 0], [0, piece.height], piece.size])
        bounds.extend((corners - center) @ rotate.T + translation)
        pieces.append((piece, center, translation, rotate.T))
    bounds = np.array(bounds)
    origin = np.floor(bounds.min(axis=0)) - 12
    size = tuple(np.ceil(bounds.max(axis=0) - origin + 12).astype(int))
    rgba = []
    preview = Image.new('RGBA', size)
    offset = np.full(2, .5)
    for piece, center, translation, inverse in pieces:
        bias = inverse @ (origin - translation - offset) + center + offset
        affine = tuple(np.column_stack((inverse, bias)).ravel())
        layer = piece.transform(size, Image.Transform.AFFINE, affine, Image.Resampling.NEAREST)
        rgba.append(np.asarray(layer))
        preview = Image.alpha_composite(preview, layer)
    return np.stack(rgba), preview
