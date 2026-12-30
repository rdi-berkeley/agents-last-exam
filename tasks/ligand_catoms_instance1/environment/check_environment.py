import csv
import json
import sys

import networkx
import numpy
import pandas
from rdkit import Chem, rdBase


assert sys.version_info[:3] == (3, 11, 13)
assert rdBase.rdkitVersion == "2026.03.6"
assert numpy.__version__ == "2.3.5"
assert pandas.__version__ == "2.3.3"
assert networkx.__version__ == "3.4.2"

with open("/home/user/ligands.csv", newline="", encoding="utf-8") as handle:
    ligands = list(csv.DictReader(handle))
assert len(ligands) == 100
assert len({row["ligand_id"] for row in ligands}) == 100
for row in ligands:
    molecule = Chem.MolFromSmiles(row["smiles"])
    assert molecule is not None, row["ligand_id"]
    atom_map = " ".join(f"{atom.GetIdx()}:{atom.GetSymbol()}" for atom in molecule.GetAtoms())
    assert atom_map == row["atoms"], row["ligand_id"]

with open("/home/user/output/predictions_template.csv", newline="", encoding="utf-8") as handle:
    template = list(csv.DictReader(handle))
assert [row["ligand_id"] for row in template] == [row["ligand_id"] for row in ligands]
assert all(not row["coordinating_atoms"] and not row["denticity"] for row in template)
print(json.dumps({
    "python": sys.version.split()[0],
    "rdkit": rdBase.rdkitVersion,
    "numpy": numpy.__version__,
    "pandas": pandas.__version__,
    "networkx": networkx.__version__,
    "ligands": len(ligands),
    "atom_maps": "all match",
}))
