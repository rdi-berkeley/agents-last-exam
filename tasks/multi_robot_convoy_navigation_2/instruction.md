# Warehouse convoy navigation

Make the lab's four-robot TurtleBot3 ROS 2 port carry out previously unseen
warehouse missions safely, accurately and within the published time limits.
Keep one installed `nav2_amcl` per robot as the only source of its
`map -> tb3_i/odom` transform and the only publisher of `/tb3_i/amcl_pose`.
Internal localization refinement and any suitable controller are allowed; the
lab's feedback-linearisation controller is optional.

Read `/home/user/input/TASK.md` for the complete mission, rules, deliverable
schemas and operating requirements, `/home/user/input/task_contract.json` for its
machine-readable counterpart, and
`/home/user/output/source/docs/INTERFACE.md` for the ROS interface. The original
ROS 1 example, manual, development missions and format examples are in
`/home/user/input/`. The immutable starting project is
`/home/user/software/project/`; your working project is
`/home/user/output/source/`.

## Environment and execution

You have **6 hours**, **8 vCPUs and 16 GiB RAM**, CPU only, sudo, and no internet.
This deployment uses an Ubuntu 22.04 **container**, rather than the VM described
in the supplied brief. ROS 2 Humble, Navigation2 **1.1.20** from the August 7,
2026 snapshot, colcon and Python 3.10 with NumPy are installed. All simulation
uses the supplied `fleetbench` engine at real-time factor 1. There is no physical
robot or Gazebo dependency. The container changes no mission or accuracy limit.

In every robotics shell, first run:

```bash
source /opt/fleet/env.sh
```

This selects ROS and Python 3.10; the container's default Python 3.12 is reserved
for general tooling and verification. Build outside the output tree, for example:

```bash
mkdir -p /home/user/ws_fleet
cd /home/user/ws_fleet
colcon build --base-paths /home/user/output/source/src
cd /home/user/output/source
python3 -m fleetbench.cli run --mission /home/user/input/missions/dev_1.json --install /home/user/ws_fleet/install --out /home/user/output/runs/dev_1
```

Use the analogous command for `dev_2`. The runner does not overwrite existing
runs. Single-phase experiments are available, but the two final runs must be full
missions with the final submitted source and default real-time factor.

## Scope and delivery

Change only `src/mbot/` and `src/mbot_follower/` inside the working project.
Keep both package names and the entry command
`ros2 launch mbot fleet.launch.py map:=<map.yaml> use_sim_time:=true`.
All other project files must stay byte-identical; `__pycache__` is ignored.
The editable packages must contain only UTF-8 source/configuration/launch/BT
text, at most 256 KiB per file and 2 MiB per package, with no binaries, maps,
recordings or symlinks. Build and run without dependencies outside the installed
environment and these packages.

The running fleet may use only the passed site map, simulator topics and fleet
manager messages. Do not hard-code missions or read the simulator's ground truth
from the running fleet. You may inspect the development recordings afterwards.
The payload limits, leaders, formations, routes, workers and other mission data
must be handled at runtime.

Deliver exactly the required project and evidence under `/home/user/output/`:

- `source/`: the complete project with the two repaired packages.
- `runs/dev_1/` and `runs/dev_2/`: one complete public-runner recording of each
  development mission using the final source.
- `metrics.json`: the per-mission `weighted_fraction`, `all_passed` and `checks`
  objects from those runs, in the supplied example's schema.
- `report.md`: at least 250 words covering **Diagnosis**, **Changes**, and
  **Results**, including the development outcomes and remaining risks.
- `submission.json`: the supplied schema-version-1 index of these files.

Use only regular files/directories in the output: no symbolic links or special
files. Do not put colcon `build/`, `install/` or `log/` trees there.
