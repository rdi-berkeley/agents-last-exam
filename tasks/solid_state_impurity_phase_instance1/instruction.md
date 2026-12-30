# Solid-state impurity prediction

For each of the 100 syntheses in `/home/user/workspace/cases.csv`, predict a secondary (impurity) phase that the authors reported in the product besides the target compound. Every case has at least one qualifying impurity; when there are several, any one is a correct answer.

A qualifying phase must contain at least two **cation elements** and must not be one of the precursors. For this task, cation elements are all elements other than H, B, C, N, O, F, Si, P, S, Cl, Se, Br, Te and I. Unreacted precursors and single-cation phases do not count. For example, Bi2Fe4O9 in a BiFeO3 synthesis and Al3Ti in a Ti3AlC2 synthesis qualify; Bi2O3 and TiC do not.

## Inputs

The working files are in `/home/user/workspace/`:

- `cases.csv`: one row per synthesis, with `case_id` (`imp001` through `imp100`), `target_formula` (reduced formula with alphabetical element order), `target_as_written`, `precursors` (semicolon-separated formulas), `target_reaction` (balanced reaction when available), and `processing` (actions, temperatures and times in order).
- `output/predictions_template.csv`: the blank output template.
- `ATTRIBUTION.md`: data source and licence.
- `TASK.md`: these instructions; `ENVIRONMENT.md`: available tools.

The synthesis fields were extracted automatically from paper text. Unusual formulas and dopant notation are retained as extracted. Processing may be incomplete or include steps for other samples from the same paper.

## Deliverable

Save `/home/user/workspace/output/predictions.csv` as a UTF-8, comma-delimited CSV with a header and exactly one row for each input case:

| Column | Meaning |
|---|---|
| `case_id` | The input identifier as a string, unchanged. |
| `phase_1` | Your primary prediction, as a chemical formula. |
| `phase_2` | Your second-ranked alternative formula, or an empty cell if none. |
| `phase_3` | Your third-ranked alternative formula, or an empty cell if none. |

Write plain chemical formulas using element symbols, numeric coefficients and parentheses, for example `Bi2Fe4O9`, `Sr3(VO4)2` or `La0.5Sr0.5MnO3`. Element order and integer multiples do not distinguish phases; polymorph labels are ignored. Supply one phase per cell, not a list. A blank primary cell leaves that case unanswered. Duplicate case rows do not constitute an answer for that case.

Rows and columns may be reordered; surrounding cell whitespace, a UTF-8 BOM, LF or CRLF line endings, and ordinary CSV quoting are permitted. Extra columns and rows with identifiers outside the input set are ignored. No report, code submission or other deliverable is required.

Outputs may not contain symbolic links. Copy every needed file into the output directory rather than linking to it.

## Working constraints

Work offline using the supplied cases, your chemical knowledge and your own scripts. Do not use or obtain phase-diagram, thermochemistry or crystal-structure databases such as Materials Project, OQMD or ICSD. Do not change `cases.csv`.

The Linux environment provides **2 CPUs and 4096 MiB RAM**, Python 3.11 as `python`, and numpy, scipy, pandas, scikit-learn, networkx, ASE, gemmi, pymatgen and RDKit. Network access is disabled and all required packages are preinstalled. Use the absolute paths above regardless of your shell's initial directory.
