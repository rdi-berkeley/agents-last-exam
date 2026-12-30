# Predict water-stability classes for 100 MOFs

You are screening 100 experimental metal–organic frameworks for water-related
applications. Predict the literature-curated **WS24 water-stability class** for
each anonymized, guest-removed crystal structure in
`/home/user/cifs/MOF_001.cif` through `/home/user/cifs/MOF_100.cif`.
These are P1 cells with fractional coordinates. Identifying header lines and
guest solvent have been removed.

WS24 (Terrones et al., J. Am. Chem. Soc. 2024, DOI: 10.1021/jacs.4c05879) uses
the categories introduced by Burtch, Jasuja and Walton (Chem. Rev. 2014,
DOI: 10.1021/cr5002589):

| Class | Category | Operational meaning |
|---|---|---|
| 1 | Unstable | Reported structural degradation or transformation on moisture exposure. |
| 2 | Low kinetic stability | Tolerates air or relatively low water-vapor exposure, without sufficient evidence for the high-humidity category. |
| 3 | High kinetic stability | Tolerates high water-vapor exposure; the cutoff is greater than 60% relative humidity when quantified. This is distinct from established endurance of liquid-water immersion. |
| 4 | “Thermodynamic” stability | Reported to endure liquid-water immersion. This historical name does not denote a measured hydrolysis free energy. |

The curation treats reported air stability as evidence for at least class 2,
and water insolubility as evidence for at least class 3. Acidic, basic, and
boiling-water stability are separate properties: positive reports support at
least class 3 but do not by themselves force class 4. A short positive exposure
does not establish indefinite stability, and an unreported experiment does not
establish failure. Published tests vary in specimen state, duration, humidity,
and characterization. Predict the reported empirical category under this
uncertainty, rather than a hydrolysis free energy.

Read the structures and use your chemical judgment, considering metal nodes,
linker donor chemistry, metal–linker bonds, connectivity, and pore environment.
You may write scripts and choose your own analysis methods.

## Deliverable

Write the regular file `/home/user/output/predictions.csv` as UTF-8 CSV, no
larger than 1 MiB (1,048,576 bytes), with these named columns:

`mof_id,water_stability_class,rationale`

- Include exactly one row for each ID `MOF_001` through `MOF_100`, with no other
  IDs. Use the ID without the `.cif` extension.
- Assign exactly one class, numerically 1, 2, 3, or 4. Equivalent integer
  representations such as `2` and `2.0` are acceptable; fractions such as `2.5`
  are not.
- Keep each rationale to at most 30 whitespace-delimited words. Rationales
  support human review; their scientific content is not graded, and a blank
  rationale is allowed.
- Row order and column order are free. Column names must be unique. Extra
  columns are allowed and ignored. Standard CSV quoting, CRLF or LF line endings,
  and an optional UTF-8 BOM are accepted. Surrounding whitespace in column names,
  IDs, and class tokens is ignored.

A blank template is available at
`/home/user/output/predictions_template.csv`; using it is optional.
Only `predictions.csv` is requested. Do not submit a symbolic link.

## Environment

Use only the supplied structures, your own knowledge, and scripts you write
here. Outbound network access is disabled. MOF databases, published
stability-label tables, and pretrained stability models are prohibited and
are not supplied.

Python 3.11 with gemmi, pymatgen, ASE, RDKit, numpy, pandas, scipy, and networkx
is installed at `/opt/mof-env/bin/python`. Use that interpreter for structural
analysis; the platform's default `python3` is separate. Installed versions are
listed in `/opt/mof-requirements.txt`. The Linux container provides **4 CPU
cores and 8 GiB RAM**, no GPU, and a **one-hour** working budget. All required
packages are preinstalled; no downloads are needed.
