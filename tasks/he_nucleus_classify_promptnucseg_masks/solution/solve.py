import json
import os
from pathlib import Path
import sys

import numpy as np
import PIL
import scipy
import skimage


def main():
    versions = {
        'python': '.'.join(map(str, sys.version_info[:3])),
        'numpy': np.__version__,
        'scipy': scipy.__version__,
        'scikit-image': skimage.__version__,
        'Pillow': PIL.__version__,
    }
    assert sys.version_info[:2] == (3, 12)
    assert tuple(versions[name] for name in ('numpy', 'scipy', 'scikit-image', 'Pillow')) == (
        '2.2.6', '1.15.3', '0.25.2', '11.3.0',
    )
    assert os.environ.get('UV_OFFLINE') == '1'
    for split, count in (('train', 795), ('val', 757), ('test', 1360)):
        directory = Path('/home/user/input') / split
        images = np.load(directory / 'images.npy', mmap_mode='r', allow_pickle=False)
        assert images.shape == (count, 256, 256, 3) and images.dtype == np.uint8
        assert not os.access(directory / 'images.npy', os.W_OK)
        assert not os.access(directory, os.W_OK)
    assert not Path('/home/user/input/test/inst_maps.npy').exists()
    assert not Path('/home/user/input/test/type_maps.npy').exists()
    output = Path('/home/user/output')
    output.mkdir(exist_ok=True)
    with np.load('assets/predictions.npz', allow_pickle=False) as archive:
        prediction = archive['type_maps']
    np.savez_compressed(output / 'predictions.npz', type_maps=prediction)
    assert not any(path.is_symlink() for path in output.rglob('*'))
    print(json.dumps({'runtime_probe': versions, 'offline': True, 'input_read_only': True}))


if __name__ == '__main__':
    main()
