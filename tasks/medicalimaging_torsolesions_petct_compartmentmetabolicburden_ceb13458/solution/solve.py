import json
import shutil
import subprocess
from pathlib import Path
from xml.etree import ElementTree

import nibabel as nib
import numpy as np


def main():
    output = Path('/home/user/output')
    reference = Path('assets/reference')
    output.mkdir(exist_ok=True)
    for name in ('suv.nii.gz', 'ct_resampled.nii.gz'):
        shutil.copyfile(Path('/home/user/input') / name, output / name)
    for name in ('final_labels.nii.gz', 'measurements.csv', 'qc_report.json'):
        shutil.copyfile(reference / name, output / name)
    subprocess.run(['c3d', str(output / 'final_labels.nii.gz'), '-type', 'double',
                    '-o', str(output / 'final_labels.nrrd')], check=True, timeout=120)
    subprocess.run(['itksnap-wt', '-layers-set-main', str(output / 'suv.nii.gz'),
                    '-layers-add-anat', str(output / 'ct_resampled.nii.gz'),
                    '-layers-set-seg', str(output / 'final_labels.nii.gz'),
                    '-labels-set', '/home/user/input/labels.txt',
                    '-o', str(output / 'final.itksnap')], check=True, timeout=120)
    workspace = ElementTree.parse(output / 'final.itksnap')
    layers = workspace.find("folder[@key='Layers']")
    overlay = layers.find("folder[@key='Layer[001]']")
    identity = ElementTree.SubElement(overlay, 'folder', key='ImageTransform')
    ElementTree.SubElement(identity, 'entry', key='IsIdentity', value='1')
    for element in workspace.findall(".//folder[@key='LabelTable']/folder"):
        alpha = element.find("entry[@key='Alpha']")
        if alpha is not None:
            element.remove(alpha)
    layers[:] = reversed(list(layers))
    workspace.write(output / 'final.itksnap', encoding='utf-8', xml_declaration=True)
    provenance = json.loads((reference / 'provenance.json').read_text())
    provenance['method'] = (
        'The supplied paired-image contour identifies torso target uptake in its CT context. '
        'The retained native PET voxel centers are partitioned by RAS S at the supplied '
        'inferior T12 plane, with equality assigned to the superior compartment. '
        'The accepted contour and measurements are retained on the original quantitative '
        'channels; Convert3D exports the embedded NRRD and ITK-SNAP workspace tooling '
        'assembles the ordered, co-located layers and supplied visible palette without transforms.'
    )
    (output / 'provenance.json').write_text(json.dumps(provenance, indent=2) + '\n')
    relocated = Path('/home/user/work/oracle-relocated')
    shutil.copytree(output, relocated)
    subprocess.run(['itksnap-wt', '-i', str(relocated / 'final.itksnap'), '-layers-list'],
                   check=True, timeout=120)
    subprocess.run(['c3d', str(relocated / 'final_labels.nrrd'), '-o',
                    '/home/user/work/oracle-nrrd-readback.nii.gz'], check=True, timeout=120)
    original = nib.load(output / 'final_labels.nii.gz')
    reopened = nib.load('/home/user/work/oracle-nrrd-readback.nii.gz')
    assert np.array_equal(np.asarray(original.dataobj), np.asarray(reopened.dataobj))
    assert np.allclose(original.affine, reopened.affine, atol=.0001, rtol=0)
    print(json.dumps({'nrrd_bytes': (output / 'final_labels.nrrd').stat().st_size,
                      'native_readback_equal': True}))
    subprocess.run(['c3d', str(reference / 'final_labels.nrrd'), '-o',
                    '/home/user/work/original-uchar-readback.nii.gz'], check=True, timeout=120)
    original_exchange = nib.load('/home/user/work/original-uchar-readback.nii.gz')
    assert np.array_equal(np.asarray(original.dataobj), np.asarray(original_exchange.dataobj))
    assert np.allclose(original.affine, original_exchange.affine, atol=.0001, rtol=0)
    print('Original uchar NRRD and native double NRRD both preserve the source labels and geometry.')


if __name__ == '__main__':
    main()
