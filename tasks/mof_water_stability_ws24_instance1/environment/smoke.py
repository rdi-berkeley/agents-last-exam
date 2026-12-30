import importlib.metadata
import json
from pathlib import Path
import sys
import warnings

import ase.io
import gemmi
import networkx
import numpy
import pandas
from pymatgen.core import Structure
from rdkit import Chem
from scipy.spatial.distance import euclidean


def main():
    assert sys.version_info[:2] == (3, 11)
    requirements = Path('/opt/mof-requirements.txt').read_text().splitlines()
    versions = {}
    for requirement in requirements:
        package, expected = requirement.split('==')
        versions[package] = importlib.metadata.version(package)
        assert versions[package] == expected, (package, versions[package], expected)
    paths = sorted(Path('/home/user/cifs').glob('*.cif'))
    assert [path.stem for path in paths] == [f'MOF_{index:03d}' for index in range(1, 101)]
    atom_counts = []
    for path in paths:
        block = gemmi.cif.read_file(str(path)).sole_block()
        crystal = gemmi.make_small_structure_from_block(block)
        assert crystal.cell.volume > 0 and len(crystal.sites) > 0, path.name
        assert all(numpy.isfinite([site.fract.x, site.fract.y, site.fract.z]).all() for site in crystal.sites)
        atom_counts.append(len(crystal.sites))
    with warnings.catch_warnings():
        warnings.simplefilter('ignore')
        assert len(Structure.from_file(paths[0])) > 0
        assert len(ase.io.read(str(paths[0]))) > 0
    assert Chem.MolFromSmiles('O=C(O)c1ccccc1') is not None
    assert euclidean([0, 0], [3, 4]) == 5
    assert networkx.is_connected(networkx.path_graph(4))
    template = pandas.read_csv('/home/user/output/predictions_template.csv')
    assert len(template) == 100
    assert list(template.columns) == ['mof_id', 'water_stability_class', 'rationale']
    output = Path('/home/user/output')
    assert output.is_dir()
    print(json.dumps({
        'python': sys.version.split()[0],
        'versions': versions,
        'cifs': len(paths),
        'atoms_total': sum(atom_counts),
        'atoms_min': min(atom_counts),
        'atoms_max': max(atom_counts),
    }, sort_keys=True))


if __name__ == '__main__':
    main()
