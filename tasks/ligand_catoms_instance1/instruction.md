# Predict which ligand atoms bind the metal

You are an inorganic chemist preparing to build transition-metal complexes from
ligand SMILES. For each of the 100 ligands in `/home/user/ligands.csv`, predict its
observed coordination mode: which atoms coordinate to the single metal centre,
and its denticity. Each ligand was observed bound in at least two experimental
crystal structures of mononuclear transition-metal complexes.

## Inputs and environment

- `/home/user/ligands.csv` has columns `ligand_id,smiles,atoms`. The SMILES describes
  the free ligand, including formal charges for anionic ligands. The `atoms` field
  lists every heavy atom as `index:element` in the zero-based RDKit atom order for
  that SMILES (`Chem.MolFromSmiles(smiles)`). Use these supplied indices.
- `/home/user/output/predictions_template.csv` provides one row per ligand.
- `/home/user/TASK.md` contains these instructions.
- Python 3.11 with RDKit 2026.03, numpy, pandas and networkx is installed at
  `/opt/chemistry/bin/python`, also available as `python3.11`. The system `python3`
  is a separate interpreter; use the chemistry interpreter for these packages.

Work offline, using the supplied inputs, your chemistry knowledge and scripts you
write yourself. Do not use crystal-structure databases, ligand databases or trained
ligand-coordination models. None is supplied. No package downloads are needed.

## Deliverable

Write `/home/user/output/predictions.csv`, a UTF-8 CSV no larger than 1 MiB,
containing the columns `ligand_id,coordinating_atoms,denticity` and exactly one row
for each supplied ligand. No other deliverable is required.

- `coordinating_atoms`: distinct nonnegative atom indices separated by spaces,
  for example `3 7`. List every metal-bound atom, including every bound atom in a
  π-bound (haptic) ligand.
- `denticity`: a positive integer giving the number of coordinating atoms. For
  haptic ligands, count the individual bound atoms, not the number of π groups.

Row order and atom-index order do not matter. Predict the observed donor set, not
the union of all chemically possible binding modes. Symmetry- or
resonance-equivalent donor sets are accepted. Denticity is evaluated separately
from the atom-set prediction. Missing, duplicate or unreadable ligand rows are
incorrect; a malformed field does not invalidate the other field in that row.
