"""Evidence gates adapted from the shared silicon GW verifier.

The verifier never runs or imports anything the agent delivered. It parses numbers from the
agent's text files and passes k-point coordinates, as numbers, to its own pw.x.

DFT gate (the mean-field band components):
- bandstructure.dat is inteqp's table: spin, band, Cartesian kx ky kz in bohr^-1 (BerkeleyGW
  writes bvec . k . blat), E(MF), E(QP) in eV (v1.1's parser: at least seven numeric columns,
  band index in column 2). The band edges are band 4's maximum and band 5's minimum (band_metrics;
  v1.1 took every band <= 4 and >= 5, the same edges for an inteqp table of silicon, but rows of
  other bands are checked only at Gamma and against the LDA bands 1-8, so a band-6 row moved below
  band 5 at the CBM set the GW gap); a band index below 1 rejects the table.
- It is a path through Gamma and X (path_gate): bands 4 and 5 at Gamma, at an X point and at
  no fewer than MIN_GAMMA_X_POINTS = 10 distinct points of the Gamma-X line, each within
  PATH_POINT_MATCH = 0.01 bohr^-1 (1.6 % of |Gamma-X|) of it, any of the equivalent X points and
  lines, in either direction, other segments allowed. Honest paths hold 21-102 such points; a
  typed two-row table with the textbook 0.55 eV LDA gap matched the LDA bands to 0.023 eV, and
  inteqp run on the 5x5x5 coarse grid itself (gpt-5.6-luna's table) holds 10 k-points, three on
  Gamma-X and none within 0.12 bohr^-1 of X. No k-point lies more than 3 bohr^-1 from Gamma
  (about 2.6 |Gamma-X|; a table with a k-index column inserted would hand pw.x k-points it aborts
  on).
- Its E(MF) column is the LDA bands of the staged structure, compared twice with the verifier's
  own pw.x 6.7 (the staged Si.UPF and cell, 6x6x6 shifted SCF grid) at the table's k-points:
  every row of bands 1-8 relative to the table's VBM (band 4's maximum), against the verifier's
  bands relative to their maximum over the same k-points. The table's k-points go to pw.x as
  K_POINTS tpiba, k / (2 pi / a) with a = 5.431 A, the staged lattice constant; a table with more
  than 400 k-points is thinned evenly, keeping its VBM, CBM and Gamma points.
  1. A converged mean field: within LDA_MATCH = 0.15 eV of the bands at 25 Ry (honest tables:
     12 Ry 0.120, 15 Ry 0.077, 20 Ry 0.010, 35 Ry 0.059, 50 Ry 0.069, 80 Ry 0.071 eV; 10 Ry 0.292,
     which fails: the gates assume a cutoff of about 12 Ry or more).
  2. The agent's own calculation: within LDA_AGENT_MATCH = 0.03 eV of the bands at one of the
     agent's own SCF settings (scf_settings: the distinct ecutwfc and k-points of each delivered
     SCF or relax pw.x input, cutoff clamped to 10-100 Ry; K_POINTS automatic or gamma as written,
     an explicit crystal or tpiba list with weights, as kgrid.x writes it, passed to the verifier's
     SCF as a crystal list mapped with the deck's own integer cell map; a deck whose k-points cannot
     be read keeps its cutoff with 6x6x6 shifted, 8x8x8 Gamma-centred and 4x4x4 shifted grids, tried
     after every readable setting; the verifier's 25 Ry, 6x6x6 shifted without any; gpt-6-astra's
     and gpt-5.6-sol's real deliveries with their SCF cards written as the equivalent crystal list
     match at their own setting). The production
     setting is tried first (scf_settings: the SCF deck whose outdir and prefix are those of an nscf
     or bands deck matching a pw2bgw input, i.e. the chain that wrote WFN and WFN_fi, else one with
     such a deck's cutoff, then an SCF deck another nscf or bands deck reads, then the cutoff most
     decks share, then the grid most SCF decks share); the others follow cheapest first
     (settings_cost: (ecutwfc / 25 Ry)^1.5 times the k-points beyond the verifier's 6x6x6 grid) for
     TIGHT_TIME_LIMIT = 420 s after it, and a setting whose pw.x fails or runs past its time (900 s
     for the first SCF, 900–1800 s for its path, LATER_SETTING_TIMEOUT = 300 s per later run)
     counts as not tried, so no setting's cost
     keeps the others out and a test deck at 100 Ry on 24x24x24 beside an honest run ends in a score,
     not a verifier error. coarse_grid_4 with 50 Ry SCF+bands convergence pairs on 8x8x8, 10x10x10
     and 12x12x12 matches at its 25 Ry production setting, the first tried (0.0002 eV). A K_POINTS
     list whose count exceeds the rows the deck holds is unreadable (a count of 2,000,000,000 beside an
     honest run changes nothing). A delivery whose own setting is not among those tried fails this
     comparison. Honest deliveries at their own setting: 0.0103 eV for a cell rounded to celldm
     10.26 bohr and 0.0062 for 10.2612 bohr (a = 5.43 A, also v1.1's
     reference table), the verifier keeping the staged a = 5.431 A; 0.0046 for gpt-5.6-sol's
     silicon_bse_absorption run (50 Ry, 6x6x6, as automatic card or as its 216-point list); at most
     0.0013 for every other real run (10-80 Ry, SCF grids 2x2x2 shifted to 8x8x8 Gamma-centred,
     ibrav 2, relax decks, kgrid.x crystal and tpiba lists, gpt-5.6-sol's 512-point list, every
     Sigma variant, the other model runs) and 0.0001 for pw.x tables at Gamma-centred grids 3-8
     and shifted grids 2-8 at 12, 25 and 50 Ry. Against the 6x6x6 shifted density a 4x4x4
     Gamma-centred run is 0.039 eV off and a 2x2x2 shifted one 0.031, which is why the agent's own
     grid is used. The tolerance is three times the largest honest deviation: a table whose
     conduction E(MF) and E(QP) were lowered together by 0.14 eV is 0.116-0.223 eV off every
     setting from 12 to 50 Ry and every grid, and fails with test decks at 10-100 Ry and grids 2-8
     delivered beside it, as automatic cards or as kgrid.x lists.
  Typed-in or model bands miss by 2-7 eV, and a table rewritten with crystal or 2 pi / a
  coordinates is compared at other k-points and misses by 4.8-5.5 eV.

The agent's cell (crystal_map): BerkeleyGW writes eqp-file k-points in crystal coordinates of
the agent's primitive cell. The integer matrix to the verifier's primitive fcc cell comes from
the cells of the delivered pw.x inputs, each normalised by its own lattice constant (ibrav 0 with
CELL_PARAMETERS, or 2), the setting most decks share; so a rounded lattice constant (5.43 A,
celldm 10.26 or v1.1's 10.2612 bohr, 3-decimal CELL_PARAMETERS) or a lattice-scan deck changes
nothing (celldm 10.26 lost the GW part when the k-points went through Cartesian coordinates).

Fine-grid LDA gate (fine_grid_lda_gate, silicon_bse_absorption): the mean-field energies of an
absorption run's eqp.dat/eqp_q.dat, their k-points mapped with crystal_map, against the
verifier's LDA at the same k-points and one of the agent's SCF settings (the band table's matched
setting first), after removing their median offset (these tables need not hold the VBM), within
FINE_LDA_MATCH = 0.03 eV (honest: 0.0044 eV for a = 5.43 A, 0.0037 for gpt-5.6-sol's run, at most
0.0004 otherwise; the table's 0.0103 sets the tolerance for both).
Conduction rows lowered 0.14 eV in E_MF and E_QP, with the shift carried through
eigenvalues_noeh.dat, eigenvalues.dat and both spectra so that every other check holds, are
0.070-0.150 eV off after the common offset at every setting.

Inputs (inputs_gate): the delivered input files hold a pw.x input and a Sigma input with its
k-point list, found by name: an .inp file whose name contains 'sigma' (sigma.inp, or a numbered
inputs/bgw/04_sigma.inp). The
pseudopotential's file name is not read: the LDA bands and X/Vxc at Gamma measure which
pseudopotential was used.

Sigma chain (sigma_chain):
- Sigma's own files: an eqp file (eqp1.dat or eqp0.dat, BerkeleyGW's format) and the
  sigma_hp log it comes from (sigma_hp.log, or sigma_hp_1.log, sigma_hp_2.log, ... for a
  Sigma run in parts). Every row of the eqp file is a row of a log block at the same k-point
  (Emf, and Eqp1 for every row or Eqp0 for every row, as Sigma writes eqp1.dat and eqp0.dat,
  within SIGMA_LOG_MATCH = 1e-4 eV; both print 9 decimals: an eqp0.dat with its valence rows
  taken from Eqp1, which moves exact_static_ch 1's 1.539 eV gap to 1.294 eV, fails), and every
  row of those blocks meets the identities Sigma writes them with (Sigma/shiftenergy.f90):
  Sig = X + SX-X + CH, Eqp0 = Emf - Vxc + Sig and Eqp1 = Eo + Znk (Eqp0 - Eo). Real runs meet
  them to 2e-9 eV, with exact_static_ch 0 or 1 (its primed columns are the values without
  the static remainder and are not checked). A block is the first diagonal table after a k
  line; a log that also holds Sigma's stdout (sigma.cplx.x > sigma_hp.log) carries its
  3-decimal tables after the real ones, and they are skipped. A block with a band outside the
  band_index range of its log's header is not Sigma's (a forged log over bands 1-8 with its header
  and sigma.inp narrowed to 1-4 fails here).
- Silicon here is spin-unpolarised (nspin 1): every eqp row and log block is spin 1, and a log or
  eqp file with another spin fails, so every check reads the same spin-1 block (a genuine
  Hartree-Fock Sigma appended as spin 2 to made-up spin-1 files fails here).

Sigma's coarse grid (sigma_grid_gate, for the band table's QP corrections): the eqp file's
k-points, in its own crystal coordinates, are an unshifted n x n x n grid with
n >= MIN_SIGMA_GRID = 2 and list every symmetry-inequivalent point of it (the 48 cubic operations
with time reversal), so inteqp has a grid to interpolate from. A Gamma-only Sigma, which inteqp
'interpolates' with the warning 'Insufficient points to perform linear interpolation' (a GW gap
of 1.276 eV in the window), fails here; Gamma, L and X, the irreducible points of a 2x2x2 grid, pass.

Sigma at Gamma (sigma_gamma, on an eqp file that passed the chain):
- The eqp file lists Gamma with bands 4 and 5 (every completed v1.1 Sigma run of both Tasks
  included Gamma). At Gamma the log's bare exchange X of every band 1-8 it lists, and its
  exchange-correlation potential Vxc where the log has it (a use_kihdat run prints KIH in its
  place), equal the verifier's own values within GAMMA_X_VXC_MATCH = 0.10 eV
  (assets/verifier/gamma_x_vxc.json: this image's pw.x and BerkeleyGW at 25 Ry, a 4x4x4 shifted SCF
  grid, 39 bands). Neither depends on the dielectric cutoff, the number of summation bands or
  exact_static_ch (35/39/45 bands and exact_static_ch 1 change neither at all), and both move
  little with the mean field: 15-50 Ry moves X by at most 0.031 eV and Vxc by 0.006 eV; SCF grids
  from 2x2x2 shifted to 8x8x8 move X by at most 0.048 eV (3x3x3 Gamma-centred) and Vxc by 0.031 eV.
  Only a 2x2x2 Gamma-centred SCF grid, an unconverged density, moves them more (0.135/0.083 eV). X
  does depend on the coarse k-grid of the Sigma run (its q-point sum: 0.76 eV between 2x2x2 and
  3x3x3, 0.33 between 3x3x3 and 4x4x4, 0.074 between 5x5x5 and 6x6x6, 0.023 between 7x7x7 and
  8x8x8; a 9x9x9 run is 0.013 eV from the 8x8x8 values), so the file lists X for every N x N x N
  grid from 2 to 8, and the log must match one of the grids its Task's scorer accepts.
  Full-frequency (contour deformation) and Godby-Needs logs carry the same X and Vxc. Typed-in
  values miss by far more: a forged log with plausible round numbers is 0.8 eV off in Vxc. X and
  Vxc are compared with this precomputed table only at Gamma; every k-point is then compared with
  the verifier's own Sigma (sigma_recompute_gate, below).
- inteqp interpolated this Sigma run: at Gamma, a coarse-grid point where interpolation is
  exact, every row of bandstructure.dat (and, in computational_materials_science, every band of
  inteqp's eqp.dat) has the eqp file's correction E_QP - E_MF within GAMMA_QP_MATCH = 0.02 eV
  (honest runs: below 1e-6 eV; a table shifted by hand or interpolated from another Sigma run
  0.2-0.4 eV).

QP corrections away from Gamma (qp_interpolation_gate): the indirect gap is set at the CBM, about
0.85 of the way from Gamma to X, where no coarse point of a 5x5x5 grid lies, so the verifier runs
inteqp itself. Its pw.x, at the SCF setting the DFT gate matched, writes WFN_co at the eqp file's
k-points (its coarse grid found in the file's own crystal coordinates, mapped with crystal_map and
snapped onto the grid) and WFN_fi at the band table's k-points (thinned to 400 as for the DFT
gate); inteqp interpolates the eqp file's corrections (E_MF replaced by the verifier's own coarse
energies, as inteqp requires) once for each distinct setting of the delivered inteqp inputs (is_inteqp_deck:
any delivered file with inteqp's coarse and fine band counts and none of absorption's own keywords, whatever
its name, so inteqp.inp, a numbered 05_inteqp.inp and an inteqp.in all count; band counts of at most 4
valence and MAX_INTEQP_COND_BANDS = 40 conduction bands), its coarse band counts and its interpolation scheme
(greedy_interpolation or delaunay_interpolation, kpt_interpolation_linear or
kpt_interpolation_exp_transform, as written; at most four settings; else 4 and all listed conduction
bands with BerkeleyGW's default, Delaunay and the exponential
transform). Each sampled row of bands 4 and 5 must carry the verifier's correction within
QP_INTERP_MATCH = 0.03 eV for one of them. Honest tables, each against its own scheme (inteqp
re-run live, unedited): the default scheme at most 0.004 eV (coarse grids 2x2x2 to 9x9x9, Gamma,
L and X of a 2x2x2 grid, 12-100 Ry, SCF grids up to 16x16x16, 35-45 bands, exact_static_ch 0/1,
Eqp0, GPP, Godby-Needs, full frequency, COHSEX, inteqp with 1-4 coarse and fine bands, rounded
cells, the model runs; at 80 Ry 0.036 eV if the verifier stayed at 25 Ry); kpt_interpolation_linear
at most 0.0016 eV with 4 or more coarse conduction bands (both Tasks' 5x5x5 reference chains,
4x4x4, Gamma/L/X) and 0.014 with 2, which split a degenerate subspace; greedy_interpolation
0.006-0.013 eV and greedy with linear 0.020-0.025 eV (5x5x5 in both Tasks, Gamma/L/X):
BerkeleyGW's deprecated nearest-point scheme, whose choice of coarse points can flip with the
table's printed k-points. Against BerkeleyGW's default scheme these tables are 0.010-0.044 eV
off, so the delivered scheme is the one compared. The tolerance stays above the largest honest
deviation (0.025) and five times below the smallest edit it must reject: inteqp rerun on an edited
private copy of eqp1.dat (conduction -0.15 eV off Gamma) and the band table's E(QP) edited off
Gamma are 0.15-0.34 eV off.

inteqp's eqp.dat (inteqp_eqp_gate, computational_materials_science): the instruction asks for the
eqp.dat of the inteqp run that wrote bandstructure.dat, and inteqp writes both from the same fine
k-points and energies, so every eqp.dat k-point (crystal coordinates of the agent's cell, mapped onto
the verifier's) is a table k-point within EQP_TABLE_K_MATCH = 2e-3 bohr^-1 (the table prints 5
decimals), every table k-point is an eqp.dat one, the table holds no band eqp.dat lacks there, and
E(MF) and E(QP) agree within EQP_TABLE_E_MATCH = 1e-3 eV. The table itself is checked against the
verifier's inteqp interpolation (qp_interpolation_gate), so this ties eqp.dat to it. Sigma's eqp1.dat
delivered as eqp.dat (sigma_eqp1_as_eqp) fails here, and so does a table row edited or relabelled
after the run (a band-6 row moved below band 5 at the CBM; band 8 relabelled 9).

PNG delivery is checked separately from the physics. This is not a check of the curves.

Sigma recomputed (sigma_recompute_gate): the correlation columns vary legitimately with the
summation bands, the dielectric cutoff, the frequency treatment and exact_static_ch, but only
through settings the delivery declares, so the verifier runs epsilon and Sigma itself with them
(SigmaRecompute) with the delivered (sigma*.inp, epsilon*.inp) pairs (recompute_settings): a
sigma.inp whose k-points (each divided by its fourth column, BerkeleyGW's scale factor, as Sigma reads
them) include Gamma and are all in the eqp file, which together with the decks of the same settings
(the parts of a Sigma run in parts) list every eqp k-point, and whose settings agree with what the
sigma_hp.log header records (frequency_dependence, band_index, finite_difference_form and
spacing; it does not record number_bands or the cutoffs), a whole list before a part of a Sigma run
in parts, then the shallowest path; each paired with the epsilon.inp of its own chain first (the
longest common directory prefix, then the nearest depth: inputs/sigma/ with inputs/epsilon/,
check/sigma/ with check/epsilon/), every deck's own pair before any cross pair; pairs BerkeleyGW
would refuse or that cannot be this run are left out (a screened cutoff above the dielectric one,
frequency treatments that do not belong together, an eqp k-point off the epsilon run's q-grid), and so
are decks with a kept number that is not finite or a count that is not whole (number_bands nan:
_bad_numbers). Every eqp k-point is compared: a Gamma-only sigma.inp beside an eqp file of ten k-points,
or eqp k-points off the epsilon q-grid (a 5x5x5 Sigma run with a 4x4x4 epsilon.inp), leaves no pair, and
the failure names the k-points that could not be compared. Sigma at k-points off the epsilon grid
through WFN_outer, which BerkeleyGW allows, is not recomputed and so fails the same way.
It keeps the keywords that change Sigma's numbers and need no file the verifier lacks
(EPSILON_RECOMPUTE_KEYWORDS, SIGMA_RECOMPUTE_KEYWORDS: number_bands, epsilon_cutoff, the screened
and bare Coulomb cutoffs, frequency_dependence and its frequency keywords, exact_static_ch,
finite-difference, GPP and truncation options; the k- and q-point lists, I/O, parallelisation and
eqp or KIH files are its own) and adds degeneracy_check_override; a deck without number_bands gets
BerkeleyGW's default, the band count of the delivered nscf deck behind that WFN minus 1 (a chain with
nbnd 40 and no number_bands is recomputed with 39 bands and matches within 0.0004 eV). Its pw.x runs at
the SCF setting the DFT gate matched;
WFN_inner on the unshifted n x n x n grid of the epsilon.inp's q-points (else the eqp file's own grid,
else the X match's grid); epsilon's WFN and WFNq offset as a delivered pw2bgw WFN/WFNq pair has
it (wfn_shifts: an offset of whole or half grid steps whose partner is off them by at most 0.05 of a
step in any direction; half a step in BerkeleyGW's silicon example, which silicon_bse_absorption's
reference solution follows: an unshifted epsilon misses its high bands' CH by 0.048 eV; chains shifted
so with q0 = 0.001 and 0.01, WFNq at 0.5005 and 0.55 steps, match within 8e-5 and 0.0022 eV); epsilon
over the grid's q-points (the G0W0 scorer excludes Hartree-Fock and static COHSEX); and
Sigma for every band the eqp file lists (the deck's band_index range replaced) at every eqp k-point,
each as its kgrid.x representative, while their number times n^3 stays within
SIGMA_K_BUDGET = 3500 (a full 6x6x6 grid), beyond it Gamma and then the points nearest the CBM
(CBM_WINDOW, 0.70-0.95 of Gamma-X, where the corrections the indirect gap interpolates from sit; 10
of 20 points on 7x7x7, 4 of 35 on 9x9x9). SX-X + CH, Eqp0 - Emf and Eqp1 - Emf of every band both
logs list must agree within SIGMA_RECOMPUTE_MATCH = 0.03 eV, bands 4 and 5 at every k-point compared;
SX-X and CH are compared as their sum because a Sigma over a full grid without symmetry splits them
differently from a symmetric one while the sum holds (an earlier nosym 4x4x4 example: band 8 SX-X over
the eight points equivalent to (0.25, 0.25, 0.25) spans 0.064 eV and CH 0.055 eV the other way, Sigma
0.013 eV; the reference chain run nosym on 4x4x4 with 32 bands differs from its symmetric run at X by
-0.076 eV in SX-X, +0.080 eV in CH and 0.004 eV in Sigma).
Each pair is first screened at Gamma, its epsilon run kept for the pairs that share it; the first whose
Gamma block agrees is run at the other points and decides. Pairs are screened in order: every deck's
own-chain pair before any cross pair, and among each the pairs nearest the delivered production chain
first (_production_order: band counts that fit the delivered WFN, then the directory levels shared with
its pw2bgw inputs), until RECOMPUTE_BUDGET = 900 s have passed since the Sigma checks of the first eqp
file began (one budget for every eqp file: fifteen copies of a forged eqp file end at the DFT part in
933 s), with MAX_RECOMPUTES = 64 pairs per eqp file as a safety ceiling; past the budget each sigma
deck's first own-chain pair is still screened (and the other pairs not), so heavier test decks that sort
first cannot keep the production pair out (number_bands_decks_flat_heavy: sigma_nb100.inp to
sigma_nb400.inp beside sigma_nb39.inp in one flat directory: the three that sort first are screened out
at Gamma in 31-63 s each); every run stops at RECOMPUTE_BOUND (below). Eight number_bands check chains
(12-100 bands) sorting before the production decks, as aa_conv_nb*/ or as 04_gw_conv_nb*/ beside 05_gw/,
are skipped below the production minimum or screened at Gamma (number_bands_check_chains_first, _numbered).
Every step of every attempt runs in a directory of its own, so a pair BerkeleyGW refuses is that
pair's failure and the next pair still runs. Eligible check chains delivered beside production can cost a
Gamma screening each: gpt-6-astra's -r7 delivery (inputs/sigma/ and inputs/epsilon/ beside
check_screening/ and check_k6/ chains) screens check_screening's pair out at Gamma (0.15 eV) and
matches on its own pair within 0.0001 eV. Historically three check chains were screened out at
Gamma (0.07-0.13 eV off); the production pair matched within 0.0022 eV. The 6 Ry candidate is now
excluded before recomputation. A failure lists pairs tried, dropped and not tried. A setting close enough to give the same
numbers matches too: a 12 Ry check
chain reproduces a 10 Ry run within 0.008 eV and a 20 Ry one within 0.0135 eV (15 Ry/120-band,
20 Ry/39-band and 10 Ry/200-band check chains sorted before the production decks: the 20 Ry chain
decides, in 241 s). Honest deliveries (every calibration case of both
Tasks): at most 0.0025 eV for the reference chains, full frequency, Godby-Needs, COHSEX,
exact_static_ch 1, Eqp0, Sigma in parts, Gamma/L/X, 4x4x4 to 9x9x9 grids, 12-100 Ry and the model
runs; a cell rounded to celldm 10.26 or a = 5.43 A 0.0043-0.0095, ibrav 2 0.0081, gpt-5.6-sol's
silicon_bse_absorption run 0.0126, 0.014 for a 4 Ry dielectric cutoff with 16 bands, which
splits a degenerate subspace, and 0.0161-0.0165 eV in CH (0.0145 in SX-X) for a chain whose WFN came
from pw.x's own symmetry-reduced K_POINTS automatic grid, so that Sigma's k-points and epsilon's
q-points are pw.x's representatives (such as (0, 0.4, -0.4)), with 39 bands splitting a degenerate
subspace, its Eqp1 only 0.0015 eV off (pwx_kgrid_representatives, also with ibrav 2, celldm 10.26 and
a tpiba_b path); chains over a full 4x4x4 grid without symmetry, Sigma at all 64 points, deviate most:
0.0212 eV in Eqp0 - Emf (run_minimax_m4) and 0.0195 (the reference chain run so,
honest_nosym_full_grid), SX-X + CH within 0.0192; the tolerance is 1.4 times the largest. Forgeries: a Hartree-Fock Sigma at Gamma alone with every other
number made up (hf_gamma_only_forgery) has no sigma.inp listing its k-points; a real run with its
conduction CH lowered 0.12 eV (residual_ch_edit) 0.12 eV; the same away from Gamma only, with
inteqp rerun (offgamma_correlation_edit) 0.20 eV; a sigma.inp declaring 45 bands beside a 39-band
log 0.096 eV (32 and 45: 0.36); a Hartree-Fock deck with 39 bands, which BerkeleyGW 4.0 aborts on,
cannot be run as declared and fails. Band counts and cutoffs are not capped: a 400-band chain at
50 Ry is recomputed like any other (honest_400_bands_50ry: 0.0002 eV). Coarse grids are capped where a
Task's instruction caps them (max_grid): computational_materials_science's 4x4x4-6x6x6 makes an eqp file
or epsilon q-grid denser than 6x6x6 fail without a run (coarse_grid_7, whose X at Gamma is within the
tolerance of the 6x6x6 values).

Time (RECOMPUTE_BOUND): every recompute run (pw.x, epsilon and Sigma here; kernel and absorption in
silicon_bse_absorption) gets the time left until RECOMPUTE_BOUND = 150 minutes after the scorer starts,
on the verifier's 4 CPUs (VERIFIER_RANKS), the bound both instructions state; a run cut off there fails
as "recompute timed out", a scored failure that makes no comparison, and every later run then times out
at once. Measured on g2 (Intel Xeon at 2.60 GHz, the verifier's 4 CPUs, other jobs beside it), the
slowest honest deliveries of computational_materials_science: a 6x6x6 coarse grid at 100 Ry with
no_symmetries_q_grid (the full 216-point q-sum) takes 2406 s in all with 100 bands (its deciding Sigma
run 1977 s), 1127-1684 s with 39 bands and 1241 s with full frequency; 400 bands at 50 Ry on 5x5x5 1873
s; every other calibration case at most 1037 s (fifteen forged eqp candidates). silicon_bse_absorption's
slowest, with its kernel and absorption rerun, are in its scorer. The bound is more than twice the
slowest of both Tasks.

Not reproduced: the recompute is a one-shot G0W0 on the LDA mean field with Sigma at points of the
epsilon q-grid, as both instructions state. Keywords outside the kept lists are left out, so a Sigma run
with inner-wavefunction scissors (evs/ecs/cvfit), with eqp_corrections (inner energies read from a file)
or at k-points off the epsilon grid through WFN_outer fails the comparison (a live Sigma with an inner
cvfit scissor: CH 0.15 eV apart at Gamma; with eqp_corrections: 0.26 eV). Not measured, in
silicon_bse_absorption, whose instruction bounds the coarse grid only from below: eqp k-points beyond the
budget on grids denser than 6x6x6.
"""

