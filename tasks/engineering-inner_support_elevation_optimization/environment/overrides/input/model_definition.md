# Deterministic A-zone model contract, updated 2026-12-18

This adaptation keeps the original input bytes and source manifest unchanged.
The fourteen strata, material constants, excavation depths, water milestones,
structural selfweight and five support positions retain their original values.
The following explicit task decisions control ambiguous or open source wording.
They are benchmark modeling decisions, not recovered historical definitions.

## Physics and construction

Use the supplied Kratos 10.4.3 support-native-family-1 interface in m-kN-s,
absolute upward z, with ground and initial water at +6.50 m. Soil uses native
GeoMohrCoulombLaw3D. Preserve all fourteen thicknesses, bulk weights, c, phi,
K0, nu and listed Es. Both unlisted rock moduli must exceed 46 MPa. Preserve
the fourteen native layer/property bindings and positive element volumes.
Do not cross stratum boundaries with elements. An explicitly declared
deep_rock_continuation may extend only the deepest source rock to the bottom.

C35 has E=30 GPa, nu=0.20 and weight=25 kN/m³, including actual gravity loads.
Outer/inner shell thicknesses are 1.00/0.62 m. Use bonded soil/shell translations,
native linear beams and the supplied rigid interpolation connections.
Prescribed spatially uniform hydrostatic pressure, no suction above water,
is the hydraulic model of this adaptation. One positive rectangular
engineering_choices.beam_section_m defines all non-crown members. Crowns
may have their own positive rectangular sections. Prose about alternatives
does not request a different executable operation. Other engineering_choices
text is documentation, not an executable override.

The outer base is -10.10 m, inner base -15.10 m, outer toe -26.50 m and
inner toe -21.60 m. Inner embedment is fixed at 6.50 m. Keep beta=0.30 and
n=0.40 as a rounded legacy study label; no exact n denominator is imposed.
Outer support axes are +6.50, +0.70, -3.30, -6.60 m. The one inner support
is at -10.10 minus position (0..4) m. Keep all other inputs fixed.

The supplied runner preserves the nine stages. After K0 and outer wall
construction, install the first outer support. Successive water/excavation
depths below +6.50 m are 6.3/5.8, 10.3/9.8, 13.6/13.1 and 17.1/16.6 m;
install outer supports 2..4 at the corresponding exposed levels. Stage 7
completes outer excavation. Stage 8 constructs the inner wall and crown.
Install pos_0m then; install positions 1..4 during Stage 9 when their levels
are exposed, before further excavation. Final water/excavation depths are
22.1/21.6 m. There is no fifth outer brace or second inner support.
Retain material state and installation offsets. Only a completed common
Stage 7 checkpoint may branch into independent alternatives.
Resolve every cut in the mesh, including the final inner bottom. Removed cells
must be within the cut footprint; native bottom and removed volume are checked
at each milestone against the target depth and polygon area. The depth tolerance
is 1e-7 m; the volume allowance is perimeter × plan tolerance × cut depth plus
area × depth tolerance (inner cuts measured from -10.10 m).

## Deterministic admissibility

The figures guide reconstruction. To make acceptance explicit, this adaptation
replaces visual judgments of exact digitization, member layout and monitor
symbol matching with the following admissible family. These geometric requirements define the admissible model family; they are
not surveyed coordinates or recovered source rules. The supplied
`SOFTWARE/scripts/native_model_contract.py FAMILY` runs these checks exactly as the
evaluator does before its replay and prints the reviewed geometry or the first
failed rule. `SOFTWARE` is the task software directory,
`/media/user/data/agenthle/engineering/inner_support_elevation_optimization/base/software`,
and `FAMILY` your `model_family_support_position` directory. The evaluator gives
this preflight 8 GiB of memory and 900 seconds; a family whose preflight exceeds
them receives zero.

- One plan tolerance, 1e-4 m (0.1 mm), decides what lies on a pit perimeter:
  wall-face corners, CX registrations, brace endpoints and wall attachments,
  and perimeter and crown members. The preflight, `native_member_sections.py`
  and the runner use the same value. Consecutive polygon vertices lying within
  it of the straight line through their neighbours belong to one straight side,
  so a wall panel may span such a vertex. The inner boundary and the DBC points
  must lie farther than the tolerance from the outer perimeter.

- Polygons are finite, simple, have distinct vertices without a repeated closing
  vertex, and positive area. For every polygon edge direction, form the bounding
  rectangle; choose the least-area rectangle. Outer shorter/longer dimensions
  must be 60..120 / 100..140 m; inner dimensions 25..45 / 75..105 m, inclusive.
  Outer polygon area divided by that rectangle area must be at most 0.95.
  The inner boundary lies strictly inside the outer polygon without crossings.
- Both pits lie strictly inside the rectangular domain. Its bounds match actual
  mesh nodes, top is +6.50 m and bottom contains all source strata.
- Wall faces are vertical Q4 rectangles on their excavation perimeter, covering
  every edge from the source toe to the declared shell top without gaps or
  overlapping panels. A declared crown attachment lies within its section below
  its top; signed eccentricity is permitted. Outer crown top is +7 m. Its axis
  must coincide with the first outer support (+6.50 m); inner crown axis is
  -10.10 m. Both crowns are required: an uncrowned outer shell would have to
  reach +7 m, above the +6.50 m domain top, and Stage 8 installs the inner crown
  at -10.10 m, so a family without it fails there for pos_1m to pos_4m.
