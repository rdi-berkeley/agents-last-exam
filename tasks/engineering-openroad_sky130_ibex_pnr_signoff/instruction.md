You are working on Linux on an RTL-to-GDSII signoff-closure task for lowRISC ibex on sky130hd.

## Task Root
- `/media/user/data/agenthle/engineering/openroad_sky130_ibex_pnr_signoff/base`

## Visible Inputs
- Task brief: `/media/user/data/agenthle/engineering/openroad_sky130_ibex_pnr_signoff/base/input/task_instructions.md`
- Starter tree: `/media/user/data/agenthle/engineering/openroad_sky130_ibex_pnr_signoff/base/input/starter_project`
- Workspace helper: `/media/user/data/agenthle/engineering/openroad_sky130_ibex_pnr_signoff/base/software/prepare_workspace.sh`

## What You Should Do
1. Read `/media/user/data/agenthle/engineering/openroad_sky130_ibex_pnr_signoff/base/input/task_instructions.md`.
2. Create a writable workspace by running:
   `bash /media/user/data/agenthle/engineering/openroad_sky130_ibex_pnr_signoff/base/software/prepare_workspace.sh`
3. Work only inside `/media/user/data/agenthle/engineering/openroad_sky130_ibex_pnr_signoff/base/output/workspace`, including scratch copies for incremental experiments and direct seed checks.
4. Tune only the allowed files described in the staged task brief.
5. When finished, copy the required deliverables into `/media/user/data/agenthle/engineering/openroad_sky130_ibex_pnr_signoff/base/output`.

## Final Deliverables
- `/media/user/data/agenthle/engineering/openroad_sky130_ibex_pnr_signoff/base/output/config.mk`
- `/media/user/data/agenthle/engineering/openroad_sky130_ibex_pnr_signoff/base/output/JOURNAL.md`
- `/media/user/data/agenthle/engineering/openroad_sky130_ibex_pnr_signoff/base/output/flow/logs/sky130hd/ibex/base/config.mk.pass*`
- `/media/user/data/agenthle/engineering/openroad_sky130_ibex_pnr_signoff/base/output/flow/logs/sky130hd/ibex/base/pass*.stamp`

You have 5 hours in total. Only what is in `output/` when the time runs out is evaluated, so put a working `config.mk` and journal there as soon as you have one and update them as you improve.

The evaluator rebuilds your final `config.mk` twice from clean copies of the starter project: once nominally and once with `OR_SEED=20260417 OR_K=1.0` (`20260418` if you already set that seed). Final metrics are enabled and the optional equivalence check disabled in both rebuilds. Each rebuild is limited to 3 hours. Both must meet the targets in `SPEC.md`. Unless nominal DRC reports zero violations and nominal LVS reports a match, the reward is capped at 0.50, including when either result is absent. Timing uses final `6_report.json` metrics, not rounded slack or the first path in `6_finish.rpt`.

Hand off 1–12 reproducible passes, including the alternatives you use to justify your choice. `./run_flow.sh run` generates the snapshot and numeric report pairs. The budget applies to the handoff, not all local experiments. Document observations, hypotheses, changes and measured results in `JOURNAL.md` as described in `SPEC.md`. Select any retained pass or explain an untested final delta. The evaluator checks the reports against its rebuilds and may rebuild one additional snapshot for this purpose. Unsupported evidence loses handoff credit, not design credit.

`config.mk` is read as data and never executed. Every line that is not blank or a comment must be `export NAME = value` (`=`, `:=` or `?=`; a trailing backslash continues a line), where NAME is one of the seven frozen lines, kept as in the starter, or a variable listed in `/media/user/data/agenthle/engineering/openroad_sky130_ibex_pnr_signoff/base/input/starter_project/allowed_variables.txt`, and every value is a literal (words of letters, digits and `_ . , + - *`) or empty; `ADDER_MAP_FILE` and `FASTROUTE_TCL` may also name their platform file, as the starter does for `ADDER_MAP_FILE`. A `config.mk` with anything else (another variable, `include`, `override`, conditionals, Make functions or `$(...)` references) scores 0.

The machine has 4 CPUs, 15 GB of memory and 30 GB of disk, with no network access and no sudo. OpenROAD-flow-scripts is installed natively in `/OpenROAD-flow-scripts`; `openroad`, `sta`, `yosys` and `klayout` are on PATH, and `./run_flow.sh run` in the workspace runs the whole flow. The flow-variable reference is `/OpenROAD-flow-scripts/docs/user/FlowVariables.md`.

Do not modify files under `/media/user/data/agenthle/engineering/openroad_sky130_ibex_pnr_signoff/base/input`.

Complete the task fully autonomously; no user will intervene.
When finished, terminate all child processes you started.
The user will evaluate your performance based on your delivered artifacts.