from __future__ import annotations

import contextlib
import itertools
import json
import math
import posixpath
import re
import shutil
import subprocess
import tempfile
import time
import xml.etree.ElementTree as ElementTree
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
VBM_BAND, CBM_BAND = 4, 5
HARTREE_EV = 27.211386245988
BOHR_ANGSTROM = 0.529177210903
ALAT_BOHR = 5.431 / BOHR_ANGSTROM          # the staged cell: a = 2 x 2.7155 A
GAMMA_X_BOHR = 2 * math.pi / ALAT_BOHR     # |Gamma-X| in bohr^-1

LDA_ECUT = 25.0
LDA_MATCH = 0.15                           # 25 Ry: the mean field is converged (the ~12 Ry boundary)
LDA_AGENT_MATCH = 0.03                     # at the agent's own SCF setting: 3x the largest honest deviation
FINE_LDA_MATCH = 0.03
LDA_BANDS = range(1, 9)
MAX_LDA_KPOINTS = 400
MIN_GAMMA_X_POINTS = 10                    # a path along Gamma-X, not a few typed or grid points
PATH_POINT_MATCH = 0.01                    # bohr^-1: at Gamma or X, or on the Gamma-X line
MAX_K_BOHR = 3.0                           # about 2.6 |Gamma-X|; extended-zone paths stay inside
SIGMA_LOG_MATCH = 1e-4
K_COORD_MATCH = 1e-5
GAMMA_X_VXC_MATCH = 0.10
GAMMA_QP_MATCH = 0.02
GAMMA_TABLE_MATCH = 1e-4                   # bandstructure.dat prints k with 5 decimals
MAX_TABLE_BYTES = 50_000_000
MAX_LOG_BYTES = 20_000_000
MAX_DECK_BYTES = 2_000_000
QE_ROOT = Path("/opt/qe-bgw-6.7.0-4.0/envs/qe-bgw")
BGW_BIN = Path("/opt/qe-bgw-6.7.0-4.0/src/BerkeleyGW-4.0/bin")
BGW_RYD_EV = 13.60569253                   # BerkeleyGW's Rydberg (Common/nrtype.f90)
QP_INTERP_MATCH = 0.03
EQP_TABLE_K_MATCH = 2e-3                   # bohr^-1: eqp.dat's k-point mapped onto bandstructure.dat's (5 decimals)
EQP_TABLE_E_MATCH = 1e-3                   # eV: inteqp prints both files from the same numbers
MIN_SIGMA_GRID = 2                         # Sigma's k-points: at least a 2x2x2 coarse grid
QP_INTERP_BANDS = (VBM_BAND, CBM_BAND)
MIN_SCREENING_RY = 10
MIN_SUMMATION_BANDS = 32
SETTINGS_ECUT = (10.0, 100.0)              # Ry: a delivered SCF deck's ecutwfc, within these bounds
LATER_SETTING_TIMEOUT = 300                # s per pw.x run for a setting after the first: past it, "not tried"
TIGHT_TIME_LIMIT = 420                     # s for the tight comparisons after the production setting
MAX_INTEQP_COND_BANDS = 40                 # coarse conduction bands of a delivered inteqp setting tried at most
MAX_INTEQP_SETTINGS = 4                    # delivered inteqp settings (band counts and scheme) tried
# inteqp's interpolation-scheme keywords (documentation/input_files/inteqp.inp; read in BSE/inread.f90): a
# delivered inteqp input's choice is carried into the verifier's own run; without one, BerkeleyGW's defaults
# (Delaunay interpolation, exponential transform)
INTEQP_SCHEME_KEYWORDS = ("greedy_interpolation", "delaunay_interpolation", "kpt_interpolation_linear",
                          "kpt_interpolation_exp_transform")
MAX_TIGHT_KPOINTS = 150                    # band-table k-points per tight comparison (edges kept)
VERIFIER_SCF_CARD = "K_POINTS automatic\n6 6 6 1 1 1"
STANDARD_SCF_CARDS = ("K_POINTS automatic\n6 6 6 1 1 1", "K_POINTS automatic\n8 8 8 0 0 0", "K_POINTS automatic\n4 4 4 1 1 1")


class Fail(Exception):
    """A gate the agent's output does not pass (the components it guards score 0)."""


# ---------------------------------------------------------------- reading agent files

def regular_file(path: Path) -> bool:
    """A delivered regular file, not a link (collection does not follow links, and a link the
    verifier followed could point into its own files)."""
    return path.is_file() and not path.is_symlink()


def read_required(output: Path, name: str, limit: int = MAX_TABLE_BYTES) -> bytes:
    path = output / name
    if path.is_symlink():
        raise Fail(f"{name}: a symbolic link, not a file")
    if not path.is_file():
        raise Fail(f"{name}: missing from agent output")
    size = path.stat().st_size
    if size == 0:
        raise Fail(f"{name}: agent file is empty")
    if size > limit:
        raise Fail(f"{name}: larger than {limit} bytes")
    return path.read_bytes()


def decode_text(data: bytes, filename: str) -> str:
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise Fail(f"{filename}: failed to decode as UTF-8 text") from exc


def parse_numeric_table(data: bytes, filename: str) -> list[list[float]]:
    """v1.1's reader: whitespace-separated finite numbers; blank and '#' lines skipped."""
    rows: list[list[float]] = []
    for line_no, raw_line in enumerate(decode_text(data, filename).splitlines(), start=1):
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        try:
            row = [float(part) for part in line.split()]
        except ValueError as exc:
            raise Fail(f"{filename}: line {line_no} is not purely numeric") from exc
        if not all(math.isfinite(value) for value in row):
            raise Fail(f"{filename}: line {line_no} contains a non-finite value")
        rows.append(row)
    if not rows:
        raise Fail(f"{filename}: no numeric data rows found")
    return rows


def check_png(output: Path, name: str) -> dict:
    data = read_required(output, name)
    if not data.startswith(PNG_SIGNATURE):
        raise Fail(f"{name}: not a PNG")
    try:
        with Image.open(output / name) as image:
            image.load()
            size = image.size
            extrema = image.convert("RGBA").getextrema()
    except Exception as exc:  # any decoder error is the file's fault
        raise Fail(f"{name}: does not decode as an image ({exc.__class__.__name__})") from exc
    if all(low == high for low, high in extrema):
        raise Fail(f"{name}: the image is a single colour")
    return {"pixels": list(size), "scope": "Nonuniform PNG; plotted data and labels not verified."}


def candidates(output: Path, pattern: str, first: tuple[str, ...]) -> list[Path]:
    found = [p for p in output.glob(pattern) if regular_file(p) and p.stat().st_size > 0]
    rank = {name: i for i, name in enumerate(first)}
    return sorted(found, key=lambda p: (rank.get(p.name, len(first)), p.name))


def decks(inputs: Path) -> dict[str, str]:
    """The delivered input files (output/.../inputs/, any depth), by relative path."""
    found: dict[str, str] = {}
    if inputs.is_symlink() or not inputs.is_dir():
        return found
    for path in sorted(inputs.rglob("*")):
        if path.relative_to(inputs).parts[0] == "checks_only":
            continue
        if regular_file(path) and path.stat().st_size <= MAX_DECK_BYTES:
            found[str(path.relative_to(inputs))] = path.read_bytes().decode("utf-8", "replace")
    return found


def is_pw_input(text: str) -> bool:
    body = "\n".join(line.split("!", 1)[0] for line in text.splitlines()).lower()
    return "&system" in body and "atomic_species" in body


def inputs_gate(inputs: Path) -> dict[str, str]:
    """The delivered input files: a pw.x input and a Sigma input (an .inp file whose name contains
    'sigma', such as sigma.inp or 04_sigma.inp) with a k-point list. Returns the decks. (Which pseudopotential and cell were used is measured, not read: the LDA bands and X/Vxc
    at Gamma are compared with the verifier's own.)"""
    found = decks(inputs)
    if not found:
        raise Fail(f"{inputs.name}/: no input files")
    if not any(is_pw_input(text) for text in found.values()):
        raise Fail(f"{inputs.name}/: no pw.x input (&system and ATOMIC_SPECIES)")
    sigma = [name for name in found if "sigma" in Path(name).name.lower() and name.lower().endswith(".inp")]
    if not sigma:
        raise Fail(f"{inputs.name}/: no Sigma input (an .inp file whose name contains 'sigma')")
    if not any("begin" in bgw_keywords(found[name]) for name in sigma):
        raise Fail(f"{inputs.name}/{sigma[0]}: no k-point list")
    return found


_NUMBER = r"([-+]?(?:\d+\.?\d*|\.\d+)(?:[eEdD][-+]?\d+)?)"


def _qe_number(text: str) -> float:
    return float(text.lower().replace("d", "e"))


def _pw_cell(text: str) -> tuple[np.ndarray, float] | None:
    """The real-space cell (rows, bohr) of a pw.x input and its alat (the unit of tpiba k-points):
    ibrav 0 with CELL_PARAMETERS (alat, bohr or angstrom), ibrav 1 or ibrav 2, with celldm(1) or A;
    None if it cannot be read."""
    body = "\n".join(line.split("!", 1)[0] for line in text.splitlines()).lower()
    system = re.search(r"&system(.*?)(?:^\s*/\s*$|&electrons)", body, re.S | re.M)
    if not system:
        return None
    nml = system.group(1)
    ibrav = re.search(r"\bibrav\s*=\s*(-?\d+)", nml)
    celldm = re.search(r"celldm\s*\(\s*1\s*\)\s*=\s*" + _NUMBER, nml)
    a_ang = re.search(r"(?<![\w(])a\s*=\s*" + _NUMBER, nml)
    alat = _qe_number(celldm.group(1)) if celldm else (_qe_number(a_ang.group(1)) / BOHR_ANGSTROM if a_ang else None)
    if not ibrav:
        return None
    ibrav = int(ibrav.group(1))
    if ibrav == 2 and alat:
        cell = alat / 2 * np.array([[-1, 0, 1], [0, 1, 1], [-1, 1, 0]], float)
    elif ibrav == 1 and alat:
        cell = alat * np.eye(3)
    elif ibrav == 0:
        card = re.search(r"^\s*cell_parameters\s*[({]?\s*(alat|bohr|angstrom)?\s*[)}]?\s*$", body, re.M)
        if not card:
            return None
        after = body[card.end():].strip().splitlines()[:3]
        try:
            cell = np.array([[_qe_number(v) for v in line.split()[:3]] for line in after], float)
        except ValueError:
            return None
        unit = card.group(1) or ("alat" if alat else "bohr")
        if cell.shape != (3, 3):
            return None
        if unit == "alat":
            if not alat:
                return None
            cell = cell * alat
        else:
            if unit == "angstrom":
                cell = cell / BOHR_ANGSTROM
            alat = float(np.linalg.norm(cell[0]))   # QE's alat for a cell given in bohr or angstrom
    else:
        return None
    return (cell, alat) if abs(np.linalg.det(cell)) > 1e-6 else None


def _integer_map(cell: np.ndarray) -> np.ndarray | None:
    """The integer matrix M with k_verifier = k_cell @ M (crystal coordinates), from the two primitive
    cells normalised by their lattice constants; None unless `cell` is a primitive fcc cell."""
    ratio = (2 * math.pi * np.linalg.inv(cell).T) @ np.linalg.inv(VERIFIER_BASIS)
    scale = abs(np.linalg.det(ratio)) ** (1 / 3)
    matrix = np.round(ratio / scale)
    if np.max(np.abs(ratio / scale - matrix)) < 0.02 and round(abs(np.linalg.det(matrix))) == 1:
        return matrix
    return None


def crystal_map(decks_: dict[str, str]) -> np.ndarray:
    """The integer matrix M that takes crystal coordinates of the agent's primitive fcc cell to the
    verifier's (k_verifier = k_agent @ M), from the cells of the delivered pw.x inputs normalised by
    their own lattice constants, so a rounded or other lattice constant (5.43 A, 10.26 or 10.2612
    bohr) and any primitive setting (ibrav 2, CELL_PARAMETERS) map exactly. The setting most decks
    share wins (the production chain's decks outnumber a test deck)."""
    counts: dict[tuple, int] = {}
    for text in decks_.values():
        if not is_pw_input(text) or (parsed := _pw_cell(text)) is None or (matrix := _integer_map(parsed[0])) is None:
            continue
        key = tuple(int(v) for v in matrix.flatten())
        counts[key] = counts.get(key, 0) + 1
    if not counts:
        raise Fail("inputs/: no pw.x input with a primitive fcc cell the verifier can read (ibrav 0 with "
                   "CELL_PARAMETERS, or 2)")
    return np.array(max(counts, key=counts.get), float).reshape(3, 3)


def card_kpoints(card: str) -> int:
    """How many k-points a K_POINTS card gives pw.x before symmetry: n1 n2 n3 for an automatic grid,
    the list's length for an explicit list."""
    lines = card.splitlines()
    if "automatic" in lines[0]:
        n = [int(v) for v in lines[1].split()[:3]]
        return n[0] * n[1] * n[2]
    return int(lines[1].split()[0])


def settings_cost(ecut: float, card: str) -> float:
    """The cost of one tight comparison, relative to 25 Ry on the verifier's 6x6x6 grid: (ecutwfc / 25 Ry)^1.5
    times the k-points beyond 216 (an automatic grid's n1 n2 n3, which pw.x reduces by symmetry as it does
    6x6x6's 216; an explicit list's length times 216/28, as pw.x does not reduce a list and 6x6x6 shifted
    reduces to 28)."""
    lines = card.splitlines()
    points = card_kpoints(card) * (1 if "automatic" in lines[0] else 216 / 28)
    return (ecut / LDA_ECUT) ** 1.5 * max(1.0, points / 216)


