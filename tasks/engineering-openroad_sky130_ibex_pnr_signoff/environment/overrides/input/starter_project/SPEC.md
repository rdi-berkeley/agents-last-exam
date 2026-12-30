# Implementation Contract

All targets below apply to the nominal corner **`sky130_fd_sc_hd__tt_025C_1v80`** (typical-typical, 25 °C, 1.80 V). Single-corner signoff only. No multi-mode.

## Design Under Test

- Block: `ibex_core` (lowRISC/ibex 32-bit RV32IMC, two-stage pipeline)
- Source: `flow/designs/sky130hd/ibex/src/ibex_sv/` — vendored by OpenROAD-flow-scripts (the ORFS install in `/OpenROAD-flow-scripts`, source commit 3adda8b9)
- Top module: `ibex_core`
- Primary clock: `clk_i`

## Physical Targets

| Parameter | Target | Tolerance | How measured |
|---|---|---|---|
| Clock period on `clk_i` | **12.0 ns (83.3 MHz)** | exact — SDC is frozen | from `constraint.sdc` |
| Die area | **~290 000 µm²** (reference-anchored) | ± 8 % | from `DIEAREA` in `6_final.def` |
| Total power (dynamic + leakage) | **~23 mW** (reference-anchored) | ± 15 % | from `6_finish.rpt`, "Total" row in the `report_power` section |
| Setup worst slack | **≥ 0.0 ns** | hard | `6_report.json`, `finish__timing__setup__ws` |
| Setup TNS | **= 0.0 ns** | hard | `6_report.json`, `finish__timing__setup__tns` |
| Hold worst slack | **≥ 0.0 ns** | hard | `6_report.json`, `finish__timing__hold__ws` |
| Hold TNS | ≥ −5 ps (−0.005 ns) | soft tolerance | `6_report.json`, `finish__timing__hold__tns` |
| KLayout DRC violation count | **0** | hard | `6_drc_count.rpt` (count from `6_drc.lyrdb`) |
| KLayout LVS | **Netlists match** | required | `6_lvs.log`; a mismatch earns only partial verdict credit |

Nominal DRC must report zero and nominal LVS must match. Otherwise the reward is capped at 0.50, even if a report is absent. Clearing this cap is not full physical closure. Both seeds must meet all targets.

Timing uses all constrained groups of the frozen single-clock (`clk_i`) design. Full credit requires zero corresponding `finish__timing__drv__{setup,hold}_violation_count` and no `VIOLATED` path in the corresponding final max/min section. Rounded zero or a positive first group does not establish closure. Hold earns 5 points for meeting both hold targets with no violations, otherwise 3 if worst slack is at least −0.05 ns and the measurements are available, else 0. Both rebuilds enable final metrics and disable the optional equivalence check.

## Reproducible pass handoff

Retain 1–12 configuration/report pairs in `flow/logs/sky130hd/ibex/base/`. Compare your choice to the starter or to other candidates. Include the settings and reports for alternatives whose final results you rely on; a pass need not meet every target. The budget applies to the submitted pairs, not all local invocations. Keep scratch experiments under `output/workspace/`; unstamped attempts and separate diagnostics need not be submitted.

`./run_flow.sh run` collects `config.mk.pass<N>` and `pass<N>.stamp`. Use fresh stage outputs after changing settings. Equivalent records from the same pinned flow are accepted. The stamp contains a UTC time (`YYYY-MM-DDTHH:MM:SSZ`) followed by JSON with `power_mw`, `die_area_um2`, `setup_wns_ns`, `setup_tns_ns`, `hold_wns_ns`, `hold_tns_ns`, `drc_count` and Boolean `lvs_match`. The slack fields are **worst slack**, not WNS clipped to zero. For an older UTC-only stamp, report at least total power and one worst slack numerically in the corresponding journal section. Include the other measurements you used. A timestamp alone earns nothing.

For handoff credit the reports must reproduce. The evaluator checks retained final settings against its nominal rebuild; for an additional trial of the final settings under the evaluator's seed override, mark the pass heading `perturbed`. It also rebuilds one distinct alternative when present (or the base of an untested final). Other alternatives are checked for consistency, not independently replayed. Reporting tolerances are 0.005 ns, 1 µm² and 0.05 mW (0.5 mW at 100 mW or above); DRC and LVS are exact. These allowances cover printed precision, not physical target misses. Neither the records nor the journal certify local execution.

Each rebuild is limited to 3 hours (10,800 s). Available nominal reports earn credit; the perturbed rebuild must finish for robustness credit.

## Journal

`JOURNAL.md` must have one numbered section per retained pass, even an unchanged repeat: `## Pass 1` for the first retained pass, and so on. Descriptive suffixes are allowed. Numbering by snapshot index or including unstamped attempts in order is also accepted. Label these fields (bold optional):

1. **Observation** — which report(s) you inspected and what you found (quote line numbers or metric values)
2. **Hypothesis** — which physical-design effect you think causes the violation
3. **Change** — variables changed since the previous retained pass (the starter for Pass 1), as `VARIABLE: before → after`; for a variable the previous configuration did not set, the before value is `unset` or its default
4. **Result** — current downstream measurements and what improved or regressed relative to the baseline

For **Result**, quote at least one downstream measurement. Use `key=value` for current values, e.g. `setup_wns_ns=<number>` or `power_mw=<number>`. Simple prose such as `power <number> mW`, `hold WS <number> ns`, `DRC <count>` or `LVS match` also works. All recognized current values must agree. Put previous values, targets or component breakdowns on a separate `Comparison:` line to avoid ambiguity. An unchanged repeat may refer to identical metrics. Observations can describe earlier reports or the current pass; for the first pass you may also diagnose the starter settings.

The evaluator checks section coverage, result consistency and `before → after` fidelity. A change list alone earns no journal credit. Literal `=` and `:=` set the value; `?=` applies only if the name was not already assigned (even an empty assignment defines it). The final settings are matched to **any** retained snapshot, not necessarily the last. If they differ from all trials, add `## Untested final from Pass N` with the changes from that pass and your rationale on a separate line; do not claim a measured outcome for the untested changes. A missing or inconsistent selected/base report cannot support handoff credit. The physical gates still use only the two final rebuilds.

## Corner / Variation Robustness

All physical targets above must remain satisfied with a different tool random seed. The pinned OpenROAD-flow-scripts version exposes the routing seed as `OR_SEED`, which changes detailed routing only when `OR_K` is above 0. The evaluator's second rebuild sets `OR_SEED=20260417 OR_K=1.0` on the make command line (`OR_SEED=20260418` if your `config.mk` sets `OR_SEED=20260417`).
