from pathlib import Path
import shutil
import subprocess
from xml.etree import ElementTree

import nrrd


def main():
    output = Path('/home/user/output')
    output.mkdir(exist_ok=True)
    reference = Path('assets/reference')
    for source in reference.iterdir():
        shutil.copyfile(source, output / source.name)
    tree = ElementTree.parse(output / 'final.itksnap')
    saved_folder = Path('/home/user/work/My System Project')
    tree.getroot().find("entry[@key='SaveLocation']").set('value', str(saved_folder))
    for entry in tree.findall(".//entry[@key='AbsolutePath']"):
        entry.set('value', str(saved_folder / entry.get('value').replace('\\', '/').split('/')[-1]))
    layers = tree.getroot().find("folder[@key='Layers']")
    layers[:] = list(reversed(list(layers)))
    tree.write(output / 'final.itksnap', encoding='utf-8', xml_declaration=True)
    subprocess.run(['c3d', str(output / 'final_labels.nii.gz'), '-type', 'double', '-o',
                    str(output / 'final_labels.nrrd')], check=True, timeout=120)
    values, header = nrrd.read(str(output / 'final_labels.nrrd'), index_order='F')
    header['space'] = 'right-anterior-superior'
    header['space directions'][:, :2] *= -1
    header['space origin'][:2] *= -1
    nrrd.write(str(output / 'final_labels.nrrd'), values, header, index_order='F')
    portable = Path('/home/user/work/oracle-portable')
    portable.mkdir(exist_ok=True)
    for name in ('final.itksnap', 'mri.nii.gz', 'initial_labels.nii.gz', 'final_labels.nii.gz'):
        shutil.copyfile(output / name, portable / name)
    subprocess.run(['itksnap-wt', '-i', str(portable / 'final.itksnap'), '-layers-list'],
                   check=True, timeout=120)


if __name__ == '__main__':
    main()