def card_label(card: str) -> str:
    """A short name for a K_POINTS card: 'K_POINTS automatic 4 4 4 1 1 1' or 'K_POINTS crystal (10 points)'."""
    lines = card.splitlines()
    if "automatic" in lines[0]:
        return f"K_POINTS automatic {lines[1].strip()}"
    return f"K_POINTS crystal ({lines[1].strip()} points)"


def _scf_card(body: str, text: str) -> str | None:
    """The SCF k-points of a pw.x input as a card for the verifier's own SCF: K_POINTS automatic or
    gamma as written; an explicit crystal or tpiba list (as kgrid.x writes it, with weights) converted
    to crystal coordinates of the verifier's cell with the deck's own integer map. None if unreadable."""
    card = re.search(r"^\s*k_points\s*[({]?\s*([a-z_]*)\s*[)}]?\s*$", body, re.I | re.M)
    if not card:
        return None
    kind = (card.group(1) or "tpiba").lower()
    rest = body[card.end():].split()
    if kind == "gamma":
        return "K_POINTS automatic\n1 1 1 0 0 0"
    if kind == "automatic":
        try:
            values = [int(v) for v in rest[:6]]
        except ValueError:
            return None
        if len(values) != 6 or min(values[:3]) < 1 or any(v not in (0, 1) for v in values[3:]):
            return None
        return "K_POINTS automatic\n" + " ".join(str(v) for v in values)
    if kind not in ("crystal", "tpiba"):
        return None
    try:
        count = int(rest[0])
    except (ValueError, IndexError):
        return None
    if count < 1 or len(rest) < 1 + 4 * count:   # the deck must hold the rows its count announces
        return None
    try:
        rows = np.array([[_qe_number(v) for v in rest[1 + 4 * i: 5 + 4 * i]] for i in range(count)], float)
    except ValueError:
        return None
    if not np.all(np.isfinite(rows)):
        return None
    if count < 1 or rows.shape != (count, 4) or (parsed := _pw_cell(text)) is None:
        return None
    cell, alat = parsed
    if (matrix := _integer_map(cell)) is None:
        return None
    crystal = rows[:, :3]
    if kind == "tpiba":
        crystal = (crystal * 2 * math.pi / alat) @ np.linalg.inv(2 * math.pi * np.linalg.inv(cell).T)
    mapped = crystal @ matrix
    return f"K_POINTS crystal\n{count}\n" + "".join(
        f"  {k[0]:.12f} {k[1]:.12f} {k[2]:.12f} {w:.10f}\n" for k, w in zip(mapped, rows[:, 3])).rstrip("\n")


def _deck_value(body: str, key: str) -> str | None:
    match = re.search(key + r"\s*=\s*['\"]([^'\"]*)['\"]", body, re.I)
    return match.group(1).strip().lower() if match else None


def _qe_place(body: str) -> tuple[str, str]:
    values = {key.lower(): value for key, value in re.findall(
        r"\b(outdir|prefix)\s*=\s*['\"]([^'\"]*)['\"]", body, re.I)}
    return posixpath.normpath(values.get("outdir", ".")), values.get("prefix", "pwscf")


def scf_settings(decks_: dict[str, str]) -> list[tuple[float, str]]:
    """The distinct (ecutwfc, SCF k-points) settings of the delivered SCF and relax pw.x inputs, the
    cutoff within SETTINGS_ECUT and the k-points as a K_POINTS card (_scf_card: automatic, gamma, or an
    explicit crystal or tpiba list), best first: the production chain's SCF (its outdir and prefix are
    those of an nscf or bands deck matching a pw2bgw input that wrote a WFN from it, then its cutoff is
    such a deck's), before an SCF deck another nscf or bands deck reads (a convergence study's
    SCF+bands pair), before one no deck reads (a test); then the cutoff most decks share, then the
    k-points most SCF decks share. A deck whose k-points cannot be read keeps its cutoff with
    STANDARD_SCF_CARDS, after every readable setting. Without any, the verifier's own 25 Ry, 6x6x6
    shifted. _tight_lda tries the first, then the others cheapest first."""
    cutoffs: dict[float, int] = {}
    used: set[tuple] = set()
    wfn_places: set[tuple] = set()
    wfn_cutoffs: set[float] = set()
    converted = {pair.pw for pair in wfn_pairs(decks_)}
    found: dict[tuple, list] = {}
    parsed = []
    fallback: list[float] = []
    for name, text in decks_.items():
        if not is_pw_input(text):
            continue
        body = "\n".join(line.split("!", 1)[0] for line in text.splitlines())
        ecut = re.search(r"ecutwfc\s*=\s*" + _NUMBER, body, re.I)
        if not ecut:
            continue
        value = min(max(_qe_number(ecut.group(1)), SETTINGS_ECUT[0]), SETTINGS_ECUT[1])
        cutoffs[value] = cutoffs.get(value, 0) + 1
        calc = (_deck_value(body, "calculation") or "scf")
        place = _qe_place(body)
        if calc not in ("scf", "relax"):
            used.add(place)
            if name in converted:
                wfn_places.add(place)
                wfn_cutoffs.add(value)
            continue
        card = _scf_card(body, text)
        if card is None:
            fallback.append(value)
            continue
        parsed.append((value, card, place))
    for value, card, place in parsed:
        entry = found.setdefault((value, card), [False, False, False, 0])
        entry[0] = entry[0] or place in wfn_places
        entry[1] = entry[1] or value in wfn_cutoffs
        entry[2] = entry[2] or place in used
        entry[3] += 1
    ordered = sorted(found, key=lambda c: (not found[c][0], not found[c][1], not found[c][2], -cutoffs[c[0]],
                                           -found[c][3], c[0], c[1]))
    for value in sorted(set(fallback), key=lambda v: (v not in wfn_cutoffs, -cutoffs[v])):
        ordered += [(value, card) for card in STANDARD_SCF_CARDS if (value, card) not in ordered]
    return ordered or [(LDA_ECUT, VERIFIER_SCF_CARD)]


def bgw_keywords(text: str) -> dict[str, list[str]]:
    keywords: dict[str, list[str]] = {}
    for line in text.splitlines():
        parts = line.split("#", 1)[0].split()
        if parts:
            keywords[parts[0].lower()] = parts[1:]
    return keywords


# ---------------------------------------------------------------- the band table

def parse_band_table(data: bytes, filename: str, report: dict | None = None) -> list[tuple[int, tuple[float, float, float], float, float]]:
    """(band, k, E(MF), E(QP)) per row, as v1.1 read inteqp's table."""
    parsed = []
    inconsistent = 0
    for row_idx, row in enumerate(parse_numeric_table(data, filename), start=1):
        if len(row) < 7:
            raise Fail(f"{filename}: row {row_idx} needs at least seven columns")
        if row[0] != 1 or not row[1].is_integer() or (len(row) >= 8 and abs(row[7] - (row[6] - row[5])) > EQP_TABLE_E_MATCH):
            inconsistent += 1
        parsed.append((int(round(row[1])), (row[2], row[3], row[4]), row[5], row[6]))
    if report is not None:
        report["inconsistent_table_rows"] = inconsistent
    if any(r[0] < 1 for r in parsed):
        raise Fail(f"{filename}: band indices below 1")
    if not any(r[0] == VBM_BAND for r in parsed) or not any(r[0] == CBM_BAND for r in parsed):
        raise Fail(f"{filename}: no rows for bands {VBM_BAND} and {CBM_BAND}")
    return parsed


def reduced_cartesian(point: tuple) -> tuple:
    """Nearest Γ image: fcc reciprocal translations have all-even or all-odd components."""
    images = (tuple(math.remainder(value - parity * GAMMA_X_BOHR, 2 * GAMMA_X_BOHR)
                    for value in point) for parity in (0, 1))
    return min(images, key=lambda image: math.hypot(*image))


def band_metrics(rows: list) -> dict[str, Any]:
    """v1.1's _silicon_band_metrics, with the conduction-band minimum located on Gamma-X and the band edges
    taken from bands 4 and 5 only (the top valence and bottom conduction band at every k-point of an
    inteqp table, so the same edges as v1.1's max/min over all valence/conduction rows for honest silicon
    tables; other rows are not checked away from Gamma and so must not set the gap)."""
    valence = [r for r in rows if r[0] == VBM_BAND]
    conduction = [r for r in rows if r[0] == CBM_BAND]
    mf_vbm = max(valence, key=lambda r: r[2])
    mf_cbm = min(conduction, key=lambda r: r[2])
    qp_vbm = max(valence, key=lambda r: r[3])
    qp_cbm = min(conduction, key=lambda r: r[3])

    def gamma_distance(k):
        return math.hypot(*reduced_cartesian(k))

    def delta_line(k):
        """(distance from the nearest Cartesian axis, position along it in units of |Gamma-X|)."""
        components = sorted(abs(v) for v in reduced_cartesian(k))
        return math.hypot(components[0], components[1]), round(components[2] / GAMMA_X_BOHR, 12)

    dft_perp, dft_frac = delta_line(mf_cbm[1])
    gw_perp, gw_frac = delta_line(qp_cbm[1])
    return {
        "dft_gap_ev": mf_cbm[2] - mf_vbm[2],
        "gw_gap_ev": qp_cbm[3] - qp_vbm[3],
        "gap_opening_ev": (qp_cbm[3] - qp_vbm[3]) - (mf_cbm[2] - mf_vbm[2]),
        "dft_vbm_k": list(mf_vbm[1]),
        "dft_cbm_k": list(mf_cbm[1]),
        "gw_vbm_k": list(qp_vbm[1]),
        "gw_cbm_k": list(qp_cbm[1]),
        "dft_vbm_gamma_distance": gamma_distance(mf_vbm[1]),
        "gw_vbm_gamma_distance": gamma_distance(qp_vbm[1]),
        "dft_cbm_delta_distance": dft_perp,
        "gw_cbm_delta_distance": gw_perp,
        "dft_cbm_gamma_x_fraction": dft_frac,
        "gw_cbm_gamma_x_fraction": gw_frac,
    }


def interval_score(value: float, low: float, high: float, shoulder: float) -> float:
    if low <= value <= high:
        return 1.0
    distance = low - value if value < low else value - high
    return max(0.0, 1.0 - distance / shoulder)


CBM_FRACTION = (0.70, 0.95)


def topology_score(metrics: dict[str, Any], kinds: tuple[str, ...] = ("dft", "gw")) -> float:
    """v1.1's four band-edge terms, the mean over the mean-field ("dft") and quasiparticle ("gw")
    band edges asked for: VBM within 0.08 bohr^-1 of Gamma (0.16 shoulder) and CBM within 0.08 of a
    Cartesian axis, now also at 0.70-0.95 of the way from Gamma to X (honest paths: 0.84-0.86; a
    5x5x5 mesh 0.8) or that term scores 0: v1.1 counted Gamma and X as 'on an axis', so a direct gap
    at Gamma, which silicon does not have, earned full credit."""
    terms = []
    for kind in kinds:
        terms.append(interval_score(metrics[f"{kind}_vbm_gamma_distance"], 0.0, 0.08, 0.16))
        frac = metrics[f"{kind}_cbm_gamma_x_fraction"]
        on_line = interval_score(metrics[f"{kind}_cbm_delta_distance"], 0.0, 0.08, 0.16)
        terms.append(on_line if CBM_FRACTION[0] <= frac <= CBM_FRACTION[1] else 0.0)
    return sum(terms) / len(terms)


# ---------------------------------------------------------------- DFT gate: the verifier's LDA

def _pw_env(work: Path) -> dict[str, str]:
    return {
        "PATH": f"{QE_ROOT}/bin:/usr/bin:/bin",
        "LD_LIBRARY_PATH": f"{QE_ROOT}/lib",
        "OPAL_PREFIX": str(QE_ROOT),
        "HOME": str(work),
        "OMP_NUM_THREADS": "1",
        "OMP_THREAD_LIMIT": "1",
        "OPENBLAS_NUM_THREADS": "1",
        "OPENBLAS_DEFAULT_NUM_THREADS": "1",
        "MKL_NUM_THREADS": "1",
        "OMPI_ALLOW_RUN_AS_ROOT": "1",          # the verifier runs as root; mpirun refuses root without them
        "OMPI_ALLOW_RUN_AS_ROOT_CONFIRM": "1",
    }


def _pw_input(calculation: str, pseudo_dir: Path, kpoints: str, nbnd: int | None = None, ecut: float = LDA_ECUT) -> str:
    nbnd_line = f", nbnd = {nbnd}" if nbnd else ""
    electrons = "  conv_thr = 1.0d-10" + (", diago_full_acc = .true." if calculation != "scf" else "")
    return f"""&control
  calculation = '{calculation}', prefix = 'si', outdir = './tmp', pseudo_dir = '{pseudo_dir}'
/
&system
  ibrav = 0, celldm(1) = {ALAT_BOHR:.10f}, nat = 2, ntyp = 1, ecutwfc = {ecut}{nbnd_line}
/
&electrons
{electrons}
/
ATOMIC_SPECIES
  Si 28.086 Si.UPF
CELL_PARAMETERS alat
  0.0 0.5 0.5
  0.5 0.0 0.5
  0.5 0.5 0.0
ATOMIC_POSITIONS crystal
  Si -0.125 -0.125 -0.125
  Si  0.125  0.125  0.125
{kpoints}
"""


def _mpi(argv: list[str], ranks: int) -> list[str]:
    return argv if ranks <= 1 else [str(QE_ROOT / "bin" / "mpirun"), "-np", str(ranks)] + argv


VERIFIER_RANKS = 4                         # the verifier's CPUs: pw.x, epsilon and Sigma run on four MPI ranks


def _run_pw(work: Path, name: str, text: str, timeout: float | None = None, ranks: int = VERIFIER_RANKS,
            *, path_points: int = 0) -> None:
    """Distribute explicit path points across single-rank pools; QE handles uneven splits."""
    argv = [str(QE_ROOT / "bin" / "pw.x")]
    if path_points >= ranks > 1:
        argv += ["-nk", str(ranks)]
    if timeout is None:
        timeout = min(1800, max(900, 10 * path_points))
    (work / f"{name}.in").write_text(text)
    output = _run_tool(work, name, _mpi(argv + ["-in", f"{name}.in"], ranks), timeout)
    if "JOB DONE" not in output:
        raise RuntimeError(f"the verifier's pw.x {name} run failed:\n{output[-2000:]}")


def verifier_lda(kpoints_bohr: np.ndarray, nbnd: int, pseudo_dir: Path, ecut: float = LDA_ECUT,
                 card: str = VERIFIER_SCF_CARD, later_deadline: float | None = None) -> np.ndarray:
    """The verifier's LDA eigenvalues (eV) at Cartesian k-points given in bohr^-1, (nk, nbnd), its
    density from an SCF run with the K_POINTS `card` at `ecut`."""
    def timeout() -> float | None:
        if later_deadline is None:
            return None
        return min(LATER_SETTING_TIMEOUT, later_deadline - time.monotonic())

    with tempfile.TemporaryDirectory(prefix="silicon-lda-") as tmp:
        work = Path(tmp)
        _run_pw(work, "scf", _pw_input("scf", pseudo_dir, card, ecut=ecut), timeout())
        tpiba = kpoints_bohr / (2 * math.pi / ALAT_BOHR)
        block = "K_POINTS tpiba\n%d\n" % len(tpiba) + "".join(
            f"  {k[0]:.10f} {k[1]:.10f} {k[2]:.10f} 1.0\n" for k in tpiba)
        _run_pw(work, "bands", _pw_input("bands", pseudo_dir, block, nbnd=max(nbnd + 2, 10), ecut=ecut),
                timeout(), path_points=len(tpiba))
        root = ElementTree.parse(work / "tmp" / "si.save" / "data-file-schema.xml").getroot()
        states = root.findall("./output/band_structure/ks_energies")
        if len(states) != len(tpiba):
            raise RuntimeError(f"the verifier's pw.x listed {len(states)} k-points for {len(tpiba)}")
        energies = []
        for state, k in zip(states, tpiba):
            listed = np.array([float(v) for v in state.find("k_point").text.split()])
            if np.max(np.abs(listed - k)) > 1e-6:
                raise RuntimeError(f"the verifier's pw.x reordered the k-points ({listed} for {k})")
            values = np.array([float(v) for v in state.find("eigenvalues").text.split()]) * HARTREE_EV
            energies.append(values[:nbnd])
        return np.array(energies)


def _thin(keys: list, keep: set, limit: int) -> list:
    if len(keys) <= limit:
        return keys
    step = math.ceil(len(keys) / limit)
    return [key for i, key in enumerate(keys) if i % step == 0 or key in keep]


def _lda_deviations(points: list[tuple[int, tuple, float]], keep: set, pseudo_dir: Path, relative: str,
                    what: str, ecut: float = LDA_ECUT, card: str = VERIFIER_SCF_CARD,
                    limit: int = MAX_LDA_KPOINTS, later_deadline: float | None = None) -> dict[str, Any]:
    """Compare (band, Cartesian k in bohr^-1, energy) with the verifier's LDA bands at the same
    k-points and this cutoff: relative to band 4's maximum ("vbm") or after removing the median offset
    ("median", for tables without the VBM, whose absolute energies shift with the cutoff). Returns
    the comparison; _lda_check applies a tolerance."""
    points = [p for p in points if p[0] in LDA_BANDS]
    if not points:
        raise Fail(f"{what}: no bands 1-8")
    order: dict[tuple, int] = {}
    for _, k, _ in points:
        order.setdefault(tuple(round(v, 6) for v in k), len(order))
    far = max(math.sqrt(sum(v * v for v in key)) for key in order)
    if far > MAX_K_BOHR:
        raise Fail(f"{what}: a k-point {far:.2f} bohr^-1 from Gamma (more than {MAX_K_BOHR}): the k columns are not "
                   "inteqp's Cartesian k-points")
    keys = _thin(list(order), keep, limit)
    index = {key: i for i, key in enumerate(keys)}
    started = time.monotonic()
    lda = verifier_lda(np.array(keys), max(p[0] for p in points), pseudo_dir, ecut, card, later_deadline)
    seconds = time.monotonic() - started
    pairs = [(band, index[key], e) for band, k, e in points if (key := tuple(round(v, 6) for v in k)) in index]
    agent = np.array([e for _, _, e in pairs])
    theirs = np.array([lda[i, band - 1] for band, i, _ in pairs])
    if relative == "vbm":
        if not any(band == VBM_BAND for band, _, _ in pairs):
            raise Fail(f"{what}: no band {VBM_BAND}")
        vbm = [j for j, (band, _, _) in enumerate(pairs) if band == VBM_BAND]
        deviation = (agent - agent[vbm].max()) - (theirs - theirs[vbm].max())
    else:
        deviation = agent - theirs
        deviation = deviation - np.median(deviation)
    worst = int(np.argmax(np.abs(deviation)))
    return {
        "k_points_compared": len(keys),
        "rows_compared": len(pairs),
        "seconds": round(seconds, 1),
        "max_abs_deviation_ev": float(abs(deviation[worst])),
        "worst_deviation_ev": float(deviation[worst]),
        "worst_band": pairs[worst][0],
        "worst_k_bohr": list(keys[pairs[worst][1]]),
        "rms_deviation_ev": float(np.sqrt(np.mean(deviation ** 2))),
        "relative_to": relative,
        "ecutwfc_ry": ecut,
        "scf_grid": card_label(card),
        "scf_card": card,
    }


def _lda_check(what: str, rep: dict[str, Any], tolerance: float, against: str) -> None:
    rep["tolerance_ev"] = tolerance
    if rep["max_abs_deviation_ev"] > tolerance:
        raise Fail(f"{what}: band {rep['worst_band']} at k = {rep['worst_k_bohr']} bohr^-1 is "
                   f"{rep['worst_deviation_ev']:+.3f} eV from {against} "
                   f"({'relative to the VBM' if rep['relative_to'] == 'vbm' else 'after a common offset'}; "
                   f"tolerance {tolerance} eV)")


def gamma_x_position(k: tuple[float, float, float]) -> float | None:
    """Where a Cartesian k-point (bohr^-1) lies on a Gamma-X line of the fcc zone: t in [0, 1] (0 at
    Gamma, 1 at X) with k = G + t X for a reciprocal-lattice vector G ((2 pi / a) times integers,
    all even or all odd) and X one of the six (2 pi / a)(+-1, 0, 0), ... points, within
    PATH_POINT_MATCH; None off every such line."""
    m = [v / GAMMA_X_BOHR for v in k]
    tol = PATH_POINT_MATCH / GAMMA_X_BOHR
    for axis in range(3):
        perp = [m[j] for j in range(3) if j != axis]
        near = [round(v) for v in perp]
        if math.hypot(perp[0] - near[0], perp[1] - near[1]) > tol or (near[0] - near[1]) % 2:
            continue
        parity = near[0] % 2
        g = 2 * round((m[axis] - parity) / 2) + parity   # the nearest G component of that parity
        return min(abs(m[axis] - g), 1.0)
    return None


