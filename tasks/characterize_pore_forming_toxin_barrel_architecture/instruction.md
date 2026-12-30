`/home/user/pore_assembly.pdb` contains coordinates of a bacterial pore-forming toxin in its assembled, membrane-inserted state.

Characterise the transmembrane barrel: report the number of subunits in the assembly, the total number of beta-strands that form the protruding barrel, and the first and last residue of the beta-hairpin each subunit contributes to it.

Use the residue numbers in the supplied PDB, with inclusive endpoints for the barrel-contributing hairpin. Report one endpoint pair for the equivalent subunits. Structural boundary assignments may be approximate; the subunit and strand counts must be integers.

Save the answer in `/home/user/output/answer.txt`. This file is the sole deliverable and must contain exactly one block in the following form, with each `<int>` replaced by a JSON integer:

<EVAL_ANSWER>
{"n_subunits": <int>, "n_barrel_strands": <int>, "hairpin_first_residue": <int>, "hairpin_last_residue": <int>}
</EVAL_ANSWER>

Do not include commentary, Markdown fences, additional keys, or additional answer blocks. JSON key order and whitespace do not matter.

Python 3, NumPy, Biopython, Matplotlib, and the `mkdssp` executable are available locally. Internet access is disabled; you may use any available local tools and do not need to submit your analysis scripts or intermediate files.
