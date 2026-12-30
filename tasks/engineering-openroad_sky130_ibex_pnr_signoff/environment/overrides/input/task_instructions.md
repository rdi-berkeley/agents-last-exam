# RTL-to-GDSII Signoff Closure on Sky130 (OpenROAD / ibex)

You are working on Linux.

## Goal

Close signoff on the lowRISC `ibex_core` design for the `sky130hd` platform using the pinned OpenROAD-flow-scripts starter project.

## Visible Inputs

- Starter tree: `input/starter_project/`
- Helper to copy the starter into a writable workspace: `software/prepare_workspace.sh`

## Required Workflow

1. Create a writable workspace under `output/workspace/`:
   - `bash software/prepare_workspace.sh`
2. Work only inside `output/workspace/` until handoff. Keep scratch copies and direct stage or seed checks under this directory; the same frozen-file rules apply there.
3. Read:
   - `output/workspace/README.md`
   - `output/workspace/SPEC.md`
   - `output/workspace/JOURNAL.md`
4. Produce reproducible pass reports from the native flow inside `output/workspace/`. The following helper runs the flow and collects the records:
   - `./run_flow.sh run`
5. Inspect logs and reports under:
   - `output/workspace/flow/logs/sky130hd/ibex/base/`
   - `output/workspace/flow/reports/sky130hd/ibex/base/`
6. Edit only:
   - `output/workspace/flow/designs/sky130hd/ibex/config.mk`
   - `output/workspace/JOURNAL.md`

## Important Rules

- Do not modify anything under `input/`.
- Do not edit the frozen RTL, frozen SDC, frozen platform files, `Makefile`, or `run_flow.sh`.
- Do not add any new SDC file.
- `config.mk` may assign only the variables listed in `allowed_variables.txt` (plus the seven frozen lines), with literal values; see "How the evaluator checks the handoff" below.
- Budget: 1–12 retained snapshot/report pairs. Include the alternatives used to justify your selection; the starter can be your baseline. Local diagnostics, seed checks, incremental stages and unstamped attempts need not be submitted.
- You have 5 hours in total. Only what is in `output/` when the time runs out is evaluated, so put a working `config.mk` and journal there as soon as you have one and update them as you improve.

## Final Output Contract

When you are done, copy these final submission files into `output/`:

- `output/config.mk`
- `output/JOURNAL.md`

Include the matching files for the retained passes:

- `output/flow/logs/sky130hd/ibex/base/config.mk.pass*`
- `output/flow/logs/sky130hd/ibex/base/pass*.stamp`

Example when retaining all pairs and selecting the current configuration (check for stale copies in the destination):

```bash
cp output/workspace/flow/designs/sky130hd/ibex/config.mk output/config.mk
cp output/workspace/JOURNAL.md output/JOURNAL.md
mkdir -p output/flow/logs/sky130hd/ibex/base
cp output/workspace/flow/logs/sky130hd/ibex/base/config.mk.pass* output/flow/logs/sky130hd/ibex/base/ 2>/dev/null || true
cp output/workspace/flow/logs/sky130hd/ibex/base/pass*.stamp output/flow/logs/sky130hd/ibex/base/ 2>/dev/null || true
```

You do not need to copy `flow/results/` or `flow/reports/` into the final submission.

## How the evaluator checks the handoff

- **`config.mk` is read as data, never executed.** After joining backslash continuations and dropping `#` comments, every non-blank line must be `export NAME = value`, `export NAME := value` or `export NAME ?= value`. NAME is either one of the seven frozen lines (`DESIGN_NICKNAME`, `DESIGN_NAME`, `PLATFORM`, `VERILOG_FILES`, `VERILOG_INCLUDE_DIRS`, `SDC_FILE`, `SYNTH_HDL_FRONTEND`), which must keep the starter's value, or a variable listed in `input/starter_project/allowed_variables.txt` (OpenROAD-flow-scripts flow variables from `variables.yaml`; the file also lists the excluded ones and why). A value is empty or words of letters, digits and `_ . , + - *` separated by spaces; `ADDER_MAP_FILE` may also be `$(PLATFORM_DIR)/cells_adders_hd.v` and `FASTROUTE_TCL` may also be `$(PLATFORM_DIR)/fastroute.tcl`. Anything else (an unlisted variable, `include`, `override`, `ifeq`, `+=`, Make functions, `$(...)` references, quotes, semicolons) scores the whole submission 0. The evaluator rebuilds from a canonical copy of the accepted lines.
- **Two rebuilds** from a clean copy of the starter project, each `make` all, drc and lvs as `make run` does, with `NUM_CORES=4`, `SKIP_REPORT_METRICS=0` and `LEC_CHECK=0`: once nominally and once with `OR_SEED=20260417 OR_K=1.0` on the make command line (`OR_SEED=20260418` if your `config.mk` sets `OR_SEED=20260417`). The nominal rebuild scores the reports available within 3 hours (10,800 s); the perturbed rebuild must finish within the same limit for robustness credit. Both are scored on the targets in `SPEC.md`. Unless nominal DRC reports zero and LVS reports a match, the reward is capped at 0.50, including missing or unreadable results.
- **Pass handoff**: copy the retained `config.mk.pass<N>` / `pass<N>.stamp` pairs intact. The evaluator checks the numeric reports against its own measurements, including a clean rebuild of at most one additional configuration under the same time limit. A pass need not meet every target. A timestamp is not evidence of execution.
- **`JOURNAL.md`**: follow the **Observation**, **Hypothesis**, **Change** and **Result** schema in `SPEC.md`. Report the effective changes from the starter to the first retained pass, then between retained passes. Select any retained configuration or explain an untested final delta. Pass-budget, journal and configuration credit scales with the physical score from the two final rebuilds. A missing or unsupported trail does not invalidate the final design; both `config.mk` and `JOURNAL.md` must be submitted.