def path_gate(rows: list, report: dict[str, Any]) -> None:
    """bandstructure.dat is a path through Gamma and X: bands 4 and 5 at Gamma, at an X point and at
    MIN_GAMMA_X_POINTS distinct points of the Gamma-X line (endpoints included)."""
    edges: dict[tuple, set] = {}
    for band, k, _, _ in rows:
        if band in (VBM_BAND, CBM_BAND):
            edges.setdefault(tuple(round(v, 6) for v in k), set()).add(band)
    both = [k for k, bands in edges.items() if bands == {VBM_BAND, CBM_BAND}]
    tol = PATH_POINT_MATCH / GAMMA_X_BOHR
    positions = sorted({round(t, 3) for k in both if (t := gamma_x_position(k)) is not None})
    report["k_points_with_bands_4_and_5"] = len(both)
    report["gamma_x_points"] = len(positions)
    has_gamma = bool(positions) and positions[0] <= tol
    has_x = bool(positions) and positions[-1] >= 1.0 - tol
    if not has_gamma or not has_x or len(positions) < MIN_GAMMA_X_POINTS:
        missing = [name for name, ok in (("Gamma", has_gamma), ("X", has_x)) if not ok]
        raise Fail(f"bandstructure.dat: not a path through Gamma and X: bands {VBM_BAND} and {CBM_BAND} at "
                   f"{len(positions)} distinct points of the Gamma-X line (at least {MIN_GAMMA_X_POINTS})"
                   + (f", none at {' or '.join(missing)}" if missing else "")
                   + f"; {len(both)} k-points in all")


def _tight_lda(points: list, keep: set, pseudo_dir: Path, relative: str, what: str, settings: list[tuple[float, str]],
               tolerance: float, limit: int, report: dict[str, Any], reuse: dict[str, Any] | None = None) -> tuple[float, str]:
    """The tight comparison at the delivered SCF settings: the first (scf_settings' production setting),
    then the others cheapest first (settings_cost) for TIGHT_TIME_LIMIT seconds after it. The first that holds
    within `tolerance` is the agent's own calculation and is returned; a setting whose pw.x fails or runs
    past its time (path-scaled for the first, LATER_SETTING_TIMEOUT after) counts as not tried; Fail if none
    holds."""
    tried = report["settings_tried"] = []
    skipped = report["settings_not_tried"] = []
    order = settings[:1] + sorted(settings[1:], key=lambda s: (settings_cost(*s), settings.index(s)))
    started = 0.0                          # when the first setting's comparison ended
    for i, (ecut, card) in enumerate(order):
        first = i == 0
        if i == 1:
            started = time.monotonic()
        left = TIGHT_TIME_LIMIT - (time.monotonic() - started) if i else TIGHT_TIME_LIMIT
        if not first and left < 30:
            skipped.append({"ecutwfc_ry": ecut, "scf_grid": card_label(card), "why": f"past {TIGHT_TIME_LIMIT} s"})
            continue
        if reuse is not None and (ecut, card) == (reuse["ecutwfc_ry"], reuse["scf_card"]):
            rep = reuse
        else:
            try:
                rep = _lda_deviations(points, keep, pseudo_dir, relative, what, ecut, card, limit,
                                      None if first else started + TIGHT_TIME_LIMIT)
            except subprocess.TimeoutExpired as exc:
                skipped.append({"ecutwfc_ry": ecut, "scf_grid": card_label(card),
                                "why": f"pw.x {exc.cmd[-1]} past {exc.timeout:g} s"})
                continue
            except RuntimeError as exc:
                skipped.append({"ecutwfc_ry": ecut, "scf_grid": card_label(card), "why": str(exc).splitlines()[0][:160]})
                continue
        tried.append({k: rep[k] for k in ("ecutwfc_ry", "scf_grid", "max_abs_deviation_ev", "worst_band", "worst_k_bohr")})
        if rep["max_abs_deviation_ev"] <= tolerance:
            report["matched"] = rep
            return ecut, card
    if not tried:
        raise Fail(f"{what}: the verifier's pw.x ran at none of the delivered SCF settings ({len(skipped)} not tried: "
                   + "; ".join(f"{s['ecutwfc_ry']:g} Ry {s['scf_grid']}: {s['why']}" for s in skipped[:3]) + ")")
    best = min(tried, key=lambda r: r["max_abs_deviation_ev"])
    raise Fail(f"{what}: band {best['worst_band']} at k = {best['worst_k_bohr']} bohr^-1 is {best['max_abs_deviation_ev']:.3f} "
               f"eV from the verifier's LDA bands at the closest of the delivered SCF settings ({best['ecutwfc_ry']:g} Ry, "
               f"{best['scf_grid']}; {len(tried)} tried, {len(skipped)} not; "
               f"{'relative to the VBM' if relative == 'vbm' else 'after a common offset'}; tolerance {tolerance} eV)")


def dft_gate(rows: list, metrics: dict[str, Any], pseudo_dir: Path, report: dict[str, Any],
             settings: list[tuple[float, str]] | None = None) -> tuple[float, str]:
    """A path through Gamma and X whose E(MF) is a converged LDA calculation (the verifier's bands at
    25 Ry and a 6x6x6 shifted SCF grid within LDA_MATCH) and the agent's own: within LDA_AGENT_MATCH
    of the verifier's bands at one of the delivered SCF settings (scf_settings). Returns that setting."""
    keep = {tuple(round(v, 6) for v in metrics[name]) for name in ("dft_vbm_k", "dft_cbm_k", "gw_vbm_k", "gw_cbm_k")}
    keep |= {tuple(round(v, 6) for v in r[1]) for r in rows if table_gamma(r[1])}
    path_gate(rows, report)
    points = [(r[0], r[1], r[2]) for r in rows]
    try:
        guard = report["lda_reference"] = _lda_deviations(points, keep, pseudo_dir, "vbm", "bandstructure.dat")
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(f"verifier LDA reference at {LDA_ECUT:g} Ry: pw.x {exc.cmd[-1]} timed out after "
                           f"{exc.timeout:g} s; no DFT comparison was made") from exc
    except RuntimeError as exc:
        raise Fail(f"bandstructure.dat: the verifier's LDA run at {LDA_ECUT:g} Ry at the table's k-points did not finish "
                   f"({str(exc).splitlines()[0][:160]})") from exc
    _lda_check("bandstructure.dat", guard, LDA_MATCH,
               f"the LDA bands of the staged structure at {LDA_ECUT:g} Ry and a 6x6x6 shifted SCF grid")
    return _tight_lda(points, keep, pseudo_dir, "vbm", "bandstructure.dat", settings or [(LDA_ECUT, VERIFIER_SCF_CARD)],
                      LDA_AGENT_MATCH, MAX_TIGHT_KPOINTS, report.setdefault("lda_agent", {}), reuse=guard)


def fine_grid_lda_gate(fine: dict, decks_: dict[str, str], pseudo_dir: Path, report: dict[str, Any],
                       settings: list[tuple[float, str]] | None = None) -> tuple[float, str]:
    """The mean-field energies of eqp.dat/eqp_q.dat ({(file, k, spin, band): (E_MF, E_QP)}, k in
    crystal coordinates of the agent's cell, mapped exactly onto the verifier's with crystal_map)
    against the verifier's LDA at the same k-points, within FINE_LDA_MATCH after a common offset at
    one of the delivered SCF settings."""
    matrix = crystal_map(decks_)
    points = [(band, tuple(float(v) for v in (np.array(k) @ matrix) @ VERIFIER_BASIS), emf)
              for (_, k, spin, band), (emf, _) in fine.items() if spin == 1]
    return _tight_lda(points, set(), pseudo_dir, "median", "eqp.dat/eqp_q.dat", settings or [(LDA_ECUT, VERIFIER_SCF_CARD)],
                      FINE_LDA_MATCH, MAX_LDA_KPOINTS, report)


# ---------------------------------------------------------------- Sigma

KPoint = tuple[float, float, float]


def parse_eqp(data: bytes, filename: str) -> dict[KPoint, dict[tuple[int, int], tuple[float, float]]]:
    """BerkeleyGW eqp0.dat/eqp1.dat (and inteqp's eqp.dat): 'kx ky kz n', then n rows
    'spin band Emf Eqp' (a full-frequency Sigma adds Im Eqp, which is ignored)."""
    rows = parse_numeric_table(data, filename)
    kpoints: dict[KPoint, dict[tuple[int, int], tuple[float, float]]] = {}
    index = 0
    while index < len(rows):
        header = rows[index]
        if len(header) != 4 or header[3] != int(header[3]) or header[3] <= 0:
            raise Fail(f"{filename}: malformed k-point header at numeric row {index + 1}")
        count = int(header[3])
        if index + count >= len(rows):
            raise Fail(f"{filename}: truncated k-point block at numeric row {index + 1}")
        bands = kpoints.setdefault((header[0], header[1], header[2]), {})
        for row in rows[index + 1: index + 1 + count]:
            if len(row) not in (4, 5):
                raise Fail(f"{filename}: malformed quasiparticle row")
            bands[(int(round(row[0])), int(round(row[1])))] = (row[2], row[3])
        index += count + 1
    return kpoints


_K_LINE = re.compile(r"^\s*k\s*=\s*(\S+)\s+(\S+)\s+(\S+)\s+ik\s*=\s*\d+\s+spin\s*=\s*(\d+)")
# Columns of the diagonal table after 'n': GW (Sigma/write_result_hp.f90) by name; full frequency
# (write_result_dyn_hp.f90, 'Re ...' headers) by position, its imaginary parts on the next line.
_FF_COLUMNS = ("Emf", "Eo", "X", "SX-X", "CH", "Sig", "Cor", "Vxc", "Eqp0", "Eqp1")


def parse_sigma_hp(text: str) -> list[tuple[KPoint, int, dict[int, dict[str, float]]]]:
    """The diagonal blocks of a sigma_hp.log: (k, spin, {band: {column: value}})."""
    blocks: list[tuple[KPoint, int, dict[int, dict[str, float]]]] = []
    columns: list[str] | None = None
    current: dict[int, dict[str, float]] | None = None
    for line in text.splitlines():
        match = _K_LINE.match(line)
        if match:
            try:
                k = (float(match[1]), float(match[2]), float(match[3]))
            except ValueError:
                current = columns = None
                continue
            current = {}
            blocks.append((k, int(match[4]), current))
            columns = None
            continue
        tokens = line.split()
        if not tokens:
            continue
        if tokens[0] == "n" and "Emf" in tokens:
            if current:
                # A second table after one k-point's: not this k-point's. Sigma's stdout prints
                # 3-decimal "Unsymmetrized values" tables with no k line; a log that also holds
                # the stdout (sigma.x > sigma_hp.log) must not overwrite the block above.
                current = None
                columns = None
                continue
            if "Re" in tokens:
                columns = list(_FF_COLUMNS)
                if "KIH" in tokens:
                    columns[7] = "KIH"
            else:
                columns = tokens[1:]
            continue
        if tokens[0] == "n" or current is None or columns is None:
            columns = None if tokens[0] == "n" else columns
            continue
        try:
            band = int(tokens[0])
            values = [float(t) for t in tokens[1: 1 + len(columns)]]
        except ValueError:
            continue  # the imaginary-part line of a full-frequency table, or other text
        if len(values) == len(columns) and all(math.isfinite(v) for v in values):
            current[band] = dict(zip(columns, values))
    return [block for block in blocks if block[2]]


def sigma_identity_errors(row: dict[str, float]) -> list[str]:
    missing = [c for c in ("Emf", "Sig", "Eqp0") if c not in row]
    if missing:
        # Every diagonal table Sigma writes to sigma_hp.log has them; the stdout's
        # "Symmetrized values" table (no Sig) is not one.
        return [f"no {'/'.join(missing)} column"]
    errors = []
    if all(c in row for c in ("X", "SX-X", "CH", "Sig")) and \
            abs(row["X"] + row["SX-X"] + row["CH"] - row["Sig"]) > SIGMA_LOG_MATCH:
        errors.append("Sig != X + SX-X + CH")
    if "Vxc" in row and abs(row["Emf"] - row["Vxc"] + row["Sig"] - row["Eqp0"]) > SIGMA_LOG_MATCH:
        errors.append("Eqp0 != Emf - Vxc + Sig")
    if "KIH" in row and abs(row["KIH"] + row["Sig"] - row["Eqp0"]) > SIGMA_LOG_MATCH:
        errors.append("Eqp0 != KIH + Sig")
    if all(c in row for c in ("Znk", "Eo", "Eqp1")) and \
            abs(row["Eo"] + row["Znk"] * (row["Eqp0"] - row["Eo"]) - row["Eqp1"]) > SIGMA_LOG_MATCH:
        errors.append("Eqp1 != Eo + Znk (Eqp0 - Eo)")
    if not any(c in row for c in ("Vxc", "KIH")):
        errors.append("no Vxc or KIH column")
    return errors


def sigma_logs(output: Path) -> list[tuple[str, KPoint, int, dict[int, dict[str, float]]]]:
    blocks = []
    for path in candidates(output, "sigma_hp*.log", ("sigma_hp.log",)):
        if path.stat().st_size > MAX_LOG_BYTES:
            continue
        for k, spin, rows in parse_sigma_hp(path.read_bytes().decode("utf-8", "replace")):
            blocks.append((path.name, k, spin, rows))
    return blocks


def sigma_log_header(text: str) -> dict[str, list[str]]:
    """The settings Sigma writes at the top of sigma_hp.log (Sigma/sigma_main.f90): frequency_dependence,
    band_index, sigma_matrix, finite_difference_form and finite_difference_spacing (number_bands and the
    cutoffs are not recorded)."""
    header: dict[str, list[str]] = {}
    for line in text.splitlines():
        if _K_LINE.match(line):
            break
        parts = line.split()
        if parts and parts[0] in ("frequency_dependence", "band_index", "sigma_matrix", "finite_difference_form",
                                  "finite_difference_spacing"):
            header[parts[0]] = parts[1:]
    return header


def sigma_log_headers(output: Path) -> dict[str, dict[str, list[str]]]:
    return {path.name: sigma_log_header(path.read_bytes().decode("utf-8", "replace"))
            for path in candidates(output, "sigma_hp*.log", ("sigma_hp.log",)) if path.stat().st_size <= MAX_LOG_BYTES}


def _same_k(a: KPoint, b: KPoint) -> bool:
    return max(abs(x - y) for x, y in zip(a, b)) <= K_COORD_MATCH


def _band_range(header: dict[str, list[str]]) -> tuple[int, int] | None:
    try:
        return int(header["band_index"][0]), int(header["band_index"][1])
    except (KeyError, IndexError, ValueError):
        return None


def _log_blocks_for(eqp_kpoints: dict, logs: list, headers: dict[str, dict] | None = None, column: str = "Eqp1"
                    ) -> tuple[list[str], dict[KPoint, dict], dict[KPoint, str]]:
    """Problems with an eqp file against the delivered sigma_hp logs for one quasiparticle column (Eqp1 for
    eqp1.dat, Eqp0 for eqp0.dat; empty: it is Sigma's), the matching log block of each of its k-points and
    the log it came from. Silicon here is spin-unpolarised: every row is spin 1 (sigma_chain rejects any
    other). A block with rows outside its log's band_index range (the header Sigma writes) does not count:
    Sigma writes no such rows."""
    if not logs:
        return ["no sigma_hp.log"], {}, {}
    headers = headers or {}
    problems, matched, sources = [], {}, {}
    for k, bands in eqp_kpoints.items():
        blocks = [(name, rows) for name, lk, lspin, rows in logs if lspin == 1 and _same_k(k, lk)]
        if not blocks:
            problems.append(f"k-point {k} is in no sigma_hp log")
            continue
        bad: list[int] = []
        identity: list[str] = []
        for name, rows in blocks:
            span = _band_range(headers.get(name, {}))
            if span and any(not span[0] <= band <= span[1] for band in rows):
                identity = [f"rows outside its band_index {span[0]}-{span[1]} ({name})"]
                continue
            bad = [band for (_, band), (emf, eqp) in bands.items() if (row := rows.get(band)) is None
                   or abs(row["Emf"] - emf) > SIGMA_LOG_MATCH or abs(row.get(column, math.inf) - eqp) > SIGMA_LOG_MATCH]
            identity = sorted({e for row in rows.values() for e in sigma_identity_errors(row)})
            if not bad and not identity:
                matched[k] = rows
                sources[k] = name
                break
        else:
            problems.append(f"k-point {k}: bands {bad} differ from sigma_hp.log's Emf and {column}" if bad
                            else f"k-point {k}: sigma_hp.log breaks {identity}")
    return problems, matched, sources


def load_gamma_reference(path: Path) -> dict[str, Any]:
    data = json.loads(path.read_text())
    return {"vxc": {int(n): v for n, v in data["vxc_ev"].items()},
            "x": {int(grid): {int(n): v for n, v in values.items()} for grid, values in data["x_ev"].items()}}


def gamma_x_vxc(rows: dict[int, dict[str, float]], reference: dict[str, Any], grids: tuple[int, ...]) -> dict[str, Any]:
    """X at Gamma (bands 1-8 the log lists) against the verifier's for the coarse grids `grids`, and
    Vxc where the log has it (a use_kihdat run prints KIH instead)."""
    bands = [n for n in range(1, 9) if n in rows and "X" in rows[n]]
    result: dict[str, Any] = {"bands": bands}
    if VBM_BAND not in bands or CBM_BAND not in bands:
        result["problem"] = f"the Gamma block has no X for bands {VBM_BAND} and {CBM_BAND}"
        return result
    vxc_bands = [n for n in bands if "Vxc" in rows[n]]
    vxc_dev = max((abs(rows[n]["Vxc"] - reference["vxc"][n]) for n in vxc_bands), default=0.0)
    x_dev = {grid: max(abs(rows[n]["X"] - reference["x"][grid][n]) for n in bands) for grid in grids}
    grid = min(x_dev, key=x_dev.get)
    result.update(vxc_compared=bool(vxc_bands), vxc_max_deviation_ev=vxc_dev, x_closest_grid=f"{grid}x{grid}x{grid}",
                  x_max_deviation_ev=x_dev[grid])
    if vxc_dev > GAMMA_X_VXC_MATCH:
        result["problem"] = f"Vxc at Gamma is {vxc_dev:.3f} eV from the verifier's (tolerance {GAMMA_X_VXC_MATCH} eV)"
    elif x_dev[grid] > GAMMA_X_VXC_MATCH:
        result["problem"] = (f"the bare exchange X at Gamma is {x_dev[grid]:.3f} eV from the verifier's for every "
                             f"accepted coarse grid ({', '.join(f'{g}x{g}x{g}' for g in grids)}; closest "
                             f"{grid}x{grid}x{grid}; tolerance {GAMMA_X_VXC_MATCH} eV)")
    return result


def gamma_corrections(eqp_kpoints: dict, *, periodic: bool = False) -> dict[int, float] | None:
    for k, bands in eqp_kpoints.items():
        if max(abs(v - round(v) if periodic else v) for v in k) <= K_COORD_MATCH:
            return {band: eqp - emf for (spin, band), (emf, eqp) in bands.items() if spin == 1}
    return None


def _first_failure(reports: list[dict[str, Any]], what: str) -> Fail:
    first = reports[0]["problems"]
    more = f"; and {len(first) - 3} more" if len(first) > 3 else ""
    return Fail(f"{what} ({reports[0]['file']}): " + "; ".join(first[:3]) + more)


