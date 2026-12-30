from pathlib import Path

import nibabel as nib
import numpy as np


def export_labels(reference_path, output_path):
    reference = nib.load(reference_path)
    labels = np.asanyarray(reference.dataobj)
    image = nib.Nifti1Image(labels, reference.affine, reference.header.copy())
    output_path.parent.mkdir(exist_ok=True)
    nib.save(image, output_path)


if __name__ == '__main__':
    stage = Path(__file__).resolve().parent
    export_labels(stage / 'assets/reference/final_labels.nii.gz',
                  Path('/home/user/workspace/output/final_labels.nii.gz'))
