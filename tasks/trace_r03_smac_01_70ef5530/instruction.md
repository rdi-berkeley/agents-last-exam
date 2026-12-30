# Port-yard dispatch for two articulated rigs

Complete the shared-lane round trip for two tractor-trailer rigs using the supplied
orders, public simulation fixtures and site records. Establish starting permissions
and fit the trailer and scanner calibrations from eligible measurements. Respond
to changes in dispatch, observations and equipment occupancy. Complete both trips
or keep both rigs stationary outside the lane and demonstrate the joint scheduling
constraint. Use the supplied Gazebo Harmonic and ROS 2 Jazzy/Nav2 Smac workbench.

The extracted input is `/opt/trace/input`. Read
`/opt/trace/input/Task_Brief.txt` and `/opt/trace/input/README.txt`; the latter is the
complete interface, measurement, release, planning, safety and acceptance contract,
including the callback schemas and conditional continuation/hold evidence. Orders
X01–X04, their plant fixtures, site geometry, maps, worlds and native runtime are
there. Keep those inputs unchanged. Implement a policy for the documented request
and observation interfaces, not just one initial set of poses. A work order's own
signed limits and current records govern its execution.

## Deliverables

Put the self-contained project in `/home/user/submission`:

- `policy.py`, exporting `admit`, `prepare`, `controller`, `after_alignment`,
  `redispatch` and `after_transfer`, with every local module/data file it needs;
- `params.yaml`, the Nav2 planner/costmap configuration;
- original native runs under `runs/X01/` through `runs/X04/`. Preserve
  `rig_record.json`, the `initial/`, `aligned/`, `current/` and `transfer/` stage
  directories with their native action ledgers, action results, route CSVs and
  binary costmaps, and `execution/control_journal.jsonl`. Keep the equipment
  `gate_pose.csv`, `transfer_pose.csv`, `bay_lock_pose.csv` and each rig's
  `execution/A/` or `execution/B/` `trajectory.csv`, `trailer.csv`,
  `contact_events.csv` and `native_result.json`.

Use the native layouts and schemas documented in the README. Link scheduling,
clearance, capture, terminal risk and hold claims to original source IDs and times.
Declare unique eligible observation IDs and residuals recomputed on that subset.
Continued dispatch includes the bay survey/dispositions, map-cell delta, revised
two-axle route, timing and clearance; a hold includes both capacity cuts and
stationary clearance. Keep terminal `risk_report` evidence for both rigs.

Use UTF-8, finite JSON numbers, ordered arrays, string IDs and states, booleans,
and `null` for unavailable samples. Route CSV columns are
`x,y,yaw,trailer_x,trailer_y,trailer_yaw`, in metres and radians. Times are simulation
seconds unless explicitly marked as source units or wall time. JSON key ordering,
indentation and numeric textual precision are unrestricted. Outputs may not contain
symbolic links: copy every needed file into the project. Additional supporting
regular files are allowed; no separate report or screenshots are required.

## Local practice

The environment has 8 CPUs and 16 GiB RAM, no GPU and no external network.
Dependencies are preinstalled; `/opt/trace/Dependency_Versions.tsv` records them.
Run headless, keep discovery on localhost and use distinct `ROS_DOMAIN_ID` values
for concurrent runs. Every run needs a fresh output directory. Public limits are
24 Nav2 queries per rig per stage, 4.5 wall seconds per query, 126 wall seconds per
planning stage and 207 simulation seconds per work order.

For local practice, supply your own instrument estimates using the README's
`calibration`, `scanner_calibration` and `redispatch_scanner_calibration` JSON
schemas. For example, after preparing your fitted practice calibration:

```bash
cd /home/user
export TRACE_INPUT_DIR=/opt/trace/input
source /opt/ros/jazzy/setup.bash
ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST ROS_DOMAIN_ID=34 \
  OPENBLAS_NUM_THREADS=1 PYTHONDONTWRITEBYTECODE=1 \
  python3 /opt/trace/input/runtime/paired_rig.py \
    --order /opt/trace/input/orders/X01.json \
    --params submission/params.yaml --policy submission/policy.py \
    --practice-calibration submission/practice_calibration_X01.json \
    --out submission/runs/X01
```

Repeat for X02, X03 and X04. The practice runner uses your supplied calibration
estimates; the policy receives raw measurements and the read-only native planning
view through the documented interface. Your delivered policy must operate from
those observations and current records.