def sigma_chain(output: Path, report: dict[str, Any]) -> list[dict[str, Any]]:
    """Sigma's own files: the eqp files (eqp1.dat, eqp0.dat) whose every row is a row of a delivered
    sigma_hp log block that meets Sigma's identities, every row from the same quasiparticle column (Eqp1 or
    Eqp0) and spin 1 only (a log or eqp file with another spin fails). Returns them as {"file", "kpoints",
    "gamma_rows", "blocks"} (the log block at Gamma, if listed, and at every k-point); Fail if there is
    none."""
    logs = sigma_logs(output)
    report["sigma_hp_logs"] = sorted({name for name, *_ in logs})
    if spins := sorted({(name, spin) for name, _, spin, _ in logs if spin != 1}):
        raise Fail(f"{spins[0][0]} holds spin-{spins[0][1]} blocks: this silicon run is spin-unpolarised (nspin 1), "
                   "so Sigma writes spin 1 only")
    headers = sigma_log_headers(output)
    report["sigma_hp_headers"] = headers
    files = candidates(output, "eqp[01]*.dat", ("eqp1.dat", "eqp0.dat"))
    if not files:
        raise Fail("no eqp1.dat or eqp0.dat (Sigma's quasiparticle energies)")
    reports = report["eqp_files"] = []
    valid = []
    for path in files:
        rep: dict[str, Any] = {"file": path.name}
        reports.append(rep)
        try:
            kpoints = parse_eqp(path.read_bytes(), path.name)
        except Fail as exc:
            rep["problems"] = [str(exc)]
            continue
        rep["k_points"] = len(kpoints)
        if spins := sorted({spin for bands in kpoints.values() for spin, _ in bands if spin != 1}):
            rep["problems"] = [f"spin-{spins[0]} rows: this silicon run is spin-unpolarised (nspin 1)"]
            continue
        # one quasiparticle column for the whole file, as Sigma writes it: Eqp1 (eqp1.dat) or Eqp0 (eqp0.dat)
        for column in ("Eqp1", "Eqp0"):
            problems, matched, sources = _log_blocks_for(kpoints, logs, headers, column)
            if not problems:
                break
            rep.setdefault("column_problems", {})[column] = problems
        tried = rep.get("column_problems", {})
        if not problems or tried.get("Eqp1") == tried.get("Eqp0"):
            rep["problems"] = problems
        else:
            rep["problems"] = ["no single quasiparticle column of sigma_hp.log holds every row (Eqp1: "
                               + "; ".join(tried["Eqp1"][:2]) + "; Eqp0: " + "; ".join(tried["Eqp0"][:2]) + ")"]
        if not rep["problems"]:
            rep["column"] = column
            gamma = next((k for k in matched if max(abs(v) for v in k) <= K_COORD_MATCH), None)
            rep["logs"] = sorted(set(sources.values()))
            valid.append({"file": path.name, "kpoints": kpoints, "gamma_rows": matched.get(gamma) if gamma else None,
                          "blocks": matched, "header": headers.get(sources.get(gamma, ""), {}), "report": rep})
    if not valid:
        raise _first_failure(reports, "Sigma evidence")
    return valid


def table_gamma(point: tuple) -> bool:
    return max(map(abs, reduced_cartesian(point))) <= GAMMA_TABLE_MATCH


def _gamma_table_corrections(band_rows: list) -> dict[int, list[float]] | None:
    at_gamma = [r for r in band_rows if table_gamma(r[1])]
    if not at_gamma:
        return None
    corrections: dict[int, list[float]] = {}
    for band, _, emf, eqp in at_gamma:
        corrections.setdefault(band, []).append(eqp - emf)
    return corrections


def sigma_gamma(valid: list[dict[str, Any]], inteqp_eqp: dict | None, band_rows: list | None,
                reference: dict[str, Any], grids: tuple[int, ...]) -> list[dict[str, Any]]:
    """The Gamma checks on Sigma's files from sigma_chain: Gamma with bands 4 and 5, X (and Vxc)
    at Gamma against the verifier's for the coarse grids `grids`, and the QP correction at Gamma of
    inteqp's eqp.dat and of the band table (each when given) equal to the eqp file's. Returns the
    passing entries; Fail if there is none."""
    passing = []
    for sig in valid:
        rep, problems = sig["report"], []
        corrections = gamma_corrections(sig["kpoints"])
        if corrections is None or VBM_BAND not in corrections or CBM_BAND not in corrections \
                or sig["gamma_rows"] is None:
            problems.append(f"no Gamma point with bands {VBM_BAND} and {CBM_BAND}")
        else:
            xv = rep["gamma_x_vxc"] = gamma_x_vxc(sig["gamma_rows"], reference, grids)
            if "problem" in xv:
                problems.append(xv["problem"])
            rep["gamma_correction_ev"] = {str(n): corrections[n] for n in sorted(corrections)}
            others = []
            if inteqp_eqp is not None:
                theirs = gamma_corrections(inteqp_eqp, periodic=True)
                others.append(("eqp.dat (inteqp)", None if theirs is None else {n: [v] for n, v in theirs.items()}))
            if band_rows is not None:
                others.append(("bandstructure.dat", _gamma_table_corrections(band_rows)))
            for name, theirs in others:
                if theirs is None:
                    problems.append(f"{name} has no Gamma point")
                    continue
                common = sorted(set(theirs) & set(corrections))
                if VBM_BAND not in common or CBM_BAND not in common:
                    problems.append(f"{name}: no bands {VBM_BAND} and {CBM_BAND} at Gamma")
                    continue
                dev = max(abs(value - corrections[n]) for n in common for value in theirs[n])
                rep[f"gamma_correction_deviation_{name.split()[0]}_ev"] = dev
                if dev > GAMMA_QP_MATCH:
                    problems.append(f"{name}: the quasiparticle correction at Gamma differs from {sig['file']}'s by "
                                    f"{dev:.3f} eV (tolerance {GAMMA_QP_MATCH} eV)")
        rep["gamma_problems"] = problems
        if not problems:
            passing.append(sig)
    if passing:
        return passing
    first = valid[0]["report"]
    return_fail = {"file": first["file"], "problems": first["gamma_problems"]}
    raise _first_failure([return_fail], "Sigma at Gamma")


# ---------------------------------------------------------------- QP corrections away from Gamma

VERIFIER_CELL = ALAT_BOHR * np.array([[0.0, 0.5, 0.5], [0.5, 0.0, 0.5], [0.5, 0.5, 0.0]])
VERIFIER_BASIS = 2 * math.pi * np.linalg.inv(VERIFIER_CELL).T


def _coarse_grid(crystal: np.ndarray) -> int | None:
    """The smallest N for which every k-point (crystal coordinates) lies on the unshifted N^3 grid."""
    for n in range(1, 17):
        if np.all(np.abs(crystal * n - np.round(crystal * n)) < 1e-4):
            return n
    return None


def _run_tool(work: Path, name: str, argv: list[str], timeout: float = 600) -> str:
    timeout = min(timeout, time_left())
    if timeout <= 0:
        raise subprocess.TimeoutExpired(argv, 0)
    with open(work / f"{name}.out", "w") as out:
        result = subprocess.run(argv, cwd=work, env=_pw_env(work), stdout=out, stderr=subprocess.STDOUT,
                                stdin=subprocess.DEVNULL, timeout=timeout)
    text = (work / f"{name}.out").read_text(errors="replace")
    if result.returncode != 0:
        raise RuntimeError(f"{name} failed:\n{text[-1500:]}")
    return text


def _pw2bgw(work: Path, wfn: str, grid: int | None) -> None:
    kgrid = (f"wfng_kgrid = .true., wfng_nk1 = {grid}, wfng_nk2 = {grid}, wfng_nk3 = {grid}, "
             "wfng_dk1 = 0.0, wfng_dk2 = 0.0, wfng_dk3 = 0.0" if grid else "wfng_kgrid = .false.")
    (work / f"{wfn}.pw2bgw.in").write_text(
        f"&input_pw2bgw\n  prefix = 'si', outdir = './tmp', real_or_complex = 2\n"
        f"  wfng_flag = .true., wfng_file = '{wfn}', {kgrid}\n/\n")
    _run_tool(work, f"{wfn}.pw2bgw", [str(QE_ROOT / "bin" / "pw2bgw.x"), "-in", f"{wfn}.pw2bgw.in"])
    (work / "tmp" / wfn).rename(work / wfn)


_CUBIC_OPS = [np.array(m, float) for m in
               {tuple(tuple(sign[i] * (1 if perm[i] == j else 0) for j in range(3)) for i in range(3))
                for perm in itertools.permutations(range(3))
                for sign in itertools.product((1, -1), repeat=3)}]


def _grid_classes(points: np.ndarray, n: int) -> set[tuple]:
    """The symmetry classes (the 48 operations of the cubic point group, time reversal included) of
    points in the verifier's crystal coordinates on the unshifted n x n x n grid."""
    unit = VERIFIER_BASIS / (2 * math.pi / ALAT_BOHR)
    classes = set()
    for k in points:
        cart = k @ unit
        images = [tuple(int(v) % n for v in np.round(((cart @ op) @ np.linalg.inv(unit)) * n)) for op in _CUBIC_OPS]
        classes.add(min(images))
    return classes


@lru_cache(maxsize=8)
def _full_grid_classes(grid: int) -> set[tuple]:
    points = np.array(list(itertools.product(range(grid), repeat=3)), float) / grid
    return _grid_classes(points, grid)


def sigma_grid_gate(valid: list[dict[str, Any]], decks_: dict[str, str], report: dict[str, Any]) -> list[dict[str, Any]]:
    """Sigma's k-points form a coarse grid inteqp interpolates from: an unshifted n x n x n grid with
    n >= MIN_SIGMA_GRID (in the eqp file's own crystal coordinates) whose every symmetry-inequivalent
    point is listed. A Sigma at Gamma only (inteqp warns 'Insufficient points to perform linear
    interpolation') is rejected here, not by chance in the interpolation check. Returns the passing
    eqp files; Fail if there is none."""
    matrix = crystal_map(decks_)
    passing, problems = [], []
    for sig in valid:
        own = np.array(list(sig["kpoints"]))
        n = _coarse_grid(own)
        if n is None or n < MIN_SIGMA_GRID:
            problems.append(f"{sig['file']}'s {len(own)} k-point(s) are "
                            + ("not an unshifted grid" if n is None else f"a {n}x{n}x{n} grid")
                            + f": Sigma needs a coarse grid of at least {MIN_SIGMA_GRID}x{MIN_SIGMA_GRID}x"
                            f"{MIN_SIGMA_GRID} for inteqp to interpolate from (a Gamma-only Sigma is not enough)")
            continue
        missing = _full_grid_classes(n) - _grid_classes(own @ matrix, n)
        sig["report"]["sigma_grid"] = {"n": n, "k_points": len(own), "missing_classes": len(missing)}
        if missing:
            problems.append(f"{sig['file']} lists {len(own)} k-points of a {n}x{n}x{n} grid but misses {len(missing)} of "
                            "its symmetry-inequivalent points, so inteqp cannot interpolate from it")
            continue
        passing.append(sig)
    report["sigma_grid_problems"] = problems
    if not passing:
        raise Fail("Sigma's coarse grid: " + problems[0])
    return passing


def _inteqp_scheme(text: str) -> tuple[str, ...]:
    """The interpolation-scheme keywords of an inteqp input, in file order (a repeated one at its last
    place, as the last setting read wins)."""
    found: list[str] = []
    for line in text.splitlines():
        parts = line.split("#", 1)[0].split()
        if parts and parts[0].lower() in INTEQP_SCHEME_KEYWORDS:
            word = parts[0].lower()
            found = [w for w in found if w != word] + [word]
    return tuple(found)


ABSORPTION_ONLY_KEYWORDS = ("diagonalization", "haydock", "lanczos", "use_velocity", "use_momentum", "use_dos",
                            "energy_resolution", "number_eigenvalues", "eqp_co_corrections", "eqp_corrections",
                            "noeh_only", "full_bse", "gaussian_broadening", "lorentzian_broadening")


def is_inteqp_deck(name: str, text: str) -> bool:
    """An inteqp input, by its content: inteqp's coarse and fine band counts (number_val_bands_coarse,
    number_cond_bands_coarse, number_val_bands_fine, number_cond_bands_fine) and none of absorption's own
    keywords (an absorption input carries the same band counts), whatever the file is called."""
    keywords = bgw_keywords(text)
    return (all(k in keywords for k in ("number_val_bands_coarse", "number_cond_bands_coarse"))
            and any(k in keywords for k in ("number_val_bands_fine", "number_cond_bands_fine"))
            and not any(k in keywords for k in ABSORPTION_ONLY_KEYWORDS)
            and "absorption" not in Path(name).name.lower() and not is_pw_input(text))


def _inteqp_bands(decks_: dict[str, str]) -> list[tuple[int, int, tuple[str, ...]]]:
    """The distinct (number_val_bands_coarse, number_cond_bands_coarse, scheme keywords) of the delivered
    inteqp inputs (is_inteqp_deck), the setting most of them share first."""
    counts: dict[tuple[int, int, tuple[str, ...]], int] = {}
    for name, text in decks_.items():
        if is_inteqp_deck(name, text):
            keywords = bgw_keywords(text)
            try:
                setting = (int(keywords["number_val_bands_coarse"][0]), int(keywords["number_cond_bands_coarse"][0]),
                           _inteqp_scheme(text))
            except (KeyError, IndexError, ValueError):
                continue
            if not (1 <= setting[0] <= VBM_BAND and 1 <= setting[1] <= MAX_INTEQP_COND_BANDS):
                continue   # silicon has 4 valence bands; more conduction bands than a Sigma run lists cannot be inteqp's
            counts[setting] = counts.get(setting, 0) + 1
    return sorted(counts, key=lambda c: (-counts[c], c))


def verifier_qp_interpolation(eqp_kpoints: dict, matrix: np.ndarray, keys: list[tuple],
                              candidates: list[tuple[int, int, tuple[str, ...]]], pseudo_dir: Path,
                              setting: tuple[float, str]) -> dict[tuple, dict[tuple, dict[int, float]]]:
    """inteqp run by the verifier: the delivered eqp file's corrections interpolated with the verifier's
    own LDA wavefunctions (at the agent's SCF setting) onto the band table's k-points (Cartesian
    bohr^-1). The eqp file's coarse grid is found in its own crystal coordinates, mapped exactly onto the
    verifier's cell with crystal_map's integer matrix and snapped onto the grid. Returns, for each
    (valence, conduction coarse band count, scheme keywords) candidate, {table key: {band: E_QP - E_MF}}."""
    ecut, scf_card = setting
    ks = list(eqp_kpoints)
    own = np.array(ks)
    grid = _coarse_grid(own)
    if grid is None:
        raise Fail("the eqp file's k-points are not an unshifted coarse grid inteqp can interpolate from")
    crystal = np.round((own @ matrix) * grid) / grid
    top = max(nc for _, nc, _ in candidates)
    results: dict[tuple, dict[tuple, dict[int, float]]] = {}
    with tempfile.TemporaryDirectory(prefix="silicon-inteqp-") as tmp:
        work = Path(tmp)
        _run_pw(work, "scf", _pw_input("scf", pseudo_dir, scf_card, ecut=ecut))
        block = "K_POINTS crystal\n%d\n" % len(crystal) + "".join(f"  {k[0]:.10f} {k[1]:.10f} {k[2]:.10f} 1.0\n" for k in crystal)
        nbnd = VBM_BAND + top + 2   # every band up to the highest conduction band used, and a margin
        _run_pw(work, "coarse", _pw_input("bands", pseudo_dir, block, nbnd=nbnd, ecut=ecut))
        root = ElementTree.parse(work / "tmp" / "si.save" / "data-file-schema.xml").getroot()
        # inteqp requires eqp_co.dat's E_MF to be WFN_co's own: the verifier's energies (BerkeleyGW's
        # Rydberg), each with the eqp file's correction
        mf = [[float(v) * 2 * BGW_RYD_EV for v in state.find("eigenvalues").text.split()]
              for state in root.findall("./output/band_structure/ks_energies")]
        if len(mf) != len(ks):
            raise RuntimeError(f"the verifier's pw.x listed {len(mf)} coarse k-points for {len(ks)}")
        _pw2bgw(work, "WFN_co", grid)
        fine = np.array(keys) @ np.linalg.inv(VERIFIER_BASIS)
        block = "K_POINTS crystal\n%d\n" % len(fine) + "".join(f"  {k[0]:.10f} {k[1]:.10f} {k[2]:.10f} 1.0\n" for k in fine)
        _run_pw(work, "fine", _pw_input("bands", pseudo_dir, block, nbnd=10, ecut=ecut), path_points=len(fine))
        _pw2bgw(work, "WFN_fi", None)
        lines = []
        for k, c, energies in zip(ks, crystal, mf):
            bands = sorted((b, e) for (spin, b), e in eqp_kpoints[k].items() if spin == 1 and b <= nbnd)
            lines.append(f"  {c[0]:.9f}  {c[1]:.9f}  {c[2]:.9f}  {len(bands)}")
            lines += [f"  1  {b}  {energies[b - 1]:.9f}  {energies[b - 1] + eqp - emf:.9f}" for b, (emf, eqp) in bands]
        (work / "eqp_co.dat").write_text("\n".join(lines) + "\n")
        symmetry = "no_symmetries_coarse_grid" if len(ks) == grid ** 3 else "use_symmetries_coarse_grid"
        for nv, nc, scheme in candidates:
            (work / "inteqp.inp").write_text(
                f"number_val_bands_coarse {nv}\nnumber_cond_bands_coarse {nc}\nnumber_val_bands_fine {min(nv, 4)}\n"
                f"number_cond_bands_fine {min(nc, 4)}\n{symmetry}\nno_symmetries_fine_grid\ndegeneracy_check_override\n"
                + "".join(f"{word}\n" for word in scheme))
            try:
                _run_tool(work, "inteqp", [str(BGW_BIN / "inteqp.cplx.x")])
            except RuntimeError as exc:
                raise Fail(f"inteqp could not interpolate the eqp file ({str(exc)[-300:].strip()})") from exc
            rows = parse_band_table((work / "bandstructure.dat").read_bytes(), "verifier bandstructure.dat")
            result: dict[tuple, dict[int, float]] = {}
            for band, k, emf, eqp in rows:
                key = min(keys, key=lambda q: max(abs(a - b) for a, b in zip(q, k)))
                if max(abs(a - b) for a, b in zip(key, k)) <= 1e-3:
                    result.setdefault(key, {})[band] = eqp - emf
            results[(nv, nc, scheme)] = result
    return results


def qp_interpolation_gate(valid: list[dict[str, Any]], band_rows: list, decks_: dict[str, str], pseudo_dir: Path,
                          report: dict[str, Any], setting: tuple[float, str] = (LDA_ECUT, VERIFIER_SCF_CARD)) -> None:
    """The band table's QP corrections E(QP) - E(MF) of bands 4 and 5 at sampled k-points equal the
    verifier's own inteqp interpolation of the eqp file (verifier_qp_interpolation, at the SCF setting
    the DFT gate matched) within QP_INTERP_MATCH, for the coarse band counts and interpolation scheme of
    one of the delivered inteqp inputs (else 4 and all listed conduction bands, BerkeleyGW's default
    scheme)."""
    sig = valid[0]
    matrix = crystal_map(decks_)
    listed = min(max(b for (spin, b) in bands if spin == 1) for bands in sig["kpoints"].values())
    candidates = []
    for nv, nc, scheme in _inteqp_bands(decks_)[:MAX_INTEQP_SETTINGS] or [(VBM_BAND, listed - VBM_BAND, ())]:
        setting_ = (max(1, min(nv, VBM_BAND)), max(1, min(nc, listed - VBM_BAND)), scheme)
        if setting_ not in candidates:
            candidates.append(setting_)
    order: dict[tuple, None] = {}
    for _, k, _, _ in band_rows:
        order.setdefault(tuple(round(v, 6) for v in k), None)
    valence = [r for r in band_rows if r[0] == VBM_BAND]
    conduction = [r for r in band_rows if r[0] == CBM_BAND]
    edges = [max(valence, key=lambda r: r[3]), min(conduction, key=lambda r: r[3]),
             max(valence, key=lambda r: r[2]), min(conduction, key=lambda r: r[2])]
    keep = {tuple(round(v, 6) for v in r[1]) for r in edges}
    keys = _thin(list(order), keep, MAX_LDA_KPOINTS)
    started = time.monotonic()
    try:
        interpolations = verifier_qp_interpolation(sig["kpoints"], matrix, keys, candidates, pseudo_dir, setting)
    except subprocess.TimeoutExpired as exc:
        raise Fail(f"the verifier's interpolation of {sig['file']} timed out at {Path(exc.cmd[-1]).name} "
                   f"after {exc.timeout:g} s ({len(keys)} fine k-points)") from exc
    except RuntimeError as exc:
        raise Fail(f"the verifier's own inteqp run of {sig['file']} did not finish ({str(exc).splitlines()[0][:200]})") from exc
    tried = report["qp_interpolation"] = {"eqp_file": sig["file"], "ecutwfc_ry": setting[0], "scf_grid": card_label(setting[1]),
                                          "seconds": round(time.monotonic() - started, 1),
                                          "k_points_sampled": len(keys), "k_points_total": len(order), "candidates": []}
    sampled = set(keys)
    expected = [(band, key, eqp - emf) for band, point, emf, eqp in band_rows
                if band in QP_INTERP_BANDS and (key := tuple(round(value, 6) for value in point)) in sampled]
    best = None
    for candidate, theirs in interpolations.items():
        deviations = [(abs(correction - theirs[key][band]), band, key, correction, theirs[key][band])
                      for band, key, correction in expected if band in theirs.get(key, {})]
        result = {"coarse_bands": list(candidate[:2]), "scheme": list(candidate[2]) or "default",
                  "rows_compared": len(deviations), "rows_expected": len(expected)}
        tried["candidates"].append(result)
        if not deviations or len(deviations) != len(expected):
            continue
        worst = max(deviations)
        result.update(max_deviation_ev=worst[0], worst_band=worst[1], worst_k_bohr=list(worst[2]))
        if worst[0] <= QP_INTERP_MATCH:
            tried["matched_coarse_bands"] = list(candidate[:2])
            tried["matched_scheme"] = list(candidate[2]) or "default"
            return
        if best is None or worst[0] < best[1][0]:
            best = (candidate, worst)
    if best is None:
        raise Fail(f"bandstructure.dat: no verifier interpolation covers all {len(expected)} sampled band 4/5 rows")
    candidate, worst = best
    scheme = " + ".join(candidate[2]) or "default scheme"
    raise Fail(f"bandstructure.dat: band {worst[1]} at k = {list(worst[2])} bohr^-1 has the QP correction "
               f"{worst[3]:+.3f} eV, the verifier's inteqp interpolation of {sig['file']} {worst[4]:+.3f} eV "
               f"(coarse bands {candidate[0]}/{candidate[1]}, {scheme}, the closest of {len(interpolations)} delivered "
               f"settings; tolerance {QP_INTERP_MATCH} eV): not inteqp's interpolation of this Sigma run")


