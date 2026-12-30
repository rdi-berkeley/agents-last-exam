"""Decode candidate raster bytes without treating filesystem faults as bad images."""

from dataclasses import dataclass
import io
import struct

import imagecodecs
import numpy as np
from PIL import Image
import tifffile


class AssetDecodeError(ValueError):
    pass


@dataclass
class RasterAsset:
    pixels: np.ndarray
    alpha: np.ndarray
    mode: str
    icc_profile: bytes | None

    @property
    def size(self):
        return self.pixels.shape[1], self.pixels.shape[0]


def decode_asset(contents):
    try:
        if contents[:4] in (b'II*\x00', b'MM\x00*', b'II+\x00', b'MM\x00+'):
            with tifffile.TiffFile(io.BytesIO(contents)) as document:
                page = document.pages[0]
                if page.photometric in (tifffile.PHOTOMETRIC.RGB, tifffile.PHOTOMETRIC.SEPARATED):
                    mode = 'CMYK' if page.photometric == tifffile.PHOTOMETRIC.SEPARATED else 'RGB'
                    channels = 4 if mode == 'CMYK' else 3
                    samples = page.asarray()
                    if page.planarconfig == tifffile.PLANARCONFIG.SEPARATE:
                        samples = np.moveaxis(samples, 0, -1)
                    if samples.ndim != 3 or samples.shape[2] < channels or min(samples.shape[:2]) <= 0:
                        raise AssetDecodeError('Invalid TIFF sample dimensions')
                    if samples.dtype.kind == 'u':
                        levels = float(np.iinfo(samples.dtype).max)
                    elif samples.dtype.kind == 'f':
                        levels = 1.0
                    else:
                        raise AssetDecodeError('Invalid TIFF colour samples')
                    values = samples.astype(np.float32) / levels
                    if not np.isfinite(values).all():
                        raise AssetDecodeError('Nonfinite TIFF colour samples')
                    colour = values[..., :channels]
                    alpha = np.ones(values.shape[:2], np.float32)
                    for index, extra in enumerate(page.extrasamples, channels):
                        if extra in (tifffile.EXTRASAMPLE.ASSOCALPHA, tifffile.EXTRASAMPLE.UNASSALPHA):
                            alpha = np.clip(values[..., index], 0, 1)
                            if extra == tifffile.EXTRASAMPLE.ASSOCALPHA:
                                colour = np.divide(colour, alpha[..., None], out=np.zeros_like(colour),
                                                   where=alpha[..., None] > 0)
                            break
                    profile = page.tags.get(34675)
                    return RasterAsset(np.rint(np.clip(colour, 0, 1) * 255).astype(np.uint8),
                                       alpha, mode, bytes(profile.value) if profile else None)
        with Image.open(io.BytesIO(contents)) as image:
            if image.format not in ('PNG', 'TIFF'):
                raise AssetDecodeError('Placed master must be PNG or TIFF')
            image.verify()
        with Image.open(io.BytesIO(contents)) as image:
            image.load()
            mode = 'CMYK' if image.mode == 'CMYK' else 'RGB'
            pixels = np.asarray(image.convert(mode)).copy()
            alpha = np.asarray(image.convert('RGBA').getchannel('A'), dtype=np.float32) / 255
            return RasterAsset(pixels, alpha, mode, image.info.get('icc_profile'))
    except (OSError, ValueError, TypeError, IndexError, RuntimeError, struct.error,
            Image.DecompressionBombError) as error:
        raise AssetDecodeError('Invalid candidate raster: ' + str(error)) from error


def load_asset(path):
    return decode_asset(path.read_bytes())
