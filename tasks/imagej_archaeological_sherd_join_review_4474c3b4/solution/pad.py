from pathlib import Path

import numpy as np
from PIL import Image
import tifffile


def main():
    target = Path('/home/user/output')
    for plate in ('plate_01', 'plate_02', 'plate_03'):
        with tifffile.TiffFile(target / f'{plate}_rgb.tif') as source:
            rgb = source.asarray()
            labels = source.imagej_metadata['Labels']
        alpha = tifffile.imread(target / f'{plate}_alpha.tif')
        with Image.open(target / f'{plate}_preview.png') as source:
            preview = np.array(source.convert('RGBA'))
        height, width = alpha.shape[1:]
        top, left = 123, 234
        padded_rgb = np.zeros((len(labels), 2048, 2048, 3), dtype=np.uint8)
        padded_alpha = np.zeros((len(labels), 2048, 2048), dtype=np.uint8)
        padded_preview = np.zeros((2048, 2048, 4), dtype=np.uint8)
        padded_rgb[:, top:top+height, left:left+width] = rgb
        padded_alpha[:, top:top+height, left:left+width] = alpha
        padded_preview[top:top+height, left:left+width] = preview
        tifffile.imwrite(target / f'{plate}_rgb.tif', padded_rgb, imagej=True, photometric='rgb',
                         metadata={'axes': 'ZYXS', 'Labels': labels, 'unit': 'pixel'})
        tifffile.imwrite(target / f'{plate}_alpha.tif', padded_alpha, imagej=True, photometric='minisblack',
                         metadata={'axes': 'ZYX', 'Labels': labels, 'unit': 'pixel'})
        Image.fromarray(padded_preview).save(target / f'{plate}_preview.png')


if __name__ == '__main__':
    main()