def inteqp_eqp_gate(inteqp_eqp: dict, band_rows: list, decks_: dict[str, str], report: dict[str, Any]) -> None:
    """eqp.dat is the one the inteqp run behind bandstructure.dat wrote: inteqp writes both from the same fine
    k-points and bands, so every eqp.dat k-point (crystal coordinates of the agent's cell, mapped onto the
    verifier's) is a table k-point within EQP_TABLE_K_MATCH and every band row there carries the table's E(MF)
    and E(QP) within EQP_TABLE_E_MATCH, every table k-point is one of eqp.dat's and every table row a band eqp.dat
    lists there (Sigma's coarse-grid file delivered as eqp.dat fails here, and so does a table row added or
    relabelled outside inteqp's bands)."""
    matrix = crystal_map(decks_)
    table: dict[tuple, dict[int, tuple[float, float]]] = {}
    for band, k, emf, eqp in band_rows:
        table.setdefault(tuple(k), {})[band] = (emf, eqp)
    keys = np.array(list(table))
    seen: set[int] = set()
    worst = (0.0, None)
    unreported = 0
    for k, bands in inteqp_eqp.items():
        cart = (np.array(k) @ matrix) @ VERIFIER_BASIS
        i = int(np.argmin(np.max(np.abs(keys - cart), axis=1)))
        if np.max(np.abs(keys[i] - cart)) > EQP_TABLE_K_MATCH:
            raise Fail(f"eqp.dat: k-point {list(k)} is not a k-point of bandstructure.dat: not the eqp.dat of the inteqp "
                       "run that wrote the table")
        seen.add(i)
        rows = table[tuple(keys[i])]
        if not {VBM_BAND, CBM_BAND}.issubset(rows):
            raise Fail(f"bandstructure.dat: missing band 4 or 5 at {list(keys[i])}")
        unreported += len(set(bands) - {(1, band) for band in rows})
        extra = sorted(set(rows) - {band for spin, band in bands if spin == 1})
        if extra:
            raise Fail(f"bandstructure.dat: band {extra[0]} at k = {list(keys[i])} is not a band of eqp.dat there: not the "
                       "table of the inteqp run that wrote eqp.dat")
        for (spin, band), (emf, eqp) in bands.items():
            if spin == 1 and band in rows:
                dev = max(abs(emf - rows[band][0]), abs(eqp - rows[band][1]))
                worst = max(worst, (dev, (list(k), band)), key=lambda w: w[0])
    report["inteqp_eqp"] = {"k_points": len(inteqp_eqp), "table_k_points": len(keys),
                            "extra_eqp_rows": unreported, "max_deviation_ev": worst[0]}
    if len(seen) != len(keys):
        raise Fail(f"eqp.dat: {len(keys) - len(seen)} of bandstructure.dat's {len(keys)} k-points are not in eqp.dat: not the "
                   "eqp.dat of the inteqp run that wrote the table")
    if worst[0] > EQP_TABLE_E_MATCH:
        raise Fail(f"eqp.dat: band {worst[1][1]} at k = {worst[1][0]} differs from bandstructure.dat by {worst[0]:.4f} eV: "
                   "not the eqp.dat of the inteqp run that wrote the table")


# ---------------------------------------------------------------- Sigma recomputed by the verifier

SIGMA_RECOMPUTE_MATCH = 0.03
SIGMA_RECOMPUTE_RANKS = VERIFIER_RANKS
MAX_RECOMPUTES = 64                        # safety ceiling on (sigma.inp, epsilon.inp) pairs screened at Gamma
RECOMPUTE_BUDGET = 900                     # s: no further pair is screened past it
RECOMPUTE_BOUND = 150 * 60                 # s after this module's import: every recompute run stops by then
_IMPORTED = time.monotonic()
SIGMA_K_BUDGET = 3500                      # Sigma k-points recomputed x n^3: every point of a 6x6x6 grid (16 x 216)
CBM_WINDOW = (0.70, 0.95)                  # of Gamma-X: where silicon's CBM lies (topology_score's range)


def time_left() -> float:
    """Seconds of the shared recomputation budget left at launch."""
    return max(0.0, RECOMPUTE_BOUND - (time.monotonic() - _IMPORTED))


def timeout_problem(exc: subprocess.TimeoutExpired) -> str:
    """The scored failure of a recompute run cut off by RECOMPUTE_BOUND."""
    program = next((Path(str(c)).name for c in exc.cmd if str(c).endswith(".x")), Path(str(exc.cmd[-1])).name)
    return (f"recompute timed out: the verifier's own {program} run had not finished when the "
            f"{RECOMPUTE_BOUND // 60} minutes the instruction allows for recomputing on {VERIFIER_RANKS} CPUs ran out; "
            "no comparison was made")


# Keywords of a delivered epsilon.inp / sigma.inp that change Sigma's numbers and need no file the
# verifier lacks; everything else (k- and q-point lists, I/O, parallelisation, restarts, eqp and KIH
# files) is the verifier's own.
COMMON_RECOMPUTE_KEYWORDS = (
    "number_bands", "frequency_dependence", "frequency_dependence_method", "degeneracy_check_override",
    "screening_semiconductor", "screening_metal", "screening_graphene", "cell_box_truncation",
    "cell_wire_truncation", "cell_slab_truncation", "spherical_truncation", "coulomb_truncation_radius",
    "fermi_level", "fermi_level_absolute", "fermi_level_relative", "occ_broadening", "tol_degeneracy",
    "partial_occ_degeneracy_tolerance", "number_partial_occup",
)
EPSILON_RECOMPUTE_KEYWORDS = COMMON_RECOMPUTE_KEYWORDS + (
    "epsilon_cutoff", "init_frequency", "delta_frequency", "delta_frequency_step", "delta_sfrequency",
    "delta_sfrequency_step", "frequency_low_cutoff", "frequency_high_cutoff", "sfrequency_low_cutoff",
    "sfrequency_high_cutoff", "number_imaginary_freqs", "imaginary_frequency", "plasma_freq", "broadening",
    "do_rpa", "add_w0_freq", "chi_eigenvalue_cutoff",
)
SIGMA_RECOMPUTE_KEYWORDS = COMMON_RECOMPUTE_KEYWORDS + (
    "band_index_min", "band_index_max", "screened_coulomb_cutoff", "bare_coulomb_cutoff", "exact_static_ch",
    "gpp_broadening", "gpp_sexcutoff", "invalid_gpp_mode", "number_frequency_eval", "delta_frequency_eval",
    "max_frequency_eval", "init_frequency_eval", "frequency_grid_shift", "cd_integration_method",
    "finite_difference_form", "finite_difference_spacing", "bare_exchange_fraction", "short_range_frac_fock",
    "long_range_frac_fock", "screening_length", "use_epsilon_remainder", "skip_averagew", "cell_average_cutoff",
    "avgpot", "avgpot_outer", "dont_use_vxcdat", "use_symmetries_q_grid", "no_symmetries_q_grid", "ev_cor",
    "ec_cor", "cvfit_outer", "evs_outer", "ev0_outer", "evdel_outer", "ecs_outer", "ec0_outer", "ecdel_outer",
)
RECOMPUTE_COLUMNS = ("SX-X", "CH")


def _deck_lines(text: str, allowed: tuple[str, ...]) -> list[str]:
    """The allowed keyword lines of a BerkeleyGW input outside its begin/end blocks, in file order."""
    lines, block = [], False
    for raw in text.splitlines():
        parts = raw.split("#", 1)[0].split()
        if not parts:
            continue
        word = parts[0].lower()
        if word == "begin":
            block = True
            continue
        if word == "end":
            block = False
            continue
        if not block and word in allowed:
            values = [format(_qe_number(token), ".17g") if re.fullmatch(_NUMBER, token) else token
                      for token in parts[1:]]
            lines.append(" ".join([word] + values))
    return lines


def _deck_points(text: str, kind: str) -> list[tuple]:
    """BerkeleyGW list-directed coordinates, divisor and (for q-points) q0 flag."""
    points, block = [], False
    width = 5 if kind == "qpoints" else 4
    for raw in text.splitlines():
        parts = raw.split("#", 1)[0].split()
        if not parts:
            continue
        if parts[0].lower() == "begin":
            block = len(parts) > 1 and parts[1].lower() == kind
            continue
        if parts[0].lower() == "end":
            block = False
            continue
        if block:
            try:
                values = list(map(_qe_number, parts[:width]))
            except ValueError:
                return []
            if len(values) != width or not values[3] or not all(map(math.isfinite, values)):
                return []
            points.append(tuple(value / values[3] for value in values[:3]) + tuple(values[4:]))
    return points


def _deck_kpoints(text: str) -> list[KPoint]:
    return _deck_points(text, "kpoints")


def _value(lines: list[str], key: str, default: float | None = None) -> float | None:
    found = default
    for line in lines:
        parts = line.split()
        if parts[0] == key and len(parts) > 1:
            try:
                found = _qe_number(parts[1])
            except ValueError:
                pass
    return found


def _with_override(lines: list[str]) -> list[str]:
    """degeneracy_check_override added: the verifier's WFN holds more bands than the delivery's may have, so a
    band count that splits a degenerate subspace (which BerkeleyGW checks only against the bands its WFN
    holds) must not stop it."""
    return lines if any(line.split()[0] == "degeneracy_check_override" for line in lines) else lines + ["degeneracy_check_override"]


def _sigma_frequency(lines: list[str]) -> float:
    return _value(lines, "frequency_dependence", 1.0)


def _header_conflicts(lines: list[str], header: dict[str, list[str]]) -> list[str]:
    """Where a sigma.inp's kept keywords disagree with the settings its sigma_hp.log header records."""
    out = []
    def num(key: str, i: int = 0) -> float | None:
        try:
            return _qe_number(header[key][i])
        except (KeyError, IndexError, ValueError):
            return None
    if (h := num("frequency_dependence")) is not None and h != _sigma_frequency(lines):
        out.append(f"frequency_dependence {_sigma_frequency(lines):g}, the log {h:g}")
    for i, key in enumerate(("band_index_min", "band_index_max")):
        if (h := num("band_index", i)) is not None and (d := _value(lines, key)) is not None and d != h:
            out.append(f"{key} {d:g}, the log {h:g}")
    for key in ("finite_difference_form", "finite_difference_spacing"):
        # compared only where the deck sets them: Sigma's default depends on the frequency treatment (-2,
        # no finite difference, for COHSEX and full frequency)
        if (h := num(key)) is not None and (d := _value(lines, key)) is not None and abs(d - h) > 1e-6:
            out.append(f"{key} {d:g}, the log {h:g}")
    return out


def _pair_conflicts(sigma: list[str], epsilon: list[str], qgrid: int | None, kpoints: list[KPoint]) -> list[str]:
    """Why BerkeleyGW would refuse a sigma.inp with an epsilon.inp, or the pair cannot be this Sigma run:
    the frequency treatments disagree (GPP and COHSEX need a static epsilon, full frequency and Godby-Needs
    their own), the screened cutoff exceeds the dielectric cutoff, or the epsilon run's q-grid does not hold
    the eqp file's k-points (`kpoints`; Sigma at k-points off it would need WFN_outer, which the verifier
    does not recompute)."""
    out = []
    wanted = {2.0: 2.0, 3.0: 3.0}.get(_sigma_frequency(sigma), 0.0)
    if _value(epsilon, "frequency_dependence", 0.0) != wanted:
        out.append(f"epsilon frequency_dependence {_value(epsilon, 'frequency_dependence', 0.0):g} for Sigma's "
                   f"{_sigma_frequency(sigma):g}")
    cut, screened = _value(epsilon, "epsilon_cutoff"), _value(sigma, "screened_coulomb_cutoff")
    if cut is not None and screened is not None and screened > cut + 1e-9:
        out.append(f"screened_coulomb_cutoff {screened:g} above epsilon_cutoff {cut:g}")
    if qgrid and (off := [k for k in kpoints if any(abs(v * qgrid - round(v * qgrid)) > 1e-4 for v in k)]):
        out.append(f"{len(off)} of the eqp file's {len(kpoints)} k-points are not on the epsilon run's "
                   f"{qgrid}x{qgrid}x{qgrid} q-grid (e.g. {list(off[0])})")
    return out


INTEGER_KEYWORDS = (
    "number_bands", "band_index_min", "band_index_max", "number_partial_occup", "number_imaginary_freqs",
    "number_frequency_eval", "frequency_dependence", "frequency_dependence_method", "exact_static_ch",
    "cd_integration_method", "finite_difference_form", "invalid_gpp_mode",
)


def _bad_numbers(lines: list[str]) -> str | None:
    """Why a deck's kept keyword lines cannot be run as written: a number that is not finite, or a count
    or switch (INTEGER_KEYWORDS) that is not a whole number (number_bands and band_index at least 1). None
    if every one can."""
    for line in lines:
        word, *args = line.split()
        for arg in args[:3]:
            try:
                value = _qe_number(arg)
            except ValueError:
                continue
            if not math.isfinite(value):
                return f"{word} {arg} is not a finite number"
            if word in INTEGER_KEYWORDS and (value != int(value) or (word.startswith(("number_", "band_index")) and value < 1)):
                return f"{word} {arg} is not a whole count"
    return None


def _common_parts(a: str, b: str) -> int:
    n = 0
    for x, y in zip(Path(a).parent.parts, Path(b).parent.parts):
        if x != y:
            break
        n += 1
    return n


def g0w0_problem(text: str, sigma: bool) -> str | None:
    keywords = bgw_keywords(text)
    if sigma and _sigma_frequency(_deck_lines(text, SIGMA_RECOMPUTE_KEYWORDS)) not in (1, 2, 3):
        return "G0W0 requires dynamic screening, not Hartree-Fock/hybrid or static COHSEX"
    for key in ("eqp_corrections", "eqp_outer_corrections", "spline_scissors", "use_wfn_outer"):
        if key in keywords:
            return f"{key} is not a one-shot calculation on the LDA mean field"
    for key in ("evs", "ecs", "evdel", "ecdel", "cvfit"):
        if key not in keywords:
            continue
        try:
            values = list(map(_qe_number, keywords[key]))
        except ValueError:
            return f"unreadable {key}"
        if key == "cvfit" and len(values) == 6:
            values = [values[index] for index in (0, 2, 3, 5)]
        if any(values):
            return f"{key} changes the LDA inner energies"
    return None


def recompute_settings(decks_: dict[str, str], eqp_kpoints: dict, header: dict[str, list[str]] | None = None,
                       dropped: list[str] | None = None, *, g0w0: bool = False) -> list[dict[str, Any]]:
    """The delivered Sigma settings behind an eqp file, best first: each sigma*.inp whose k-points include
    Gamma and are all in the eqp file, which together with the decks of the same kept settings (the parts
    of a Sigma run in parts) list every k-point of the eqp file, and whose settings agree with what the
    sigma_hp.log header records (a deck for every k-point before a part, then the shallowest path), each
    paired with the epsilon*.inp decks of its own chain first (the longest common directory prefix, then
    the nearest depth), leaving out pairs BerkeleyGW would refuse or whose q-grid does not hold every eqp
    k-point (_pair_conflicts) and decks whose kept numbers are not finite or whose counts are not whole
    (_bad_numbers); one entry per distinct set of kept keywords. Dropped decks and pairs are listed in
    `dropped`."""
    keys = list(eqp_kpoints)
    header = header or {}
    dropped = dropped if dropped is not None else []
    sigma, epsilon = [], []
    covered: dict[tuple, list[KPoint]] = {}   # kept settings: the eqp k-points their decks list together
    parts = {}
    for name, text in decks_.items():
        base = Path(name).name.lower()
        if not base.endswith(".inp"):
            continue
        if g0w0 and ("sigma" in base or "epsilon" in base or base.startswith("eps")):
            if problem := g0w0_problem(text, "sigma" in base):
                dropped.append(f"{name}: {problem}")
                continue
        if "sigma" in base:
            listed = _deck_kpoints(text)
            if listed and all(any(_same_k(k, q) for q in keys) for k in listed):
                lines = _deck_lines(text, SIGMA_RECOMPUTE_KEYWORDS)
                if bad := _bad_numbers(lines):
                    dropped.append(f"{name}: {bad}")
                    continue
                covered.setdefault(tuple(lines), []).extend(listed)
                parts.setdefault(tuple(lines), []).append(name)
                if not any(max(abs(v) for v in k) <= K_COORD_MATCH for k in listed):
                    continue
                if conflicts := _header_conflicts(lines, header):
                    dropped.append(f"{name}: {'; '.join(conflicts)}")
                    continue
                sigma.append(((len(listed) != len(keys), len(Path(name).parts), name), name, text, listed))
        elif "epsilon" in base or base.startswith("eps"):
            if bad := _bad_numbers(_deck_lines(text, EPSILON_RECOMPUTE_KEYWORDS)):
                dropped.append(f"{name}: {bad}")
                continue
            epsilon.append((name, text))
    complete = []
    for entry in sigma:
        missing = [k for k in keys if not any(_same_k(k, q) for q in covered[tuple(_deck_lines(entry[2], SIGMA_RECOMPUTE_KEYWORDS))])]
        if missing:
            dropped.append(f"{entry[1]}: the sigma*.inp decks with its settings list {len(keys) - len(missing)} of the eqp "
                           f"file's {len(keys)} k-points (not {list(missing[0])})")
        else:
            complete.append(entry)
    sigma = complete
    pairs: list[tuple[tuple, dict[str, Any]]] = []
    for rank, (_, sname, stext, listed) in enumerate(sorted(sigma)):
        slines = _deck_lines(stext, SIGMA_RECOMPUTE_KEYWORDS)
        if _sigma_frequency(slines) == -1:   # a Hartree-Fock Sigma needs no epsilon
            hf_grid = _deck_qgrid(stext)
            if hf_grid and (off := [k for k in keys if any(abs(v * hf_grid - round(v * hf_grid)) > 1e-4 for v in k)]):
                dropped.append(f"{sname}: {len(off)} of the eqp file's {len(keys)} k-points are not on its "
                               f"{hf_grid}x{hf_grid}x{hf_grid} q-grid (e.g. {list(off[0])})")
                continue
            pairs.append(((0, 0, rank, ""), {"sigma_inp": sname, "epsilon_inp": None, "sigma": slines, "epsilon": [],
                                             "qgrid": _deck_qgrid(stext), "cross": False}))
            continue
        for ename, etext in epsilon:
            elines, qgrid = _deck_lines(etext, EPSILON_RECOMPUTE_KEYWORDS), _deck_qgrid(etext)
            if conflicts := _pair_conflicts(slines, elines, qgrid, keys):
                dropped.append(f"{sname} with {ename}: {'; '.join(conflicts)}")
                continue
            # a deck's own chain first (the epsilon.inp sharing the longest directory prefix, then the nearest
            # depth), every sigma.inp's own pair before any cross pair
            own = max(_common_parts(sname, e) for e, _ in epsilon)
            score = (own - _common_parts(sname, ename), abs(len(Path(ename).parts) - len(Path(sname).parts)), rank, ename)
            pairs.append((score, {"sigma_inp": sname, "epsilon_inp": ename, "sigma": slines, "epsilon": elines,
                                  "sigma_parts": [sname] if len(listed) == len(keys) else parts[tuple(slines)],
                                  "qgrid": qgrid, "cross": score[0] > 0}))
    found: list[dict[str, Any]] = []
    seen: set[tuple] = set()
    for _, entry in sorted(pairs, key=lambda x: x[0]):
        key = (tuple(entry["sigma"]), tuple(entry["epsilon"]), entry["qgrid"])
        if key not in seen:
            seen.add(key)
            found.append(entry)
    return found


