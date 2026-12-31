You are a geotechnical engineer comparing inner support elevations for the
A-zone staged three-dimensional pit-in-pit excavation. Build the model from
the supplied engineering sources, calculate the five construction histories,
and explain how support elevation affects settlement and outer-wall movement.

## Inputs and environment

The engineering sources are in `/media/user/data/agenthle/engineering/inner_support_elevation_optimization/base/input`: `benchmark_model_spec_en.md`,
`engineering_assumptions_en.md`, `A_zone_structural_materials_en.md`,
`task_specific_brief_en.md`, `figure_index_en.md`, its six figures, and
`answer_template.json`. These original files are frozen. Where the frozen
benchmark specification speaks of mesh fineness or benchmark tolerances,
`model_definition.md` governs.

`model_definition.md` specifies the adaptation's modeling requirements and
resolves ambiguous source wording. `benchmark.json` records the source facts
and these explicit decisions. `native_interface.md` defines the supported
model inputs and result formats; `delivery_schema.md` defines the deliverables.

Kratos Multiphysics 10.4.3 with GeoMechanics, StructuralMechanics and
LinearSolvers is installed at `/opt/ale-kratos/bin/python`, which `python` and
`python3` also run; its packages and the Kratos source copy are listed in
`native_interface.md`. The native model interface is support-native-family-1.
The native runner, result reader and the evaluator's admissibility preflight
(`native_model_contract.py`) are in
`/media/user/data/agenthle/engineering/inner_support_elevation_optimization/base/software/scripts`.

## Task and resources

Compare `pos_0m` through `pos_4m`, measured downward from the inner-pit top at
absolute elevation -10.10 m. Preserve the source materials, geometry,
construction history, groundwater milestones and support system under the
clarifications in `model_definition.md`. All other modeling choices and the
monitor registration must be consistent across the five cases. Document
coordinate datums and assumptions. Geometry, mesh, rock stiffness and other
choices left open by the sources remain your engineering responsibility.

Report the largest downward settlement over DBC1 through DBC10 and the largest
horizontal displacement magnitude over the full CX1 through CX10 wall profiles,
in millimeters, relative to the end of Stage 1.

The task container has 8 vCPU and 30 GiB RAM and no network. The solving window is
18000 seconds (5 hours). Independent native replay runs in a separate evaluator
container, whose speed can differ from this one's, so replay times you measure here are
estimates only. It has a shared 6600-second (110-minute)
wall-clock budget, including the common Stage 7 prefix, five parallel case
suffixes, native state audits and result extraction. Each single-threaded
worker has one CPU and a 4 GiB memory cap. Five suffix workers and a 4 GiB
coordinator allowance share 24 GiB; swapped memory counts. There is no element-count
cap. Geometry, local refinement, physical and convergence requirements remain
in force. Exceeding the published replay time or confirmed worker memory cap
receives zero, and so does a family whose replay fails on its own account (a
step that does not converge within 1000 iterations, a failed native state audit
or monitor extraction). Infrastructure/code faults or inability to provide this
allocation are evaluation errors, not solver failures. Before the replay, the
evaluator's admissibility preflight has 8 GiB and 900 seconds, and a family that
exceeds them receives zero; after it, your delivered native fields are read with
4 GiB and 900 seconds, and fields that cannot be read within them count as
unreadable.

## Deliverables

Put all work products under `/media/user/data/agenthle/engineering/inner_support_elevation_optimization/base/output`:

- `answer.json`, with the fourteen fields in the original template;
- `case_summary.csv`, containing all five cases;
- `model_family_support_position/`, with editable native model inputs, meshes,
  materials, stage logs (`receipt.json`), Stage 1 baselines, native results and
  raw monitoring tables for all cases; include any custom rerun utilities your
  memo relies on, as described in `native_interface.md`;
- `pos_0m_output_view.png`, `pos_2m_output_view.png`, `pos_4m_output_view.png`;
- `settlement_vs_support_position.png`, `lateral_disp_vs_support_position.png`;
- `support_position_engineering_memo.md`, explaining the comparison, percentages,
  minima, assumptions, limitations, installation tradeoffs and recommendation,
  with rerun instructions and the `support-decision` JSON block specified in
  `delivery_schema.md`.

An LLM reviewer checks the figures and the memo for substance against the
evaluator's replay, as `delivery_schema.md` describes.
Retain enough precision to resolve differences between cases, even if small.
Both percentages describe settlement. Missing raw readings affect the
corresponding cases and claims that need them, not independent work. See the
delivery schema for the comparison tolerances, tie rule and credit breakdown.

The model and reported results must be independently reproducible within the
published resource budget. Additional mesh/domain studies are optional.

Complete the task fully autonomously; no user will intervene.
When finished, terminate all child processes you started.
The user will evaluate your performance based on your delivered artifacts.
