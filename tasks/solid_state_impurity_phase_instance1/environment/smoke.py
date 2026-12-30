import importlib
import importlib.metadata
import json
import sys

assert sys.version_info[:2] == (3, 11)
packages = {
    "numpy": "numpy",
    "scipy": "scipy",
    "pandas": "pandas",
    "scikit-learn": "sklearn",
    "networkx": "networkx",
    "ase": "ase",
    "gemmi": "gemmi",
    "pymatgen": "pymatgen.core",
    "rdkit": "rdkit.Chem",
}
for package, module in packages.items():
    importlib.import_module(module)
from pymatgen.core import Composition
from rdkit import Chem

assert Composition("Sr3(VO4)2").num_atoms == 13
assert Chem.MolFromSmiles("O") is not None
print(json.dumps({
    "python": sys.version,
    "packages": {package: importlib.metadata.version(package) for package in packages},
}, indent=2))