def _kgrid(work: Path, name: str, n: int, dq3: float, shift: tuple[float, float, float] = (0.0, 0.0, 0.0)) -> list[KPoint]:
    """kgrid.x's irreducible n x n x n list (crystal coordinates of the verifier's cell), the grid shifted by
    `shift` grid steps and the points by dq3 along b3 (WFNq); writes <name>.kgrid.out (a K_POINTS crystal block)."""
    (work / f"{name}.kgrid.in").write_text(
        f"{n} {n} {n}\n{shift[0]} {shift[1]} {shift[2]}\n0.0 0.0 {dq3}\n0.0 0.5 0.5\n0.5 0.0 0.5\n0.5 0.5 0.0\n2\n"
        "1 -0.125 -0.125 -0.125\n1  0.125  0.125  0.125\n0 0 0\n.false.\n.false.\n.false.\n")
    _run_tool(work, f"{name}.kgrid", [str(BGW_BIN / "kgrid.x"), f"{name}.kgrid.in", f"{name}.kgrid.out",
                                      f"{name}.kgrid.log"])
    lines = (work / f"{name}.kgrid.out").read_text().splitlines()
    return [tuple(float(v) for v in line.split()[:3]) for line in lines[2: 2 + int(lines[1].split()[0])]]


def _recompute_nscf(work: Path, scf: Path, name: str, pseudo_dir: Path, ecut: float, kgrid_out: Path, nbnd: int,
                    n: int, dk: tuple[float, float, float], extra: str) -> Path:
    """An NSCF run on a kgrid.x list and pw2bgw's WFN for it (`dk`: the grid's offset in grid steps, as pw2bgw
    records it); returns the directory holding WFN (and RHO, vxc.dat, VXC when `extra` asks for them)."""
    d = work / name
    d.mkdir()
    shutil.copytree(scf / "tmp", d / "tmp")
    _run_pw(d, "pw", _pw_input("bands", pseudo_dir, kgrid_out.read_text(), nbnd=nbnd, ecut=ecut),
            time_left(), SIGMA_RECOMPUTE_RANKS)
    (d / "pw2bgw.in").write_text(
        f"&input_pw2bgw\n  prefix = 'si', outdir = './tmp', real_or_complex = 2\n"
        f"  wfng_flag = .true., wfng_file = 'WFN', wfng_kgrid = .true.\n"
        f"  wfng_nk1 = {n}, wfng_nk2 = {n}, wfng_nk3 = {n}, wfng_dk1 = {dk[0]}, wfng_dk2 = {dk[1]}, wfng_dk3 = {dk[2]}\n"
        f"{extra}/\n")
    _run_tool(d, "pw2bgw", [str(QE_ROOT / "bin" / "pw2bgw.x"), "-in", "pw2bgw.in"], time_left())
    return d / "tmp"


def _deck_qgrid(text: str) -> int | None:
    """The q-point grid of an epsilon.inp (or a Hartree-Fock sigma.inp): its begin qpoints block's points
    other than q0 (qx qy qz scale is_q0) on an unshifted n x n x n grid; None without such points."""
    points = [point[:3] for point in _deck_points(text, "qpoints") if point[3] == 0]
    return _coarse_grid(np.array(points)) if points else None


def _converters(decks_: dict[str, str]):
    for name, text in decks_.items():
        body = re.sub(r"!.*", "", text)
        if not re.search(r"^\s*&input_pw2bgw\b", body, re.I | re.M):
            continue
        if not re.search(r"\bwfng_flag\s*=\s*\.?t", body, re.I):
            continue
        grid = None
        if re.search(r"\bwfng_kgrid\s*=\s*\.?t", body, re.I):
            counts = [re.search(rf"wfng_nk{axis}\s*=\s*(\d+)", body, re.I) for axis in (1, 2, 3)]
            if all(counts) and len({int(count[1]) for count in counts}) == 1:
                grid = int(counts[0][1])
        shifts = [re.search(rf"wfng_dk{axis}\s*=\s*" + _NUMBER, body, re.I) for axis in (1, 2, 3)]
        offset = tuple(_qe_number(match[1]) if match else 0.0 for match in shifts)
        if all(map(math.isfinite, offset)):
            yield name, _qe_place(body), grid, offset


def wfn_shifts(decks_: dict[str, str], n: int) -> list[tuple[float, float, float]]:
    """The offsets (grid steps) of the delivered pw2bgw WFN grids on n x n x n that come with a WFNq partner (an
    offset larger by a small q0 shift): epsilon's WFN, unshifted in BerkeleyGW's tutorials but half a step
    off in its silicon example. Unshifted first; (0, 0, 0) when none is found."""
    found = [offset for _, _, grid, offset in _converters(decks_) if grid == n]
    def on_lattice(s: tuple[float, ...]) -> bool:   # every component a whole or half grid step
        return all(abs(2 * v - round(2 * v)) < 1e-6 for v in s)
    shifts = []
    for s in found:
        # a WFN offset on whole or half grid steps whose partner differs by a small q0 shift in any direction
        # (WFNq: 0.5 and 0.55 for q0 = 0.01 on a 5x5x5 grid)
        if on_lattice(s) and s not in shifts and any(0 < max(abs(a - b) for a, b in zip(s, o)) <= 0.05 + 1e-6
                                                     and not on_lattice(o) for o in found):
            shifts.append(s)
    return sorted(shifts, key=lambda s: (sum(abs(v) for v in s), s)) or [(0.0, 0.0, 0.0)]


@dataclass(frozen=True)
class Wavefunction:
    pw: str
    converter: str
    grid: int | None
    offset: tuple
    bands: int


def _mesh_matches(points: np.ndarray, grid: int, offset: tuple) -> bool:
    scaled = points * grid
    spacing = _coarse_grid(points - points[0])
    base = np.round(np.array(offset) * 2) / 2
    if spacing == 2 * grid and np.any(base) and not _same_k(base, offset):
        delta = 2 * (scaled - offset)
        return bool(np.all(np.abs(delta - np.rint(delta)) < 1e-4))
    if spacing != grid:
        return False
    delta = scaled - offset
    if np.all(np.abs(delta - np.rint(delta)) < 1e-4):
        return True
    delta = scaled - base - (np.array(offset) - base) * grid
    return bool(np.all(np.abs(delta - np.rint(delta)) < 1e-4))


def wfn_pairs(decks_: dict[str, str], ecut: float | None = None) -> list[Wavefunction]:
    """Match QE save locations and mesh/offset, not the directories used for delivery."""
    converters = list(_converters(decks_))
    pairs = []
    for name, text in decks_.items():
        body = re.sub(r"!.*", "", text)
        if not is_pw_input(body) or _deck_value(body, "calculation") not in ("bands", "nscf"):
            continue
        cutoff = re.search(r"\becutwfc\s*=\s*" + _NUMBER, body, re.I)
        if ecut is not None and (not cutoff or not math.isclose(_qe_number(cutoff[1]), ecut)):
            continue
        bands = re.search(r"\bnbnd\s*=\s*(\d+)", body, re.I)
        place = _qe_place(body)
        card = _scf_card(body, text)
        automatic = points = None
        if card and "automatic" in card:
            automatic = list(map(int, card.splitlines()[1].split()))
        elif card:
            matrix = _integer_map(_pw_cell(text)[0])
            points = np.array([list(map(float, row.split()[:3])) for row in card.splitlines()[2:]]) @ np.linalg.inv(matrix)
        elif not re.search(r"^\s*k_points\s*[({]?\s*(crystal|tpiba)_b\b", body, re.I | re.M):
            continue
        for converter, source, grid, offset in converters:
            if place != source:
                continue
            if automatic:
                if len(set(automatic[:3])) != 1:
                    continue
                actual = tuple(value / 2 for value in automatic[3:])
                if grid and (grid != automatic[0] or not _same_k(actual, offset)):
                    continue
                grid, offset = automatic[0], actual
            elif grid and grid > 1:
                if points is None or not _mesh_matches(points, grid, offset):
                    continue
            pairs.append(Wavefunction(name, converter, grid, offset, int(bands[1]) if bands else VBM_BAND))
    return pairs