- Exactly one outer and one inner brace graph is supplied. Each graph is connected
  by shared endpoint coordinates, includes perimeter waler members and contains
  a diagonal cross-pit member and at least two wall attachments. All endpoints
  lie inside or on the respective pit. Inner crown segments cover only its
  perimeter. Both the inner brace perimeter and the separate inner crown list
  must form the complete joined ring. Equivalent collinear subdivisions are
  allowed; the runner uses the brace perimeter subdivision for every Stage 8
  crown. Split all intersecting interior members at exactly shared endpoint
  coordinates, including T junctions. No free interior ends or overlapping
  spans. A strut ending on a perimeter waler can connect through the wall's
  rigid attachments. Continuous outer-waler coverage between
  registered profiles is not an additional gate in this adaptation.
- Exactly ten DBC and ten CX registrations are finite and at least 1 m apart
  within each group. DBC points are at +6.50 m, strictly outside the outer pit,
  within 15 m of its perimeter and inside the domain. CX points are on that
  perimeter with a marker elevation within -26.50..+7 m; the entire profile
  is extracted independently of that marker elevation. Their approximate drawing correspondence is documented;
  no hidden coordinate registration is graded. The frozen mapping is identical
  in all five replays.
- The local-refinement requirement remains mandatory. Compute each soil element's
  maximum horizontal vertex-pair distance and its centroid's horizontal distance
  to the nearest inner/outer perimeter. Both near (<=10 m) and far (>=20 m)
  groups must exist; near median diameter must be <=0.95 times far median.
  This explicit geometric refinement test supports tetrahedra and hexahedra.
  It is not a numerical error bound or a prescribed element count.
- Declared relative residual/displacement tolerances may not exceed 1e-6;
  absolute residual tolerance may not exceed 1e-5 and absolute displacement
  tolerance may not exceed 1e-7. Values must be finite and positive.
  Iteration count is only a work allowance; the evaluator's replay allows
  1000 nonlinear iterations per step, the most the supplied runner accepts.
  Native convergence, volumes,
  material bindings, gravity, boundaries, activation and retained history
  are checked separately on evaluator-owned native execution.

## Native replay resource policy

The task container has 8 vCPU and 30 GiB RAM. The original solver window remains
18000 seconds (5 hours). The independent native replay runs in a separate
evaluator container, which receives only the family inputs and deliverables:
`answer.json`, `case_summary.csv`, the memo, the five images, `family.json`,
`model.mdpa`, `Materials.json`, and each case's
`native_model.mdpa`, `native_nodal_fields.tsv`, raw monitor table and inspection
products, plus any inert rerun utilities listed in `native_interface.md`. It
receives no restart checkpoints. Its speed can differ from the task container's in
either direction, so replay times measured in the task container are estimates, not
guarantees. Independent native replay receives
exactly 6600 seconds (110 minutes) of wall-clock time from native replay start.
This shared budget includes computing the common Stage 7 prefix once, running
all five independent case suffixes in parallel, and native state audits and
extraction. It is not a separate allowance per case or a deadline reset after
the common prefix.

Each replay worker, including the common-prefix worker, is single-threaded
with one CPU and a 4 GiB memory cap. Five suffix workers plus the coordinator's
4 GiB allowance have a 24 GiB aggregate memory cap. The caps count anonymous
and shared memory, swapped pages included, not file cache. The
evaluator container provides headroom outside this replay allocation. The evaluator
must provide the published allocation to apply resource-exhaustion scoring.

There is no element-count cap. You may choose or revise the mesh within the
existing geometric local-refinement and accuracy requirements. The resource
limit does not relax those checks or the physics, material, construction-stage
or convergence requirements. No additional mesh/domain study is required.

Exceeding the published time budget or confirmed worker memory cap receives
zero with a resource-exhaustion receipt identifying the exhausted resource and
its limit evidence. A replay that cannot complete because of the submitted
family itself also receives zero, with a receipt naming the failure: a native
step that does not converge within the iteration allowance, K0 initialization
or hold drift beyond the runner's checks, a failed native state audit, or a
failed monitor extraction. Unexpected infrastructure or code faults, which the
evaluator checks before the replay starts, and inability to provide the
published resources remain evaluator-unavailable, not zero. A
reduced-resource or shortened diagnostic replay cannot justify zero for resource
exhaustion, regardless of whether that diagnostic reaches its own limit.

After the replay, the evaluator reads your delivered `native_model.mdpa` and
`native_nodal_fields.tsv` with one worker's 4 GiB and 900 seconds; delivered
products that cannot be checked within them count as unreadable for native
project and saved-case completeness credit.

## Observation definitions

Use all DBC1..10 and CX1..10, with displacement relative to equilibrated Stage 1.
Report in millimeters the largest downward DBC settlement and the largest
horizontal displacement magnitude along the full CX wall profiles. The CX
profiles extend from -26.50 through +7.00 m. At a shell/crown junction both
native traces belong to the profile.

Own-model replay determines the reference responses; there is no prescribed
curve or optimum. Reported results must be consistent with the complete native
fields and the fixed monitoring locations. Deliverable formats are in
delivery_schema.md.
