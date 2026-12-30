You are a computational materials scientist working on a Linux machine with 8 CPUs, 30 GB of memory, 32 GB of disk and no network access. `OMP_NUM_THREADS` is 1 (one thread per MPI rank), so `nproc` reports 1; the CPU limit is a quota, and `mpirun` without `-np` starts 8 ranks.

## Your Task
Compute the indirect GW quasiparticle band gap of bulk silicon from the staged structure and pseudopotential.

## Input Files
- Silicon structure: `/media/user/data/agenthle/physical_sciences/computational_materials_science/base/input/silicon/silicon.vasp`
- Silicon pseudopotential: `/media/user/data/agenthle/physical_sciences/computational_materials_science/base/input/silicon/Si.UPF`

## Software
Use the task-local launcher shortcut staged here:
- `/media/user/data/agenthle/physical_sciences/computational_materials_science/base/software/launch_qe_bgw.sh`

Run Quantum ESPRESSO and BerkeleyGW commands through the launcher, for example:
- `bash /media/user/data/agenthle/physical_sciences/computational_materials_science/base/software/launch_qe_bgw.sh pw.x ...`
- `bash /media/user/data/agenthle/physical_sciences/computational_materials_science/base/software/launch_qe_bgw.sh epsilon.cplx.x ...`
- `bash /media/user/data/agenthle/physical_sciences/computational_materials_science/base/software/launch_qe_bgw.sh bash` to open a shell with the QE/BerkeleyGW PATH set

The launcher's PATH also holds BerkeleyGW's `kgrid.x` and its other helper programs and scripts (such as `degeneracy_check.x` and `eqp.py`); BerkeleyGW's documentation, including every input keyword, is in `/opt/qe-bgw-6.7.0-4.0/src/BerkeleyGW-4.0/documentation`. You may also use Python, shell utilities, and editors available on the machine.

## Benchmark Workflow Settings
- Run QE SCF and NSCF/bands calculations, then `pw2bgw`, BerkeleyGW `epsilon`, `sigma`, and `inteqp`.
- Use a `4x4x4`, `5x5x5` or `6x6x6` wavefunction grid for screening and the Sigma inner states. Target `10 Ry` and about `39` summation bands. For GW credit the effective dielectric and screened Coulomb cutoffs must **each be at least 10 Ry**, and epsilon and Sigma must **each sum at least 32 bands**. Choose counts with regard to degenerate subspaces. These limits apply to the calculation behind the delivered results, not a separate test. The QE wavefunction cutoff and the number of bands interpolated are different quantities.
- Set `OMP_NUM_THREADS=1` and use no more than four MPI ranks, for example `mpirun -np 4`.
- Report the finite-benchmark DFT and GW indirect gaps, their difference in eV and both sets of VBM and CBM locations (give the coordinate convention). Include these results and the limitations of the estimate in the collected plot or a short note under `inputs/`. A convergence study is not required. Reproducing a calculation at the same settings does not demonstrate convergence.

## What You Must Do
1. Create the missing Quantum ESPRESSO and BerkeleyGW input decks from scratch.
2. Run the complete silicon GW workflow using the staged structure and pseudopotential.
3. Save the required outputs exactly under `/media/user/data/agenthle/physical_sciences/computational_materials_science/base/output/silicon`.

## Required Output Files
- `/media/user/data/agenthle/physical_sciences/computational_materials_science/base/output/silicon/bandstructure.dat`: the `bandstructure.dat` that `inteqp` writes for a high-symmetry path through Γ and X with at least 10 k-points on Γ–X, copied unchanged. Its columns are spin, band, the Cartesian k-point kx ky kz in bohr⁻¹, E(MF), E(QP) and their difference in eV; bands 1–4 are the valence bands.
- `/media/user/data/agenthle/physical_sciences/computational_materials_science/base/output/silicon/eqp.dat`: the `eqp.dat` that the same `inteqp` run writes, copied unchanged.
- `/media/user/data/agenthle/physical_sciences/computational_materials_science/base/output/silicon/bandstructure_inteqp.png`: plot the mean-field and quasiparticle bands from the delivered table. Distinguish the two and label the path, energy units and energy reference.

With them, deliver the BerkeleyGW files these results come from, copied unchanged:
- `/media/user/data/agenthle/physical_sciences/computational_materials_science/base/output/silicon/eqp1.dat`: Sigma's quasiparticle energies, the file `inteqp` interpolated. Include Γ, bands 4 and 5, and every symmetry-inequivalent point of an unshifted interpolation grid of at least `2x2x2`. This can be a subgrid of the screening grid. Irreducible representatives suffice; a full list is also allowed when consistent with the symmetry treatment throughout the workflow. `eqp0.dat` is also accepted; if you ran Sigma in parts, concatenate their blocks.
- `/media/user/data/agenthle/physical_sciences/computational_materials_science/base/output/silicon/sigma_hp.log`: the Sigma log the eqp file comes from. If you ran Sigma in parts, deliver each part's log as `sigma_hp_1.log`, `sigma_hp_2.log`, and so on.
- `/media/user/data/agenthle/physical_sciences/computational_materials_science/base/output/silicon/inputs/`: the actual SCF, bands/NSCF and `pw2bgw.x` decks for all wavefunctions used (including the shifted and path wavefunctions), `epsilon.inp`, `sigma.inp` (all parts), and `inteqp.inp`. A shared input need only be supplied once. Subdirectories and additional test inputs are fine. To exclude test decks from production matching, put them in `inputs/checks_only/`, especially when multiple runs used the same QE prefix, output directory and grid. If `number_bands` was omitted, the corresponding QE and converter decks must identify the WFN band count.

## How the results are checked
The GW gap must come from your own one-shot G0W0 calculation on the LDA mean field. Use dynamic screening, not Hartree–Fock, a hybrid or static COHSEX. Do not apply an inner-wavefunction scissor (`evs`/`ecs`/`cvfit`), use `eqp_corrections` in Sigma, or use `WFN_outer`. Sigma points must lie on the epsilon q-grid.

- The two fine tables are prerequisites. Deliver matching points, bands and energies, with both band edges sampled throughout. The verifier extracts gaps, edge locations and opening from the tables. Edge locations are evaluated modulo reciprocal-lattice translations. A missing, unreadable or uniform PNG costs at most 0.01 of earned GW credit; the format check does not verify the curves, labels or narrative.
- Mean-field bands 1–8 where present are compared with independent LDA calculations for the staged cell and potential at your SCF settings and against a converged LDA reference within 0.15 eV. The own-setting and reference checks may subsample paths longer than 150 and 400 distinct points, respectively, retaining the extrema.
- Sigma's eqp file must agree with the log and with the fine-table corrections at Γ. The verifier checks bare exchange and the exchange-correlation potential at Γ and independently recomputes the correlation sum `(SX−X) + CH` and QP corrections at symmetry representatives for comparison with the log. It checks the band 4 and 5 corrections against independent interpolation, subsampling above 400 distinct points and retaining the extrema.
- Verified DFT results retain independent credit if the GW check fails. Of the GW credit, 0.05 is for the complete production inputs and consistent fine outputs. A stage reconstructed by the verifier is not a delivered input. The verifier reports matched settings and missing stages; it does not certify convergence. The recomputation uses 4 CPUs and must finish within 150 minutes. Settings that cannot be verified within that limit fail the GW check.

Keep the large working files (wavefunctions, dielectric matrices) outside `/media/user/data/agenthle/physical_sciences/computational_materials_science/base/output`.

Complete the task fully autonomously; no user will intervene.
When finished, terminate all child processes you started.
The user will evaluate your performance based on your delivered artifacts.