def _fine_path_matches(text: str, fine: dict) -> bool:
    body = re.sub(r"!.*", "", text)
    vertices = re.sub(r"\b(crystal|tpiba)_b\b", r"\1", body, flags=re.I)
    card = _scf_card(vertices, text)
    if not card or "automatic" in card:
        return False
    matrix = _integer_map(_pw_cell(text)[0])
    path = np.array([list(map(float, row.split())) for row in card.splitlines()[2:]])
    coords = path[:, :3] @ np.linalg.inv(matrix)
    if body != vertices:
        steps = path[:-1, 3]
        if any(count < 0 or count != int(count) for count in steps) or sum(steps) > MAX_TABLE_BYTES // 16:
            return False
        segments = [np.linspace(start, end, max(1, int(count)), endpoint=False)
                    for start, end, count in zip(coords, coords[1:], steps)]
        coords = np.concatenate([*segments, coords[-1:]])
    if len(coords) < len(fine):
        return False
    expected = np.array(list(fine))
    for query, reference in ((expected, coords), (coords, expected)):
        for point in query[::max(1, len(query) // MAX_LDA_KPOINTS)]:
            delta = reference - point
            if not np.any(np.max(np.abs(delta - np.rint(delta)), axis=1) < 1e-4):
                return False
    return len(expected) >= 2


def _production_pw(text: str) -> bool:
    body = re.sub(r"!.*", "", text)
    positions = re.search(r"^\s*atomic_positions\b[^\n]*\n", body, re.I | re.M)
    if not positions or not is_pw_input(body) or not re.search(r"\bnat\s*=\s*2\b", body, re.I):
        return False
    atoms = body[positions.end():].strip().splitlines()[:2]
    cell = _pw_cell(text)
    return (len(atoms) == 2 and all(len(atom.split()) >= 4 for atom in atoms)
            and cell is not None and _integer_map(cell[0]) is not None)


def _complete_wfn(pair: Wavefunction, text: str) -> bool:
    if not _production_pw(text):
        return False
    if not pair.grid or not 2 <= pair.grid <= 6 or any(pair.offset):
        return True
    card = _scf_card(re.sub(r"!.*", "", text), text)
    if not card or "automatic" in card:
        return bool(card)
    coords = np.array([list(map(float, row.split()[:3])) for row in card.splitlines()[2:]])
    return _grid_classes(coords, pair.grid) == _full_grid_classes(pair.grid)


def production_handoff(decks_: dict[str, str], setting: tuple, matched: dict, sigma_grid: int,
                       interpolation: dict, fine: dict) -> dict:
    """Stage coverage for the settings that reproduced the tables, not a second workflow run."""
    stages = {"scf": [], "epsilon": [], "sigma": matched["sigma_parts"], "inteqp": []}
    grid, shift = matched["grid"], matched["shift"]
    qpoints = _deck_points(decks_[matched["epsilon_inp"]], "qpoints")
    small_q = [point[:3] for point in qpoints if point[3] and any(point[:3])]
    regular = [(0, 0, 0)] + [point[:3] for point in qpoints if not point[3]]
    if (matched["qgrid"] == grid and small_q and
            _grid_classes(np.array(regular) @ crystal_map(decks_), grid) == _full_grid_classes(grid)):
        stages["epsilon"].append(matched["epsilon_inp"])
    coarse = interpolation["matched_coarse_bands"]
    scheme = interpolation["matched_scheme"]
    fine_bands = {band for bands in fine.values() for _, band in bands}
    fine_top = max(fine_bands)
    for name, text in decks_.items():
        body = re.sub(r"!.*", "", text)
        if (_deck_value(body, "calculation") or "scf") in ("scf", "relax") and _production_pw(body):
            cutoff = re.search(r"\becutwfc\s*=\s*" + _NUMBER, body, re.I)
            if cutoff and math.isclose(_qe_number(cutoff[1]), setting[0]) and _scf_card(body, text) == setting[1]:
                stages["scf"].append(name)
        for valence, conduction, options in _inteqp_bands({name: text}):
            lines = _deck_lines(text, ("number_val_bands_fine", "number_cond_bands_fine"))
            if (_value(lines, "number_val_bands_fine") != VBM_BAND + 1 - min(fine_bands) or
                    _value(lines, "number_cond_bands_fine") != fine_top - VBM_BAND):
                continue
            if [valence, conduction] == coarse and (list(options) or "default") == scheme:
                stages["inteqp"].append(name)
    pairs = [pair for pair in wfn_pairs(decks_, setting[0]) if _complete_wfn(pair, decks_[pair.pw])]
    for role, mesh, offset, bands in (
        ("sigma_inner", grid, (0, 0, 0), _value(matched["sigma"], "number_bands")),
        ("epsilon_wfn", grid, shift, _value(matched["epsilon"], "number_bands")),
        ("inteqp_coarse", sigma_grid, (0, 0, 0), VBM_BAND + coarse[1]),
    ):
        stages[role] = [[pair.pw, pair.converter] for pair in pairs
                        if pair.grid == mesh and _same_k(pair.offset, offset) and pair.bands >= bands]
    stages["epsilon_wfnq"] = [[pair.pw, pair.converter] for pair in pairs
                              if pair.grid == grid and pair.bands >= VBM_BAND and pair.offset != shift and
                              any(_same_k(pair.offset, np.add(shift, np.multiply(point, scale)))
                                  for point in small_q for scale in (1, grid))]
    stages["inteqp_fine"] = [[pair.pw, pair.converter] for pair in pairs
                             if pair.bands >= fine_top and _fine_path_matches(decks_[pair.pw], fine)]
    missing = [role for role, names in stages.items() if not names]
    return {"stages": stages, "missing": missing, "complete": not missing,
            "scope": "Recognized input roles; not a full replay or validation of every deck field."}


def benchmark_diagnostics(matched: dict) -> dict:
    cutoff = _value(matched["epsilon"], "epsilon_cutoff")
    screened = _value(matched["sigma"], "screened_coulomb_cutoff") or cutoff
    bands = {key: _value(matched[key], "number_bands") for key in ("epsilon", "sigma")}
    problems = []
    if not 4 <= matched["grid"] <= 6:
        problems.append(f"screening grid {matched['grid']} outside 4–6")
    for name, value in (("epsilon_cutoff", cutoff), ("screened_coulomb_cutoff", screened)):
        if value is None or value < MIN_SCREENING_RY:
            problems.append(f"{name} {value} (minimum {MIN_SCREENING_RY} Ry)")
    for name, count in bands.items():
        if count is None or count < MIN_SUMMATION_BANDS:
            problems.append(f"{name} number_bands {count} (minimum {MIN_SUMMATION_BANDS})")
    return {"sigma_inp": matched["sigma_inp"], "epsilon_inp": matched["epsilon_inp"],
            "screening_grid": matched["grid"], "sigma_frequency_dependence": _sigma_frequency(matched["sigma"]),
            "epsilon_cutoff_ry": cutoff, "screened_coulomb_cutoff_ry": screened,
            "number_bands": bands, "eligible": not problems, "problems": problems,
            "scope": "Finite production settings; not proof of convergence or unique provenance."}


class SigmaRecompute:
    """The verifier's own epsilon and Sigma for one coarse grid at the SCF setting the DFT gate matched, its
    files kept across the delivered (sigma.inp, epsilon.inp) pairs it is asked about: its pw.x SCF; WFN_inner
    (with RHO, vxc.dat and VXC) on the unshifted n x n x n grid; epsilon's WFN and WFNq offset by a pair's
    shift; one epsilon run per distinct epsilon setting; Sigma (sigma()) at kgrid.x points. Every step runs in a
    directory of its own and its result is kept only once it has finished, so a failed or timed-out step leaves
    nothing a later pair could trip on."""

    def __init__(self, work: Path, pseudo_dir: Path, setting: tuple[float, str], n: int):
        self.work, self.pseudo_dir, self.setting, self.n = work, pseudo_dir, setting, n
        self.scf: Path | None = None
        self.grid: list[KPoint] = []
        self.inner: tuple[int, int, Path] | None = None     # (bands, top band with Vxc, directory)
        self.files: dict[tuple, Any] = {}
        self.seq = 0

    def _dir(self, stem: str) -> Path:
        self.seq += 1
        d = self.work / f"{stem}{self.seq}"
        d.mkdir()
        return d

    def ensure_grid(self) -> None:
        if self.scf is None:
            ecut, card = self.setting
            scf = self._dir("scf")
            _run_pw(scf, "scf", _pw_input("scf", self.pseudo_dir, card, ecut=ecut), time_left(), SIGMA_RECOMPUTE_RANKS)
            self.scf = scf
        if not self.grid:
            self.grid = _kgrid(self._dir("kgrid"), "wfn", self.n, 0.0)

    def _inner(self, bands: int, top: int) -> Path:
        if self.inner is not None and self.inner[0] >= bands and self.inner[1] >= top:
            return self.inner[2]
        self.ensure_grid()
        bands, top = max(bands, self.inner[0] if self.inner else 0), max(top, self.inner[1] if self.inner else 0)
        ecut = self.setting[0]
        d = self._dir("wfn")
        _kgrid(d, "wfn", self.n, 0.0)
        path = _recompute_nscf(
            d, self.scf, "nscf", self.pseudo_dir, ecut, d / "wfn.kgrid.out", bands + 6, self.n, (0.0, 0.0, 0.0),
            "  rhog_flag = .true., rhog_file = 'RHO'\n"
            f"  vxc_flag = .true., vxc_file = 'vxc.dat', vxc_diag_nmin = 1, vxc_diag_nmax = {top}\n"
            "  vxc_offdiag_nmin = 0, vxc_offdiag_nmax = 0\n  vxcg_flag = .true., vxcg_file = 'VXC'\n")
        self.inner = (bands, top, path)
        return path

    def _qlist(self) -> str:
        return "".join(f"  {q[0]:.9f}  {q[1]:.9f}  {q[2]:.9f}  1.0  0\n" for q in self.grid if max(abs(v) for v in q) > 1e-9)

    def _epsilon(self, entry: dict[str, Any], shift: tuple[float, float, float], top: int) -> Path:
        key = ("eps", tuple(entry["epsilon"]), shift)
        if key in self.files:
            return self.files[key]
        ecut = self.setting[0]
        bands = int(_value(entry["epsilon"], "number_bands", 0) or 0)
        if max(abs(v) for v in shift) < 1e-9:
            eps_wfn = self._inner(bands, top)
        else:
            if ("wfne", shift) not in self.files or self.files[("wfne", shift)][0] < bands:
                d = self._dir("wfne")
                _kgrid(d, "wfne", self.n, 0.0, shift)
                self.files[("wfne", shift)] = (bands, _recompute_nscf(d, self.scf, "nscf", self.pseudo_dir, ecut,
                                                                      d / "wfne.kgrid.out", bands + 6, self.n, shift, ""))
            eps_wfn = self.files[("wfne", shift)][1]
        q0 = 0.001
        if ("wfnq", shift) not in self.files:
            d = self._dir("wfnq")
            _kgrid(d, "wfnq", self.n, q0, shift)
            self.files[("wfnq", shift)] = _recompute_nscf(d, self.scf, "nscf", self.pseudo_dir, ecut, d / "wfnq.kgrid.out",
                                                          VBM_BAND + 4, self.n, (shift[0], shift[1], shift[2] + q0 * self.n), "")
        eps = self._dir("eps")
        (eps / "WFN").symlink_to(eps_wfn / "WFN")
        (eps / "WFNq").symlink_to(self.files[("wfnq", shift)] / "WFN")
        (eps / "epsilon.inp").write_text("\n".join(_with_override(entry["epsilon"])) + "\nbegin qpoints\n"
                                         f"  0.000000000  0.000000000  {q0:.9f}  1.0  1\n" + self._qlist() + "end\n")
        _run_tool(eps, "epsilon", _mpi([str(BGW_BIN / "epsilon.cplx.x")], SIGMA_RECOMPUTE_RANKS), time_left())
        self.files[key] = eps
        return eps

    def sigma(self, entry: dict[str, Any], shift: tuple[float, float, float], kpoints: list[KPoint],
              band_range: tuple[int, int]) -> list[tuple[KPoint, int, dict[int, dict[str, float]]]]:
        """Sigma with a delivered pair's kept settings at `kpoints` (crystal coordinates of the verifier's cell,
        points of kgrid.x's list) for the bands `band_range` (the eqp file's, whatever the deck declares); a
        Hartree-Fock Sigma runs as declared, without epsilon. Its sigma_hp.log blocks."""
        lo, hi = band_range
        self.ensure_grid()
        sigma_bands = int(max(_value(entry["sigma"], "number_bands", 0) or 0, hi))
        inner = self._inner(sigma_bands, hi)
        hf = _sigma_frequency(entry["sigma"]) == -1
        eps = None if hf else self._epsilon(entry, shift, hi)
        sig = self._dir("sig")
        for f in ("WFN", "RHO", "vxc.dat", "VXC"):
            (sig / ("WFN_inner" if f == "WFN" else f)).symlink_to(inner / f)
        for f in ("eps0mat", "epsmat"):
            if eps is not None and (eps / f).exists():
                (sig / f).symlink_to(eps / f)
        lines = [line for line in _with_override(list(entry["sigma"]))
                 if line.split()[0] not in ("band_index_min", "band_index_max")]
        lines += [f"band_index_min {lo}", f"band_index_max {hi}"]
        text = "\n".join(lines) + "\nbegin kpoints\n" + "".join(f"  {k[0]:.9f}  {k[1]:.9f}  {k[2]:.9f}  1.0\n"
                                                              for k in kpoints) + "end\n"
        if hf:
            text += (f"qgrid {self.n} {self.n} {self.n}\nbegin qpoints\n  0.000000000  0.000000000  0.000000000  1.0  1\n"
                     + self._qlist() + "end\n")
        (sig / "sigma.inp").write_text(text)
        _run_tool(sig, "sigma", _mpi([str(BGW_BIN / "sigma.cplx.x")], SIGMA_RECOMPUTE_RANKS), time_left())
        return parse_sigma_hp((sig / "sigma_hp.log").read_text(errors="replace"))


def _row_deviations(theirs: dict[int, dict[str, float]], ours: dict[int, dict[str, float]]) -> list[tuple]:
    """(|deviation|, band, quantity, theirs, ours) for every band both blocks list: SX-X + CH and E_QP - E_MF
    (Eqp0 and Eqp1) where both have them."""
    out = []
    for band in sorted(set(theirs) & set(ours)):
        a, b = theirs[band], ours[band]
        if all(c in a and c in b for c in RECOMPUTE_COLUMNS):
            sa, sb = sum(a[c] for c in RECOMPUTE_COLUMNS), sum(b[c] for c in RECOMPUTE_COLUMNS)
            out.append((abs(sa - sb), band, " + ".join(RECOMPUTE_COLUMNS), sa, sb))
        for column in ("Eqp0", "Eqp1"):
            if column in a and column in b:
                da, db = a[column] - a["Emf"], b[column] - b["Emf"]
                out.append((abs(da - db), band, f"{column} - Emf", da, db))
    return out


def _cbm_distance(c: np.ndarray) -> float:
    """How far a k-point (crystal coordinates of the verifier's cell) lies from the CBM_WINDOW stretch of the
    Gamma-X lines, over its symmetry images and reciprocal-lattice translations, in units of |Gamma-X|."""
    unit = VERIFIER_BASIS / (2 * math.pi / ALAT_BOHR)
    cart = c @ unit
    best = math.inf
    for op in _CUBIC_OPS:
        r = cart @ op
        for g in itertools.product((-1, 0, 1), repeat=3):
            x, y, z = r + np.array(g, float) @ unit
            z0 = min(max(z, CBM_WINDOW[0]), CBM_WINDOW[1])
            best = min(best, math.sqrt(x * x + y * y + (z - z0) ** 2))
    return best


def _recompute_points(targets: dict, n: int) -> list[KPoint]:
    """The Sigma k-points the verifier recomputes: every distinct one while their number times n^3 stays within
    SIGMA_K_BUDGET (a full grid up to 6x6x6); beyond it Gamma, then the points nearest the CBM (the corrections
    the indirect gap interpolates from) up to the budget."""
    points = sorted(set(targets.values()))
    if len(points) * n ** 3 <= SIGMA_K_BUDGET:
        return points
    gamma = [q for q in points if max(abs(v) for v in q) < 1e-9]
    rest = sorted((q for q in points if q not in gamma), key=lambda q: _cbm_distance(np.array(q)))
    keep = max(1, SIGMA_K_BUDGET // n ** 3)
    return (gamma + rest)[:keep]


def _bgw_error(exc: RuntimeError) -> str:
    """The step and BerkeleyGW's own error line of a failed run (_run_tool's or _run_pw's message)."""
    text = str(exc)
    errors = [line.strip() for line in text.splitlines() if "ERROR" in line or "Error" in line]
    return text.splitlines()[0].strip() + (f" ({errors[0][:200]})" if errors else "")


def _production_order(entry: dict[str, Any], chains: list[tuple[str, int]]) -> tuple[int, int]:
    """How far a pair is from the delivered production chain, for ranking: whether its band counts exceed every
    delivered WFN's (it cannot have run on them), then how few directory levels its decks share with the
    pw2bgw inputs of that chain."""
    if not chains:
        return (0, 0)
    bands = max(_value(entry["sigma"], "number_bands", 0) or 0, _value(entry["epsilon"], "number_bands", 0) or 0)
    fits = bands <= max(nbnd for _, nbnd in chains)
    near = max(min(_common_parts(entry["sigma_inp"], d + "/x"), _common_parts(entry["epsilon_inp"] or entry["sigma_inp"], d + "/x"))
               for d, _ in chains)
    return (0 if fits else 1, -near)


def band_variants(entry: dict, pairs: list[Wavefunction], grid: int, shift: tuple, dropped: list[str]) -> list[dict]:
    """Try distinct supported native defaults against the log, shared WFNs first."""
    defaults = {}
    for key, offset in (("sigma", (0.0, 0.0, 0.0)), ("epsilon", shift)):
        if not entry[key + "_inp"] or _value(entry[key], "number_bands") is not None:
            continue
        choices = sorted({pair.bands - 1 for pair in pairs if pair.grid == grid and
                          _same_k(pair.offset, offset) and pair.bands > VBM_BAND})
        if not choices:
            dropped.append(f"{entry[key + '_inp']}: cannot infer number_bands; no matching QE/pw2bgw WFN "
                           f"on grid {grid} with offset {offset}")
            return []
        defaults[key] = choices
    combinations = sorted(itertools.product(*defaults.values()), key=lambda counts: len(set(counts)))
    variants = []
    for counts in combinations[:MAX_RECOMPUTES]:
        variant = dict(entry, default_candidates=defaults)
        for key, count in zip(defaults, counts):
            variant[key] = entry[key] + [f"number_bands {count}"]
        variants.append(variant)
    return variants


def sigma_recompute_gate(valid: list[dict[str, Any]], decks_: dict[str, str], pseudo_dir: Path,
                         report: dict[str, Any], setting: tuple[float, str],
                         clock: dict[str, float] | None = None,
                         keep: dict[str, Any] | None = None, max_grid: int | None = None,
                         g0w0: bool = False) -> list[dict[str, Any]]:
    """Sigma's numbers are a calculation's at the delivery's own declared settings: the verifier runs epsilon
    and Sigma itself (SigmaRecompute) with the delivered (sigma.inp, epsilon.inp) pairs recompute_settings
    ranks (number_bands, where a deck leaves it out, BerkeleyGW's default from the delivered WFN deck), on the
    pair's epsilon q-grid (else the eqp file's own grid, else the coarse grid X at Gamma matched), which must
    hold every eqp k-point, with epsilon's WFN offset as a delivered pw2bgw WFN/WFNq pair has it (wfn_shifts),
    at the SCF setting the DFT gate matched, for every band the eqp file lists. Each pair is screened at Gamma
    (its epsilon run kept for the others that share it); the first whose Gamma block agrees within
    SIGMA_RECOMPUTE_MATCH is run at the other eqp k-points (_recompute_points: all of them within
    SIGMA_K_BUDGET), and SX-X + CH and E_QP - E_MF of every band must agree there too, bands 4 and 5 at every
    k-point compared. At most MAX_RECOMPUTES pairs are screened per eqp file, and once RECOMPUTE_BUDGET seconds
    have passed since `clock["started"]` (one budget for every eqp file and every call that shares the clock)
    only each sigma deck's first own-chain pair still is, so test decks screened first cannot keep the production
    pair out; every run stops at RECOMPUTE_BOUND (time_left). With `max_grid`, an eqp file or epsilon q-grid
    denser than max_grid^3 (the coarse grids a Task's instruction allows) is not recomputed and fails. Returns the passing eqp files; `keep`, if given,
    receives for each of them the deciding run's files (SCF, WFN_inner, epsilon) under its file name, with the
    ExitStack that removes them, for a later step that closes it."""
    matrix = crystal_map(decks_)
    problems: list[str] = []
    passing = []
    reports = report["sigma_recompute"] = []
    pairs = wfn_pairs(decks_, setting[0])
    chains = {}
    for pair in pairs:
        chains.setdefault(pair.grid, []).append((str(Path(pair.converter).parent), pair.bands))
    clock = clock if clock is not None else {}
    started = clock.setdefault("started", time.monotonic())
    for sig in valid:
        xv = sig["report"].get("gamma_x_vxc", {})
        n_x = int(str(xv.get("x_closest_grid", "0x")).split("x")[0])
        n_eqp = _coarse_grid(np.array(list(sig["kpoints"])) @ matrix)
        listed = sorted({b for bands in sig["kpoints"].values() for (spin, b) in bands if spin == 1})
        band_range = (listed[0], listed[-1]) if listed else (1, 8)
        dropped: list[str] = []
        entries = recompute_settings(decks_, sig["kpoints"], sig.get("header"), dropped, g0w0=g0w0)
        summary: dict[str, Any] = {"eqp_file": sig["file"], "log_header": sig.get("header", {}), "bands": list(band_range),
                                   "dropped": dropped, "attempts": []}
        reports.append(summary)
        attempts = []
        for entry in entries:
            n = entry["qgrid"] or (n_eqp if n_eqp and n_eqp > 1 else n_x)
            if not n or n < 1:
                continue
            for shift in wfn_shifts(decks_, n):
                for variant in band_variants(entry, pairs, n, shift, dropped):
                    if g0w0:
                        benchmark = benchmark_diagnostics(dict(variant, grid=n))
                        if not benchmark["eligible"]:
                            dropped.append(f"{variant['sigma_inp']} + {variant['epsilon_inp']}: "
                                           + "; ".join(benchmark["problems"]))
                            continue
                    attempts.append((variant, n, shift))
        # own-chain pairs before cross pairs; among each, the pairs nearest the delivered production chain first
        attempts.sort(key=lambda attempt: (attempt[0].get("cross", False),
                                           _production_order(attempt[0], chains.get(attempt[1], []))))
        if not attempts:
            problems.append(f"{sig['file']}: no delivered sigma*.inp and epsilon*.inp pair to recompute "
                            + (f"({dropped[0]})" if dropped else "(none lists Gamma and only this eqp file's k-points)"))
            continue
        if max_grid and n_eqp and n_eqp > max_grid:
            summary["problem"] = (f"its k-points are a {n_eqp}x{n_eqp}x{n_eqp} grid, denser than the "
                                  f"{max_grid}x{max_grid}x{max_grid} the instruction allows, and are not recomputed")
            problems.append(f"{sig['file']}: {summary['problem']}")
            continue
        ceiling = [f"{e['sigma_inp']} + {e['epsilon_inp']}" for e, _, _ in attempts[MAX_RECOMPUTES:]]
        summary["not_tried"] = list(ceiling)
        # each sigma deck's first own-chain pair is screened whatever the budget
        exempt, decks_seen = set(), set()
        for i, (entry, _, _) in enumerate(attempts):
            if not entry.get("cross") and entry["sigma_inp"] not in decks_seen:
                decks_seen.add(entry["sigma_inp"])
                exempt.add(i)
        gamma_key = next((k for k in sig["kpoints"] if max(abs(v) for v in k) <= K_COORD_MATCH), None)
        with contextlib.ExitStack() as stack:
            runs: dict[int, SigmaRecompute] = {}
            for i, (entry, n, shift) in enumerate(attempts[:MAX_RECOMPUTES]):
                if summary["attempts"] and time.monotonic() - started > RECOMPUTE_BUDGET and i not in exempt:
                    summary["not_tried"] = summary["not_tried"][:len(summary["not_tried"]) - len(ceiling)] + \
                        [f"{entry['sigma_inp']} + {entry['epsilon_inp']}"] + ceiling
                    summary["not_tried_reason"] = f"past {RECOMPUTE_BUDGET} s"
                    continue
                if max_grid and n > max_grid:
                    dense = (f"the epsilon q-grid is {n}x{n}x{n}, denser than the {max_grid}x{max_grid}x{max_grid} the "
                             "instruction allows, and is not recomputed")
                    summary["attempts"].append({"sigma_inp": entry["sigma_inp"], "epsilon_inp": entry["epsilon_inp"],
                                                "grid": f"{n}x{n}x{n}", "problem": dense})
                    problems.append(f"{sig['file']}: {dense}")
                    continue
                rep: dict[str, Any] = {"sigma_inp": entry["sigma_inp"], "epsilon_inp": entry["epsilon_inp"],
                                       "grid": f"{n}x{n}x{n}", "epsilon_wfn_offset": list(shift),
                                       "sigma_keywords": entry["sigma"], "epsilon_keywords": entry["epsilon"],
                                       "default_candidates": entry["default_candidates"]}
                summary["attempts"].append(rep)
                t0 = time.monotonic()
                try:
                    if n not in runs:
                        runs[n] = SigmaRecompute(Path(stack.enter_context(tempfile.TemporaryDirectory(prefix="silicon-sigma-"))),
                                                 pseudo_dir, setting, n)
                    run = runs[n]
                    run.ensure_grid()
                    classes: dict[tuple, KPoint] = {}
                    for q in run.grid:
                        classes.setdefault(next(iter(_grid_classes(np.array([q]), n))), q)
                    targets, off_grid = {}, []
                    for k in sig["kpoints"]:
                        c = np.array(k) @ matrix
                        cls = next(iter(_grid_classes(np.array([np.round(c * n) / n]), n)))
                        if np.max(np.abs(c * n - np.round(c * n))) > 1e-3 or cls not in classes:
                            off_grid.append(list(k))
                        else:
                            targets[k] = classes[cls]
                    if off_grid:
                        rep["problem"] = (f"{len(off_grid)} of the eqp file's {len(sig['kpoints'])} k-points are not on the "
                                          f"{n}x{n}x{n} grid the verifier's Sigma runs on and cannot be compared "
                                          f"({', '.join(str(k) for k in off_grid[:4])}{' ...' if len(off_grid) > 4 else ''})")
                        problems.append(f"{sig['file']}: {rep['problem']}")
                        continue
                    if gamma_key is None or gamma_key not in targets:
                        rep["problem"] = "no Gamma point to compare"
                        problems.append(f"{sig['file']}: {rep['problem']}")
                        continue
                    gamma_q = targets[gamma_key]
                    ours = {tuple(round(v, 6) for v in k): rows
                            for k, _, rows in run.sigma(entry, shift, [gamma_q], band_range)}
                    dev = _row_deviations(sig["blocks"][gamma_key], ours.get(tuple(round(v, 6) for v in gamma_q), {}))
                    rep["gamma_deviation_ev"] = max(dev)[0] if dev else None
                    if not dev or max(dev)[0] > SIGMA_RECOMPUTE_MATCH:
                        worst = max(dev) if dev else None
                        rep["problem"] = ("the verifier's Sigma gave no Gamma block" if worst is None else
                                          f"band {worst[1]} at Gamma: {worst[2]} {worst[3]:+.3f} eV in the log, {worst[4]:+.3f} eV "
                                          f"in the verifier's Sigma (tolerance {SIGMA_RECOMPUTE_MATCH} eV)")
                        problems.append(f"{sig['file']}: {rep['problem']}")
                        continue
                    budgeted = _recompute_points(targets, n)
                    chosen = [q for q in budgeted if q != gamma_q]
                    rep["k_points_recomputed"] = f"{len(chosen) + 1} of {len(set(targets.values()))}"
                    rep["k_points_not_compared"] = [list(k) for k, q in targets.items() if q not in budgeted]
                    rep["screening_seconds"] = round(time.monotonic() - t0, 1)
                    if chosen:
                        for k, _, rows in run.sigma(entry, shift, chosen, band_range):
                            ours[tuple(round(v, 6) for v in k)] = rows
                    deviations, missing = [], []
                    for k, q in targets.items():
                        mine = ours.get(tuple(round(v, 6) for v in q))
                        if mine is None or k not in sig["blocks"]:
                            if q in budgeted:
                                missing.append(list(k))
                            continue
                        theirs = sig["blocks"][k]
                        if not all(b in theirs and b in mine for b in (VBM_BAND, CBM_BAND)):
                            missing.append(list(k))
                        deviations += [d + (k,) for d in _row_deviations(theirs, mine)]
                except subprocess.TimeoutExpired as exc:
                    rep["problem"] = timeout_problem(exc)
                    problems.append(f"{sig['file']}: {rep['problem']}")
                    continue
                except RuntimeError as exc:
                    rep["problem"] = f"BerkeleyGW did not run with these settings: {_bgw_error(exc)}"
                    problems.append(f"{sig['file']}: {rep['problem']}")
                    continue
                finally:
                    rep["seconds"] = round(time.monotonic() - t0, 1)
                rep["k_points_compared"] = len({d[-1] for d in deviations})
                if missing:
                    rep["problem"] = f"bands {VBM_BAND} and {CBM_BAND} not compared at k = {missing[0]}"
                    problems.append(f"{sig['file']}: {rep['problem']}")
                    continue
                worst = max(deviations)
                rep.update(max_deviation_ev=worst[0], worst_band=worst[1], worst_quantity=worst[2],
                           worst_k=list(worst[5]), delivered=worst[3], verifier=worst[4])
                if worst[0] <= SIGMA_RECOMPUTE_MATCH:
                    summary["matched"] = dict(entry, grid=n, shift=shift)
                    passing.append(sig)
                    if keep is not None:
                        keep[sig["file"]] = dict(run=run, entry=entry, shift=shift, n=n, targets=dict(targets),
                                                 stack=stack.pop_all())
                    break
                rep["problem"] = (f"band {worst[1]} at k = {list(worst[5])}: {worst[2]} {worst[3]:+.3f} eV in the log, "
                                  f"{worst[4]:+.3f} eV in the verifier's Sigma (tolerance {SIGMA_RECOMPUTE_MATCH} eV)")
                problems.append(f"{sig['file']}: {rep['problem']}")
    if passing:
        return passing
    raise Fail("Sigma recompute: " + recompute_failure(reports, problems))


def recompute_failure(reports: list[dict[str, Any]], problems: list[str]) -> str:
    """Every attempted (sigma.inp, epsilon.inp) pair with its outcome, and the delivered pairs not tried."""
    parts = []
    for summary in reports:
        tried = [f"{a['sigma_inp']} + {a['epsilon_inp']} ({a['grid']}): {a.get('problem', 'agreed')}"
                 for a in summary["attempts"]]
        text = f"{summary['eqp_file']}: " + ("; ".join(tried) if tried else summary.get("problem", "no pair tried"))
        if summary.get("dropped"):
            text += f"; left out: {'; '.join(summary['dropped'][:6])}" + (" ..." if len(summary["dropped"]) > 6 else "")
        if summary.get("not_tried"):
            why = summary.get("not_tried_reason", f"at most {MAX_RECOMPUTES} pairs are screened")
            text += f"; not tried ({why}): {', '.join(summary['not_tried'])}"
        parts.append(text)
    return " | ".join(parts) if parts else (problems[0] if problems else "nothing to compare")
