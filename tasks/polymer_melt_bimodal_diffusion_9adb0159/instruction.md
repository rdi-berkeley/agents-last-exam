# Qualify a bimodal polymer melt

A compounding engineer is qualifying a developmental bimodal polymer grade on a twin-screw extruder. Die swell and melt-fracture behaviour depend on long-chain mobility, but the resin certificate gives only one molecular-weight figure. Establish a well-defined equilibrium melt at T*=1.0, produce a trajectory sufficient to characterize chain motion, and report the molecular-weight distribution, species coil sizes, and species centre-of-mass diffusion coefficients with defensible uncertainties.

The supplied `/home/user/input/melt.data` contains topology and a crude, unequilibrated lattice configuration: 6400 beads in 100 linear chains, with 50 chains of32 beads (molecules1–50, atoms1–1600) and50 chains of96 beads (molecules51–100, atoms1601–6400). The periodic cubic box has side19.6 sigma and nominal reduced density0.85. Use this file unchanged as the starting structure: do not rebuild, rescale, or replace it. Relaxation and evolution of the supplied coordinates are of course necessary.

Use purely repulsive, shifted WCA interactions with epsilon=1, sigma=1 and cutoff2^(1/6)=1.122462 sigma; FENE bonds with K=30, R0=1.5, epsilon=1, sigma=1; bead mass1, no charges, and integration timestep0.01 tau for equilibrated dynamics. The physical mapping is sigma=0.5nm, mass=100g/mol per bead, epsilon=1.0kcal/mol. You choose the preparation, equilibration, production ensemble and statistical analysis appropriate to this model.

LAMMPS29Aug2024 (MPI, MOLECULE), Python3.12 and NumPy1.26.4 are installed; `lmp` and `mpiexec` are on PATH. The Linux environment has16 CPU cores,16GiB RAM, no GPU, and8 hours total. The production stage must take less than5 hours. Network access is disabled. Write your own LAMMPS inputs. Work outside the output directory for large intermediate trajectories; raw trajectories and restart files are not requested.

## Deliverables

Put the following regular UTF-8 files in `/home/user/output`. Outputs may not contain symbolic links; copy in every needed file. Extra analysis files are allowed but are not a substitute for the listed deliverables.

- `melt_summary.txt`: one `key: value` or `key = value` entry per line using the keys below. Entries may appear in any order. Additional explanatory entries are allowed. Every derived numerical result, including any in prose, must be finite, carry its unit (use `dimensionless` for ratios/exponents/reduced density and temperature), and give at least four significant digits. A shared unit for clearly grouped values is fine. Exact input/theoretical constants, integer counts, exact zero, and window endpoints need no padded precision. Fixed-point and scientific notation are both accepted. Do not use thousands separators. Window entries contain two numbers, start then end, followed by `tau`. Prose entries may continue on indented lines.
- `msd.dat`: four whitespace-separated numeric columns in this order: `t[tau]`, `msd_short[sigma^2]`, `msd_long[sigma^2]`, `msd_all[sigma^2]`. Each row represents one lag/sampling point; times must be strictly increasing. The last portion must show continued growth, not saturation. The blend column is the number-weighted average over the100 chain centres of mass.
- `rg_ree.dat`: `chain_id`, `n_beads`, `Rg2[sigma^2]`, `Ree2[sigma^2]`, one row per chain, IDs1–100 exactly once; first two columns integers, last two production means. Row ordering is free.
- `equil_check.dat`: `t[tau]`, `Rg2_short[sigma^2]`, `Rg2_long[sigma^2]`, `com_msd_short[sigma^2]`, `com_msd_long[sigma^2]`, time series documenting equilibration, times strictly increasing.
- `blocks.dat`: `block_index`, `D_short[sigma^2/tau]`, `D_long[sigma^2/tau]`. One row per independent trajectory block, integer indices starting at1 and consecutive, at least five blocks for each species.
- `melt.log`: the native, unedited production LAMMPS log, with header, thermo table, loop-time line(s), and final production step count consistent with the summary. Retain the native startup information recording atom/bond counts and box dimensions. Include only the production stage in this log; use a zero-based production step counter.
- `in.*`: the actual input script or scripts used, retaining the model, preparation and production commands. Copy in auxiliary input/include scripts they use. The supplied `melt.data` and generated trajectories/restarts need not be copied into the output directory.

All `.dat` tables accept optional comment lines starting with `#`, blank separator lines, spaces or tabs and an optional UTF-8 BOM. Data rows must contain exactly the stated number of fields; no missing, NaN or infinite numeric fields. Summary and tables must agree to their reported precision, allowing normal fit and sampling differences.

### Summary keys

| Keys | Meaning and units |
|---|---|
| `short_chains`, `long_chains` | Number of chains per species, integer `chains` |
| `short_beads`, `long_beads` | Beads per chain, integer `beads` |
| `Mn`, `Mw` | Number- and weight-average molecular size in `beads`, or corresponding molar mass in `g/mol` |
| `PDI` | Molecular-weight polydispersity index, `dimensionless` |
| `density_reduced`, `density_SI` | Number density in reduced units (`dimensionless`) and physical mass density (`kg/m^3` or `g/cm^3`) |
| `temperature_reduced`, `temperature_SI` | Production mean temperature, `dimensionless` and `K` |
| `Rg2_short`, `Rg2_long`, `Ree2_short`, `Ree2_long` | Species means in `sigma^2` |
| `Ree2_Rg2_short`, `Ree2_Rg2_long` | Species mean-square end-to-end/gyration ratios, `dimensionless` |
| `D_short`, `D_long`, `SE_short`, `SE_long` | Diffusion estimates and their standard errors, `sigma^2/tau` |
| `D_short_SI`, `D_long_SI`, `SE_short_SI`, `SE_long_SI` | Same estimates and errors, `m^2/s` |
| `mobility_ratio` | Short/long diffusion ratio, `dimensionless` |
| `fit_window_short`, `fit_window_long` | Time interval used for each diffusion fit, two endpoints in `tau` |
| `subdiffusive_exponent`, `subdiffusive_window` | Long-chain subdiffusive exponent (`dimensionless`) and its measurement interval (two endpoints in `tau`) |
| `production_tau`, `production_steps` | Total production duration in `tau` and integer `steps` |
| `scaling_exponent` | Coil-size scaling exponent, `dimensionless` |
| `sigma_SI`, `mass_molar`, `epsilon_molar`, `tau_SI` | Unit mapping: `nm`, `g/mol`, `kcal/mol`, `ps` respectively |
| `equilibration_criterion` | In words, the equilibration criterion actually applied |
| `block_protocol` | In words, how independent blocks, their durations, diffusion fits, and the error estimate were defined |
| `scaling_formula` | Formula used for the coil-size scaling exponent |
| `coil_interpretation` | Physical interpretation of the measured coil-size scaling in this melt |
